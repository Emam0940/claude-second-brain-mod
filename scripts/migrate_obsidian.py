"""Import an Obsidian vault into an agent-memory store, keeping [[wikilinks]] intact.

Run it with the engine's own interpreter so the agent_memory package imports:

    engine\\.venv\\Scripts\\python.exe scripts\\migrate_obsidian.py --dry-run
    engine\\.venv\\Scripts\\python.exe scripts\\migrate_obsidian.py

The vault is read only. Every Markdown note (hidden folders skipped) becomes one
`reference` memory at <store>\\reference\\obsidian-second-brain\\<slug>.md.

- The body is copied verbatim, so every [[wikilink]] stays exactly as written.
- A wikilink that names another note is also added to that memory's `links`,
  which is how agent-memory draws the graph. Ambiguous or missing targets are
  reported, not guessed.
- The original folder, vault frontmatter `type` and `updated` are kept in fields.

Re-running overwrites the migrated files. It never deletes anything.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import pathlib
import re
import sys
from collections import defaultdict

from agent_memory.core import slug, timestamp
from agent_memory.core.record import MemoryRecord

SOURCE = "obsidian-second-brain"
MEMORY_TYPE = "reference"
AUTHOR = "obsidian-migration"
MAX_SLUG = 80  # agent-memory default slug_max_length
MAX_ABSTRACT = 240  # agent-memory default abstract_max_chars
WIKILINK = re.compile(r"\[\[([^\[\]\n|#]+)(?:[|#][^\[\]\n]*)?\]\]")
FIELD_KEY = re.compile(r"^[a-z][a-z0-9_]*$")

DEFAULT_VAULT = pathlib.Path(os.environ.get("OBSIDIAN_VAULT", pathlib.Path.home() / "Second-Brain"))
DEFAULT_STORE = pathlib.Path(os.environ.get("AGENT_MEMORY_STORE", pathlib.Path.home() / "agent-memory-store"))


def parse_note(raw: bytes) -> tuple[dict[str, str], str]:
    """Split simple `key: value` frontmatter from the body. Returns (fields, body)."""
    text = raw.decode("utf-8").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end == -1:
        return {}, text
    front: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            key, value = line.split(":", 1)
            front[key.strip()] = value.strip().strip("\"'")
    body = text[end + len("\n---") :]
    return front, body[1:] if body.startswith("\n") else body


def make_name(relpath: str, taken: set[str]) -> str:
    """Stable kebab slug from the vault path. Long paths get a hash suffix instead of a cut."""
    base = slug.slugify(relpath[:-3], 10_000)
    if len(base) > MAX_SLUG:
        digest = hashlib.sha1(relpath.encode("utf-8")).hexdigest()[:8]
        base = f"{base[: MAX_SLUG - 9].rstrip('-')}-{digest}"
    if not base or not slug.is_valid_slug(base):
        raise SystemExit(f"cannot make a valid slug for {relpath!r}")
    if base in taken:
        raise SystemExit(f"slug collision: {base!r} from {relpath!r}")
    taken.add(base)
    return base


def find_notes(vault: pathlib.Path) -> list[str]:
    notes: list[str] = []
    for root, dirs, files in os.walk(vault):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            if name.lower().endswith(".md"):
                rel = pathlib.Path(root, name).relative_to(vault).as_posix()
                notes.append(rel)
    return sorted(notes)


def resolve(target: str, relpaths: list[str]) -> list[str]:
    """Obsidian rule: a bare name matches a file by its name; a path matches by path."""
    key = target.strip().lower()
    if key.endswith(".md"):
        key = key[:-3]
    hits = []
    for rel in relpaths:
        stem = rel[:-3].lower()
        if "/" in key:
            if stem == key or stem.endswith("/" + key):
                hits.append(rel)
        elif stem.rsplit("/", 1)[-1] == key:
            hits.append(rel)
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vault", type=pathlib.Path, default=DEFAULT_VAULT)
    parser.add_argument("--store", type=pathlib.Path, default=DEFAULT_STORE)
    parser.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    args = parser.parse_args()

    vault: pathlib.Path = args.vault
    if not vault.is_dir():
        raise SystemExit(f"vault not found: {vault}")
    relpaths = find_notes(vault)
    taken: set[str] = set()
    names = {rel: make_name(rel, taken) for rel in relpaths}

    targets_by_rel: dict[str, list[str]] = {}
    ambiguous: list[tuple[str, str, int]] = []
    dangling: list[tuple[str, str]] = []
    resolved_total = 0
    for rel in relpaths:
        raw = (vault / rel).read_bytes()
        _, body = parse_note(raw)
        links: set[str] = set()
        for match in WIKILINK.finditer(body):
            target = match.group(1)
            hits = [h for h in resolve(target, relpaths) if h != rel]
            if len(hits) == 1:
                links.add(names[hits[0]])
                resolved_total += 1
            elif len(hits) > 1:
                ambiguous.append((rel, target, len(hits)))
            else:
                dangling.append((rel, target))
        targets_by_rel[rel] = sorted(links)

    written = 0
    out_dir = args.store / MEMORY_TYPE / SOURCE
    for rel in relpaths:
        raw = (vault / rel).read_bytes()
        front, body = parse_note(raw)
        stat = (vault / rel).stat()
        stamp = timestamp.render(dt.datetime.fromtimestamp(stat.st_mtime, dt.timezone.utc))
        heading = next((ln[2:].strip() for ln in body.splitlines() if ln.startswith("# ")), "")
        abstract = (heading or pathlib.Path(rel).stem).replace("\n", " ")[:MAX_ABSTRACT]
        fields = {"source": SOURCE, "subject": rel, "vault_path": rel}
        for key, value in front.items():
            clean = key.lower().replace("-", "_")
            if FIELD_KEY.match(clean) and value:
                fields[f"vault_{clean}"] = value
        record = MemoryRecord(
            name=names[rel],
            abstract=abstract,
            type=MEMORY_TYPE,
            author=AUTHOR,
            created=stamp,
            updated=stamp,
            body=body,
            links=targets_by_rel[rel],
            fields=fields,
        )
        if not args.dry_run:
            path = out_dir / f"{names[rel]}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(record.to_text(), encoding="utf-8", newline="\n")
        written += 1

    print(f"vault: {vault}")
    print(f"store: {args.store}  ({'dry run, nothing written' if args.dry_run else 'written to ' + str(out_dir)})")
    print(f"notes migrated: {written}")
    print(f"wikilinks resolved to links: {resolved_total}")
    print(f"wikilinks kept as text, no target: {len(dangling)}")
    for rel, target in dangling:
        print(f"  dangling: {rel} -> [[{target}]]")
    print(f"wikilinks ambiguous, not linked: {len(ambiguous)}")
    for rel, target, count in ambiguous:
        print(f"  ambiguous: {rel} -> [[{target}]] ({count} matches)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
