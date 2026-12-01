"""Second Brain Lens: a local web studio over an agent-memory store and book networks.

    python server.py            serve in the foreground
    python server.py --ensure   start a detached server if none answers, then exit
    python server.py --stop     stop the running server
    python server.py --standalone   keep running when Claude is not open (manual use)
    python server.py --watch-pid N  stop when process N exits instead of when Claude exits (tests)

By default the server stops itself a few seconds after no Claude process is running.

Standard library only. Listens on the loopback addresses only.
"""
from __future__ import annotations

import collections
import datetime as dt
import errno
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import secrets
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote as url_unquote, urlsplit

APP = "second-brain-lens"
VERSION = "2.0.0"
PORT = int(os.environ.get("LENS_PORT") or 7432)
URL = f"http://localhost:{PORT}"
HERE = pathlib.Path(__file__).resolve().parent
WEB = HERE / "web"
WINDOWS = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

LIVE_SECONDS = 600
MAX_NOTE_BYTES = 1_000_000
MAX_REQUEST_BYTES = 2_000_000
DREAM_TIMEOUT = 600
NEW_NOTE_GROUP = "lens-notes"
# Internal folders and generated files of an agent-memory store.
STORE_SKIP_DIRS = {"archive", "schemas", "books"}
# The Library: book networks inside the store, kept out of the personal graph.
LIBRARY_DIR = "books"
STORE_SKIP_FILES = {"MEMORY.md"}
# Logs the engine writes. Listed in the Tree, kept out of the Graph View.
SYSTEM_LOG_DIRS = {"dream-reports"}
# Deleted notes wait here, outside every network folder, so they can be restored.
TRASH_NAME = f"{APP}-trash"
TRASH_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}")

ALLOWED_HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}", f"[::1]:{PORT}"}


# ---------------------------------------------------------------- locations


def claude_dir() -> pathlib.Path:
    return pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude")


def read_json(path: pathlib.Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def expand(value: str, base: pathlib.Path | None = None) -> pathlib.Path:
    path = pathlib.Path(os.path.expandvars(os.path.expanduser(value)))
    if base is not None and not path.is_absolute():
        path = base / path
    return path


def short(path: pathlib.Path) -> str:
    """A path for display, with the home folder written as ~."""
    try:
        return "~/" + path.resolve().relative_to(pathlib.Path.home().resolve()).as_posix()
    except (ValueError, OSError):
        return path.as_posix()


def config_files() -> list[pathlib.Path]:
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    state = claude_dir() / ".claude.json" if override else pathlib.Path.home() / ".claude.json"
    return [claude_dir() / "settings.json", claude_dir() / "settings.local.json", state]


def mcp_entries() -> list[dict]:
    """The agent-memory MCP server entries, in the order the config files are read."""
    found = []
    for path in config_files():
        data = read_json(path)
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            continue
        for name, entry in servers.items():
            if not isinstance(entry, dict):
                continue
            env = entry.get("env") if isinstance(entry.get("env"), dict) else {}
            if name == "agent-memory" or "AGENT_MEMORY_STORE" in env:
                found.append(entry)
    return found


def hook_commands() -> list[str]:
    commands = []
    data = read_json(claude_dir() / "settings.json")
    hooks = data.get("hooks") if isinstance(data, dict) else None
    for groups in (hooks or {}).values():
        for group in groups if isinstance(groups, list) else []:
            for hook in group.get("hooks", []) if isinstance(group, dict) else []:
                command = hook.get("command") if isinstance(hook, dict) else None
                if isinstance(command, str) and "mem-hook" in command:
                    commands.append(command)
    return commands


def command_tokens(command: str) -> list[str]:
    try:
        return [t.strip('"') for t in shlex.split(command, posix=not WINDOWS)]
    except ValueError:
        return []


def store_path() -> pathlib.Path:
    if os.environ.get("AGENT_MEMORY_STORE"):
        return expand(os.environ["AGENT_MEMORY_STORE"])
    for entry in mcp_entries():
        value = (entry.get("env") or {}).get("AGENT_MEMORY_STORE")
        if value:
            return expand(str(value))
    for command in hook_commands():
        tokens = command_tokens(command)
        if "--store" in tokens[:-1]:
            return expand(tokens[tokens.index("--store") + 1])
    return pathlib.Path.home() / "agent-memory-store"


def repo_roots() -> list[pathlib.Path]:
    """Where the repository may be: beside this file, or the marketplace a cache copy came from."""
    repos = [HERE.parent]
    known = read_json(claude_dir() / "plugins" / "known_marketplaces.json")
    location = ((known or {}).get(APP) or {}).get("installLocation")
    if location:
        repos.append(pathlib.Path(location).parent)
    return repos


def find_mem() -> pathlib.Path | None:
    """The `mem` executable, preferring the engine/.venv that ships with the repo."""
    exe = "mem.exe" if WINDOWS else "mem"
    bin_dir = "Scripts" if WINDOWS else "bin"
    candidates: list[pathlib.Path] = []
    if os.environ.get("AGENT_MEMORY_MEM"):
        candidates.append(expand(os.environ["AGENT_MEMORY_MEM"]))
    candidates += [repo / "engine" / ".venv" / bin_dir / exe for repo in repo_roots()]
    commands = [str(entry.get("command") or "") for entry in mcp_entries()]
    commands += [(command_tokens(c) or [""])[0] for c in hook_commands()]
    candidates += [expand(c).parent / exe for c in commands if c and expand(c).is_absolute()]
    for path in candidates:
        if path.is_file():
            return path
    on_path = shutil.which("mem")
    return pathlib.Path(on_path) if on_path else None


def slugify(text: str, fallback: str = "note") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80].rstrip("-")
    if slug:
        return slug
    # Titles with no Latin letters still need distinct names.
    return f"{fallback}-{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}"


def library_root() -> pathlib.Path:
    return store_path() / LIBRARY_DIR


def library_meta(folder: pathlib.Path) -> dict:
    """A Library book's title, domain and when-to-consult line, from book.json or its hub note."""
    meta = read_json(folder / "book.json")
    meta = meta if isinstance(meta, dict) else {}
    hub = folder / "book-index.md"
    if hub.is_file() and not (meta.get("title") and meta.get("domain")):
        try:
            fields, _ = parse_frontmatter(hub.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n"))
        except OSError:
            fields = {}
        meta.setdefault("title", fields.get("book_title") or fields.get("title"))
        meta.setdefault("domain", fields.get("domain"))
        meta.setdefault("summary", fields.get("summary"))
    cluster = str(meta.get("cluster") or meta.get("primary_cluster") or "")
    return {
        "slug": folder.name, "title": str(meta.get("title") or folder.name.replace("-", " ").title()),
        "domain": str(meta.get("domain") or "general").lower(), "summary": str(meta.get("summary") or ""),
        "author": str(meta.get("author") or ""), "cluster": cluster, "color": str(meta.get("color") or ""),
        "secondary_clusters": [c for c in cluster_ids(meta.get("secondary_clusters")) if c != (slugify(cluster, "") if cluster else "")],
        "keywords": [str(k).strip().lower() for k in meta.get("keywords") or [] if str(k).strip()][:12]
        if isinstance(meta.get("keywords"), list) else [],
        "bridges": declared_bridges(meta.get("bridges")),
    }


def declared_bridges(value) -> list[dict]:
    """book.json `bridges`, written by `book_extract.py register --links` after its substance check."""
    rows = value if isinstance(value, list) else []
    return [{"book": str(row["book"]), "via": slugify(str(row["via"]), ""), "reason": str(row.get("reason") or "")[:200]}
            for row in rows if isinstance(row, dict) and row.get("book") and slugify(str(row.get("via") or ""), "")]


BRIDGES_PER_BOOK = 3
BRIDGES_PER_CLUSTER_PAIR = 2


def book_bridges(shelf: list[dict]) -> list[dict]:
    """The colored cross-book arcs, strongest first. Two books of different clusters bridge when one declares it, when
    one names the other's cluster as a secondary discipline, or when both name the same one (it needs no cluster of its
    own). Capped per book and per cluster pair, so a large Library stays readable."""
    ordered = sorted(shelf, key=lambda b: b["slug"])
    listed = collections.Counter(d for b in ordered for d in b["secondary_clusters"])
    found = []
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if a["cluster"] == b["cluster"]:
                continue
            declared = [d for one, other in ((a, b), (b, a)) for d in one["bridges"] if d["book"] == other["slug"]]
            direct = [one["cluster"] for one, other in ((a, b), (b, a)) if one["cluster"] in other["secondary_clusters"]]
            shared = sorted(set(a["secondary_clusters"]) & set(b["secondary_clusters"]))
            if not (declared or direct or shared):
                continue
            via = list(dict.fromkeys([*(d["via"] for d in declared), *direct, *shared]))
            row = {"source": a["slug"], "target": b["slug"], "via": via,
                   "kind": "explicit" if declared else "direct" if direct else "shared",
                   "strength": 100 * bool(declared) + 10 * len(direct) + len(shared),
                   "reason": declared[0]["reason"] if declared else ""}
            # Between equals: the rarer discipline says more, then the bigger books.
            rank = (-row["strength"], min(listed[d] for d in via), -len(a["nodes"]) - len(b["nodes"]), a["slug"], b["slug"])
            found.append((rank, tuple(sorted((a["cluster"], b["cluster"]))), row))
    per_book, per_pair, kept = collections.Counter(), collections.Counter(), []
    for _, clusters, row in sorted(found, key=lambda item: item[0]):
        ends = (row["source"], row["target"])
        if any(per_book[end] >= BRIDGES_PER_BOOK for end in ends) or per_pair[clusters] >= BRIDGES_PER_CLUSTER_PAIR:
            continue
        per_book.update(ends)
        per_pair[clusters] += 1
        kept.append(row)
    return kept


MAX_SECONDARY = 3


def cluster_ids(value) -> list[str]:
    """Cluster slugs from a JSON list (or a comma-separated string), in order, without repeats, at most MAX_SECONDARY."""
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return []
    ids = (slugify(str(item), "") for item in value if isinstance(item, str) and item.strip())
    return list(dict.fromkeys(i for i in ids if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", i)))[:MAX_SECONDARY]


def library_folders() -> list[pathlib.Path]:
    root = library_root()
    if not root.is_dir():
        return []
    return [
        entry for entry in sorted(root.iterdir())
        if entry.is_dir() and not entry.name.startswith((".", "_"))
        and ((entry / "book.json").is_file() or any(entry.glob("*.md")))
    ]


def books() -> list[dict]:
    """Library books in the store, then registered book networks from knowledge-networks.json."""
    found, taken = [], {"personal"}
    for folder in library_folders():
        meta = library_meta(folder)
        taken.add(folder.name)
        found.append({"slug": folder.name, "name": meta["title"], "root": folder, "library": True,
                      "domain": meta["domain"], "source": f"library · {meta['domain']}"})
    return found + registered_books(taken)


def registered_books(taken: set[str]) -> list[dict]:
    """Registered book networks from knowledge-networks.json, in any of its plain shapes."""
    data = read_json(claude_dir() / "knowledge-networks.json")
    if isinstance(data, dict):
        listed = data.get("networks", data.get("books"))
        data = listed if listed is not None else data
    if isinstance(data, dict):
        rows = []
        for name, value in data.items():
            if isinstance(value, str):
                rows.append({"name": name, "path": value})
            elif isinstance(value, dict):
                rows.append({"name": name, **value})
    else:
        rows = data if isinstance(data, list) else []

    found = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        path = next((row[k] for k in ("path", "dir", "root", "vault", "folder", "directory") if isinstance(row.get(k), str) and row[k]), None)
        if not path:
            continue
        root = expand(path, claude_dir())
        name = str(row.get("name") or row.get("title") or root.name)
        base = slugify(str(row.get("slug") or row.get("id") or name), "book")
        slug, n = base, 2
        while slug in taken:
            slug, n = f"{base}-{n}", n + 1
        taken.add(slug)
        found.append({"slug": slug, "name": name, "root": root, "source": str(row.get("source") or short(root))})
    return found


def network(slug: str) -> dict:
    if slug == "personal":
        root = store_path()
        return {"slug": "personal", "name": "Personal Memory", "root": root, "source": "local · " + short(root), "personal": True}
    for book in books():
        if book["slug"] == slug:
            return {**book, "personal": False}
    raise ApiError(404, f"No network named '{slug}'.")


# ---------------------------------------------------------------- notes


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


def note_files(root: pathlib.Path, personal: bool):
    """Yield (relative posix path, path, stat) for every visible Markdown note."""
    if not root.is_dir():
        return
    for folder, dirs, files in os.walk(root):
        top = pathlib.Path(folder) == root
        dirs[:] = sorted(
            d for d in dirs
            if not d.startswith(".") and d != "node_modules" and not (personal and top and d in STORE_SKIP_DIRS)
        )
        for name in sorted(files):
            if not name.lower().endswith(".md") or name.startswith(".") or (personal and top and name in STORE_SKIP_FILES):
                continue
            path = pathlib.Path(folder) / name
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size <= MAX_NOTE_BYTES:
                yield path.relative_to(root).as_posix(), path, stat


def signature(root: pathlib.Path, personal: bool) -> str:
    digest = hashlib.sha1(str(root).encode("utf-8"))
    now = time.time()
    for rel, _, stat in note_files(root, personal):
        # The live flag is part of the signature so an expired green dot is redrawn.
        digest.update(f"{rel}\0{stat.st_mtime_ns}\0{stat.st_size}\0{now - stat.st_mtime < LIVE_SECONDS}\n".encode("utf-8"))
    return digest.hexdigest()


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
        if value[0] == '"' and "\\" in value:
            try:
                return str(json.loads(value))
            except ValueError:
                pass
        return value[1:-1]
    return value


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """The flat YAML subset notes use: `key: value`, `[a, b]` and `- item` lists."""
    match = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", text, re.S)
    if not match:
        return {}, text
    fields: dict = {}
    key = None
    for line in match.group(1).split("\n"):
        item = re.match(r"\s*-\s+(.*)", line)
        if item and key and isinstance(fields.get(key), list):
            fields[key].append(unquote(item.group(1)))
            continue
        pair = re.match(r"([A-Za-z0-9_-]+):\s*(.*)$", line)
        if not pair:
            continue
        key, value = pair.group(1), pair.group(2).strip()
        if not value:
            fields[key] = []
        elif value.startswith("[[") and value.endswith("]]") and "," not in value:
            fields[key] = [value]
        elif value.startswith("[") and value.endswith("]"):
            fields[key] = [unquote(v) for v in value[1:-1].split(",") if v.strip()]
        else:
            fields[key] = unquote(value)
    return fields, text[match.end():]


FENCE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.S | re.M)
INLINE_CODE = re.compile(r"`[^`\n]*`")
WIKILINK = re.compile(r"\[\[([^\[\]\n]+?)\]\]")


def link_key(target: str) -> str:
    """The lookup form of a link target: no alias, no heading, no .md, lower case."""
    target = target.strip().strip("[]").split("|")[0].split("#")[0].strip().replace("\\", "/")
    if target.lower().endswith(".md"):
        target = target[:-3]
    return target.lower()


def load_notes(root: pathlib.Path, personal: bool) -> list[dict]:
    notes, now = [], time.time()
    for rel, path, stat in note_files(root, personal):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        raw = data.decode("utf-8-sig", "replace").replace("\r\n", "\n").replace("\r", "\n")
        fields, body = parse_frontmatter(raw)
        heading = re.search(r"^#\s+(.+?)\s*$", FENCE.sub("", body), re.M)
        name = path.stem
        title = fields.get("title") or (heading.group(1) if heading else None) or fields.get("name") or name
        folder = rel.rsplit("/", 1)[0] if "/" in rel else ""

        targets = WIKILINK.findall(INLINE_CODE.sub("", FENCE.sub("", body)))
        listed = fields.get("links")
        if isinstance(listed, str):
            listed = [listed]
        targets += listed or []

        # Names this note answers to, best first.
        aliases = [[rel[:-3]], [str(fields.get("name") or "")], [name], [], [str(title)]]
        for key in ("vault_path", "subject"):
            value = str(fields.get(key) or "")
            if value.lower().endswith(".md"):
                aliases[3] += [value, value.rsplit("/", 1)[-1]]
        extra = fields.get("aliases")
        aliases[4] += extra if isinstance(extra, list) else [extra] if extra else []

        notes.append({
            "id": rel, "name": name, "title": str(title), "folder": folder,
            "system": "/" in rel and rel.split("/", 1)[0] in SYSTEM_LOG_DIRS,
            "abstract": str(fields.get("abstract") or ""),
            "body": body.strip("\n"), "raw": raw, "hash": hashlib.sha1(data).hexdigest(),
            "mtime": stat.st_mtime, "live": now - stat.st_mtime < LIVE_SECONDS,
            "_targets": targets, "_aliases": aliases,
        })
    return notes


def build_graph(root: pathlib.Path, personal: bool) -> dict:
    sig = signature(root, personal)
    notes = load_notes(root, personal)
    index: list[dict[str, list[dict]]] = [{} for _ in range(5)]
    for note in notes:
        for rank, names in enumerate(note.pop("_aliases")):
            for key in {link_key(str(n)) for n in names if n}:
                index[rank].setdefault(key, []).append(note)

    def resolve(key: str, source: dict) -> str | None:
        for ranked in index:
            matches = ranked.get(key)
            if not matches:
                continue
            if len(matches) > 1:
                matches = [m for m in matches if m["folder"] == source["folder"]]
            # An ambiguous name is left unresolved rather than guessed.
            return matches[0]["id"] if len(matches) == 1 else None
        return None

    edges, seen = [], set()
    by_id = {note["id"]: note for note in notes}
    for note in notes:
        note["backlinks"] = []
    for note in notes:
        links: dict[str, str] = {}
        out: list[str] = []
        for target in note.pop("_targets"):
            key = link_key(str(target))
            found = resolve(key, note) if key else None
            if not found:
                continue
            links[key] = found
            if found != note["id"] and found not in out:
                out.append(found)
        note["links"], note["out"] = links, out
        for target in out:
            if note["system"] or by_id[target]["system"]:
                continue
            by_id[target]["backlinks"].append(note["id"])
            pair = tuple(sorted((note["id"], target)))
            if pair not in seen:
                seen.add(pair)
                edges.append([note["id"], target])

    folders = sorted({note["folder"] for note in notes})
    return {"signature": sig, "folders": folders, "nodes": notes, "edges": edges}


def initials(name: str) -> str:
    words = re.findall(r"\w+", name)
    return ("".join(w[0] for w in words[:2]) or "BK").upper()


def describe(net: dict) -> dict:
    graph = build_graph(net["root"], net["personal"])
    return {
        "slug": net["slug"], "name": net["name"], "source": net["source"],
        "initials": "PM" if net["personal"] else initials(net["name"]),
        "nodes": sum(1 for n in graph["nodes"] if not n["system"]), "links": len(graph["edges"]), "exists": net["root"].is_dir(),
        "library": bool(net.get("library")),
    }


def graph_response(slug: str) -> dict:
    net = network(slug)
    graph = build_graph(net["root"], net["personal"])
    return {"network": slug, "name": net["name"], "source": net["source"], "exists": net["root"].is_dir(), **graph}


def networks_response() -> dict:
    listed = [describe({**book, "personal": False}) for book in books()]
    return {
        "personal": describe(network("personal")), "books": listed,
        # The Books tab appears only when at least one registered folder is really there.
        "booksEnabled": any(book["exists"] for book in listed), "memAvailable": find_mem() is not None,
    }


def registry_signature() -> str:
    try:
        registry = str((claude_dir() / "knowledge-networks.json").stat().st_mtime_ns)
    except OSError:
        registry = "none"
    return registry + ":" + ",".join(folder.name for folder in library_folders())


def library_signature() -> str:
    digest = hashlib.sha1()
    try:
        digest.update(str((library_root() / CLUSTERS_FILE).stat().st_mtime_ns).encode("utf-8"))
    except OSError:
        pass
    for folder in library_folders():
        digest.update(f"{folder.name}\0{signature(folder, False)}\n".encode("utf-8"))
        try:
            digest.update(str((folder / "book.json").stat().st_mtime_ns).encode("utf-8"))
        except OSError:
            pass
    return digest.hexdigest()


CLUSTERS_FILE = "_clusters.json"


def cluster_registry() -> list[dict]:
    """Domain clusters from books/_clusters.json: id, name, color, description, books."""
    data = read_json(library_root() / CLUSTERS_FILE)
    rows = data.get("clusters") if isinstance(data, dict) else data
    return [row for row in rows if isinstance(row, dict) and row.get("id")] if isinstance(rows, list) else []


def cluster_of(meta: dict, registry: list[dict]) -> dict:
    """A book's cluster: named in book.json, or listing the book, or else its domain."""
    wanted = (meta.get("cluster") or "").lower()
    for row in registry:
        if wanted and wanted in (str(row["id"]).lower(), str(row.get("name") or "").lower()):
            return row
    for row in registry:
        if meta["slug"] in (row.get("books") or []):
            return row
    for row in registry:
        if meta["domain"] in (str(row["id"]).lower(), str(row.get("name") or "").lower()):
            return row
    own = slugify(meta["cluster"], "") if meta.get("cluster") else meta["domain"]
    return {"id": own, "name": own.replace("-", " ").title(), "color": meta.get("color") or ""}


def save_cluster_angles(request: dict) -> dict:
    """Pin the angle the page chose for a cluster that had none, so the Library never turns around Core."""
    angles = request.get("angles")
    if not isinstance(angles, dict):
        raise ApiError(400, "angles must map cluster ids to radians.")
    path, changed_ids = library_root() / CLUSTERS_FILE, []
    if not library_root().is_dir():
        raise ApiError(404, "There is no Library folder.")
    with write_lock:
        data = read_json(path)
        data = data if isinstance(data, dict) else {"clusters": data if isinstance(data, list) else []}
        rows = data.setdefault("clusters", [])
        for cid, value in list(angles.items())[:64]:
            if not isinstance(value, dict) or not isinstance(value.get("angle"), (int, float)):
                continue
            cid = slugify(str(cid))
            row = next((r for r in rows if isinstance(r, dict) and r.get("id") == cid), None)
            if row is None:
                row = {"id": cid, "name": str(value.get("name") or cid)[:80], "color": str(value.get("color") or "")[:9], "description": "", "books": []}
                rows.append(row)
            if isinstance(row.get("angle"), (int, float)):
                continue
            row["angle"], row["ring"] = round(float(value["angle"]) % 6.283185307, 4), 1 if value.get("ring") == 1 else 0
            changed_ids.append(cid)
        if changed_ids:
            temp = path.with_name(f".{path.name}.lens-tmp")
            temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, path)
    return {"ok": True, "pinned": changed_ids}


def library_response() -> dict:
    """Every Library book as a small graph: concepts, chapters, internal links, domain and cluster."""
    listed, registry = [], cluster_registry()
    for folder in library_folders():
        graph = build_graph(folder, False)
        nodes = []
        for note in graph["nodes"]:
            if note["system"]:
                continue
            fields, _ = parse_frontmatter(note["raw"])
            nodes.append({"id": note["id"], "title": note["title"], "type": str(fields.get("type") or "concept"),
                          "chapter": str(fields.get("chapter") or ""), "abstract": short_l0(note["body"])})
        meta = library_meta(folder)
        cluster = cluster_of(meta, registry)
        listed.append({**meta, "cluster": str(cluster["id"]), "clusterName": str(cluster.get("name") or cluster["id"]),
                       "color": str(cluster.get("color") or "") or meta["color"], "nodes": nodes, "edges": graph["edges"]})
    return {"signature": library_signature(), "clusters": registry, "books": listed, "bridges": book_bridges(listed)}


def short_l0(body: str) -> str:
    match = re.search(r"^##\s+L0\b[^\n]*\n(.*?)(?=^##\s|\Z)", body, re.S | re.M)
    return " ".join((match.group(1) if match else "").split())[:220]


def safe_note_path(root: pathlib.Path, rel: str, personal: bool) -> pathlib.Path:
    parts = rel.replace("\\", "/").split("/")
    hidden = any(p in ("", ".", "..") or p.startswith(".") or ":" in p for p in parts)
    internal = personal and (parts[0] in STORE_SKIP_DIRS or (len(parts) == 1 and parts[0] in STORE_SKIP_FILES))
    if hidden or internal or not rel.lower().endswith(".md"):
        raise ApiError(400, "That is not a note path.")
    path = root.joinpath(*parts)
    if not path.resolve().is_relative_to(root.resolve()):
        raise ApiError(400, "The note path leaves the network folder.")
    return path


ABSTRACT_MAX_CHARS = 120
SENTENCE_END = re.compile(r"(?<=[.!?؟])\s")


def first_body_sentence(body: str) -> str:
    for line in body.splitlines():
        text = line.strip()
        if text and not text.startswith("#"):
            return SENTENCE_END.split(text, maxsplit=1)[0]
    return ""


def describe_note(fields: dict, body: str, fallback: str) -> str:
    """The one-line description a Core note shows in MEMORY.md: frontmatter, else its first sentence, else its title."""
    text = " ".join(str(fields.get("description") or first_body_sentence(body) or fallback).split())
    if len(text) <= ABSTRACT_MAX_CHARS:
        return text
    return text[:ABSTRACT_MAX_CHARS].rsplit(" ", 1)[0]


def with_description(text: str, name: str) -> str:
    """Replace a bare slug (or empty) abstract with a description, so the MEMORY.md line says what the note is."""
    fields, body = parse_frontmatter(text)
    if not fields or fields.get("abstract") not in ("", [], name):
        return text
    abstract = describe_note(fields, body, str(fields.get("name") or name))
    line = f"abstract: {json.dumps(abstract, ensure_ascii=False)}"
    return re.sub(r"^abstract:.*$", lambda _: line, text, count=1, flags=re.M)


def new_memory(slug: str, title: str, content: str) -> str:
    """A new personal note needs the fields agent-memory requires, or `mem` skips it."""
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    abstract = describe_note({}, content, title)
    front = [
        "---", f"name: {slug}", f"abstract: {json.dumps(abstract, ensure_ascii=False)}", "type: reference",
        f'created: "{now}"', f'updated: "{now}"', f'valid_from: "{now}"', "invalid_at: null",
        "superseded_by: null", "weight: 1.0", "author: lens", "links: []", "provenance: []",
        f"source: {NEW_NOTE_GROUP}", f"subject: {json.dumps(abstract, ensure_ascii=False)}", "---", "", "",
    ]
    return "\n".join(front) + content


write_lock = threading.Lock()
reindex_lock = threading.Lock()


def mem_run(arguments: list[str], timeout: float) -> subprocess.CompletedProcess:
    mem = find_mem()
    if mem is None:
        raise ApiError(500, "The mem command was not found. Install the engine (see README).")
    store = str(store_path())
    return subprocess.run(
        [str(mem), "--store", store, *arguments],
        env={**os.environ, "AGENT_MEMORY_STORE": store, "PYTHONUTF8": "1"},
        stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
        creationflags=NO_WINDOW, encoding="utf-8", errors="replace",
    )


def reindex() -> None:
    with reindex_lock:
        try:
            result = mem_run(["rebuild"], 180)
            if result.returncode:
                print("mem rebuild failed:", result.stderr.strip()[-500:], file=sys.stderr, flush=True)
        except (ApiError, OSError, subprocess.SubprocessError) as error:
            print("mem rebuild failed:", error, file=sys.stderr, flush=True)


def save_note(request: dict) -> dict:
    slug = str(request.get("network") or "personal")
    net = network(slug)
    root: pathlib.Path = net["root"]
    content = request.get("content")
    if not isinstance(content, str):
        raise ApiError(400, "content must be text.")
    content = content.replace("\r\n", "\n")
    if len(content.encode("utf-8")) > MAX_NOTE_BYTES:
        raise ApiError(413, "The note is larger than 1 MB.")
    if not root.is_dir():
        raise ApiError(404, f"The folder {short(root)} does not exist.")

    with write_lock:
        rel = request.get("id")
        newline = "\n"
        if rel:
            path = safe_note_path(root, str(rel), net["personal"])
            if path.is_file():
                data = path.read_bytes()
                current = hashlib.sha1(data).hexdigest()
                if request.get("baseHash") != current:
                    raise ApiError(409, "This note changed on disk after it was opened.", conflict=True, hash=current)
                newline = "\r\n" if b"\r\n" in data else "\n"
            elif request.get("baseHash"):
                raise ApiError(409, "This note was moved or deleted on disk.", conflict=True, hash=None)
        else:
            title = str(request.get("title") or "").strip()
            if not title:
                raise ApiError(400, "A new note needs a title.")
            if net["personal"]:
                name = slugify(title)
                rel = f"reference/{NEW_NOTE_GROUP}/{name}.md"
                if not content.startswith("---\n"):
                    if not re.search(r"^#\s", content, re.M):
                        content = f"# {title}\n\n{content}"
                    content = new_memory(name, title, content)
            else:
                name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", title).strip(" .-")[:120] or slugify(title)
                folder = str(request.get("folder") or "").strip("/")
                rel = f"{folder}/{name}.md" if folder else f"{name}.md"
            path = safe_note_path(root, rel, net["personal"])
            if path.exists():
                raise ApiError(409, f"A note named {path.name} already exists. Choose another title.")
        if net["personal"] and str(rel).replace("\\", "/").startswith(f"reference/{NEW_NOTE_GROUP}/"):
            content = with_description(content, pathlib.PurePosixPath(str(rel).replace("\\", "/")).stem)
        if content and not content.endswith("\n"):
            content += "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.lens-tmp")
        try:
            temp.write_bytes(content.replace("\n", newline).encode("utf-8"))
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    changed(net)
    rel = str(rel).replace("\\", "/")
    graph = graph_response(slug)
    publish_note_event("edit" if request.get("id") else "create", slug, rel, graph)
    return {"ok": True, "id": rel, "graph": graph}


def changed(net: dict) -> None:
    if net["personal"]:
        threading.Thread(target=reindex, daemon=True).start()
    elif net.get("library"):
        reindex_book(net["root"])


wiki_lock = threading.Lock()


def engine_python() -> str:
    """The engine's own interpreter, which has the engine's dependencies; else this one."""
    mem = find_mem()
    python = mem.with_name("python.exe" if WINDOWS else "python") if mem else None
    return str(python) if python and python.is_file() else sys.executable


def rebuild_wikis() -> bool:
    """Regenerate books/_clusters/<cluster>.md (0 model tokens) after a book or cluster changed."""
    scripts = (root / "scripts" / "book_extract.py" for root in repo_roots())
    script = next((path for path in scripts if path.is_file()), None)
    if script is None or not library_root().is_dir():
        return False
    with wiki_lock:
        try:
            result = subprocess.run(
                [engine_python(), str(script), "rebuild-wikis", str(library_root())],
                env={**os.environ, "PYTHONUTF8": "1"}, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                creationflags=NO_WINDOW, encoding="utf-8", errors="replace",
            )
        except (OSError, subprocess.SubprocessError) as error:
            print("cluster wiki rebuild failed:", error, file=sys.stderr, flush=True)
            return False
    if result.returncode:
        print("cluster wiki rebuild failed:", result.stderr.strip()[-500:], file=sys.stderr, flush=True)
    return result.returncode == 0


WIKI_DIR = "_clusters"
CLUSTER_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def cluster_wiki(cid: str) -> dict:
    """A cluster's generated Cluster Wiki. Only an id the Library knows is turned into a file name."""
    response = library_response()
    known = {str(b["cluster"]): str(b["clusterName"]) for b in response["books"]}
    if cid not in known or not CLUSTER_ID.fullmatch(cid):
        raise ApiError(404, f"There is no cluster named '{cid}' with books in it.")
    path = library_root() / WIKI_DIR / f"{cid}.md"
    if not path.is_file():
        rebuild_wikis()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        raise ApiError(404, "The Cluster Wiki has not been generated yet.") from None
    related = [b["slug"] for b in response["books"] if cid in b.get("secondary_clusters", [])]
    return {"ok": True, "cluster": cid, "name": known[cid], "path": f"{LIBRARY_DIR}/{WIKI_DIR}/{cid}.md",
            "markdown": text, "related": related}


def reindex_book(folder: pathlib.Path) -> bool:
    """Update a Library book's search index. A failure is harmless: library_recall rebuilds a stale index."""
    scripts = (root / "scripts" / "book_extract.py" for root in repo_roots())
    script = next((path for path in scripts if path.is_file()), None)
    if script is None:
        return False
    # The engine's own interpreter has the engine's dependencies.
    mem = find_mem()
    python = mem.with_name("python.exe" if WINDOWS else "python") if mem else None
    with reindex_lock:
        try:
            result = subprocess.run(
                [str(python) if python and python.is_file() else sys.executable, str(script), "reindex", str(folder)],
                env={**os.environ, "PYTHONUTF8": "1"}, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                creationflags=NO_WINDOW, encoding="utf-8", errors="replace",
            )
        except (OSError, subprocess.SubprocessError) as error:
            print("book reindex failed:", error, file=sys.stderr, flush=True)
            return False
    if result.returncode:
        print("book reindex failed:", result.stderr.strip()[-500:], file=sys.stderr, flush=True)
    return result.returncode == 0


def delete_note(request: dict) -> dict:
    """Move a note to the trash. The caller proves it saw the current text with baseHash."""
    slug = str(request.get("network") or "personal")
    net = network(slug)
    root: pathlib.Path = net["root"]
    with write_lock:
        path = safe_note_path(root, str(request.get("id") or ""), net["personal"])
        if not path.is_file():
            raise ApiError(409, "This note was already moved or deleted on disk.", conflict=True, hash=None)
        data = path.read_bytes()
        current = hashlib.sha1(data).hexdigest()
        if request.get("baseHash") != current:
            raise ApiError(409, "This note changed on disk after it was opened.", conflict=True, hash=current)
        rel = path.relative_to(root).as_posix()
        if net.get("library") and path.stem.lower() == BOOK_HUB:
            raise ApiError(400, "book-index is the heart of the book and cannot be deleted.")
        token = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}"
        kept = claude_dir() / TRASH_NAME / token
        kept.mkdir(parents=True)
        (kept / "note.md").write_bytes(data)
        meta = {"network": slug, "root": str(root), "id": rel}
        (kept / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        path.unlink()
    changed(net)
    BUS.publish("delete", slug, [rel], source="lens")
    return {"ok": True, "id": rel, "trash": token, "graph": graph_response(slug)}


def restore_note(request: dict) -> dict:
    if request.get("book"):
        return restore_book(str(request["book"]))
    token = str(request.get("trash") or "")
    if not TRASH_ID.fullmatch(token):
        raise ApiError(400, "That is not a trash entry.")
    kept = claude_dir() / TRASH_NAME / token
    with write_lock:
        meta = read_json(kept / "meta.json")
        if not isinstance(meta, dict):
            raise ApiError(404, "There is nothing to restore under that entry.")
        net = network(str(meta.get("network")))
        root: pathlib.Path = net["root"]
        if str(root) != meta.get("root") or not root.is_dir():
            raise ApiError(409, f"The library no longer points to the folder the note came from. The copy stays in {short(kept)}.")
        rel = str(meta.get("id"))
        path = safe_note_path(root, rel, net["personal"])
        data = (kept / "note.md").read_bytes()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, "xb") as out:  # never overwrites
                out.write(data)
        except FileExistsError:
            raise ApiError(409, f"A note named {path.name} exists again. The deleted copy stays in {short(kept)}.") from None
        shutil.rmtree(kept, ignore_errors=True)
    changed(net)
    graph = graph_response(net["slug"])
    publish_note_event("create", net["slug"], rel, graph)
    return {"ok": True, "id": rel, "network": net["slug"], "graph": graph}


dream_lock = threading.Lock()
# One consolidation job at a time. The page starts it and polls it, so no request stays open.
dream_job: dict = {"id": 0, "state": "idle"}


def plural(count: int, word: str, many: str = "") -> str:
    return f"{count} {word if count == 1 else many or word + 's'}"


def run_dream() -> dict:
    """Run `mem sleep` once and describe what it did."""
    started = time.time()
    try:
        result = mem_run(["--json", "sleep"], DREAM_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ApiError(504, "mem sleep did not finish within 10 minutes.") from None
    if result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise ApiError(500, "mem sleep failed: " + (detail[-1][:300] if detail else f"exit {result.returncode}"))
    try:
        report = json.loads(result.stdout)
    except ValueError:
        report = {}
    seconds = round(time.time() - started, 1)
    if report.get("slept") is False:
        message = str(report.get("reason") or "Nothing was due.")
    else:
        message = " · ".join([
            plural(int(report.get("inspected") or 0), "memory", "memories") + " inspected",
            plural(len(report.get("actions") or []), "action"),
            plural(len(report.get("proposals") or []), "proposal"),
            f"{seconds}s",
        ])
    return {"message": message, "seconds": seconds, "report": report}


def dream_worker() -> None:
    try:
        outcome = {"state": "done", **run_dream()}
    except ApiError as error:
        outcome = {"state": "failed", "error": error.message}
    except Exception as error:  # the page must always get a final state
        print(f"dream: {error!r}", file=sys.stderr, flush=True)
        outcome = {"state": "failed", "error": f"{type(error).__name__}: {error}"}
    with dream_lock:
        dream_job.update(outcome)


def start_dream() -> dict:
    """Start a pass, or report the one already running."""
    with dream_lock:
        started = dream_job["state"] != "running"
        if started:
            number = dream_job["id"] + 1
            dream_job.clear()
            dream_job.update(id=number, state="running")
            threading.Thread(target=dream_worker, daemon=True).start()
        return {"ok": True, "started": started, **dream_job}


def dream_status() -> dict:
    with dream_lock:
        return {"ok": True, **dream_job}


# ---------------------------------------------------------------- librarian events

LIBRARIAN_KINDS = {"search", "read", "edit", "delete", "create",
                   "book_birth", "book_delete", "book_open", "book_close", "library_read", "library_edit", "extract_spark"}
LIBRARIAN_KEEP = 256
LIBRARIAN_MAX_TARGETS = 16
WATCH_SECONDS = 1.2
# A change the watcher sees is dropped when an event already named that note this recently.
CLAIM_SECONDS = 4.0
STREAM_SECONDS = 600
STOPPING = threading.Event()


def claim_key(target: str) -> str:
    """The note a target names, as its bare file name: ids, paths and memory names all match."""
    name = target.replace("\\", "/").rsplit("/", 1)[-1]
    return (name[:-3] if name.lower().endswith(".md") else name).lower()


class EventBus:
    """Recent memory operations, for the Librarian animation. Publishing never blocks a caller."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.events: list[dict] = []
        self.seq = 0
        self.claims: dict[tuple[str, str], float] = {}

    def publish(self, kind: str, network: str, targets: list[str], links: list[str] | None = None,
                source: str = "lens", degree: int | None = None, claim: bool = True, extra: dict | None = None) -> dict:
        with self.cond:
            self.seq += 1
            event = {"seq": self.seq, "kind": kind, "network": network, "targets": targets,
                     "links": links or [], "source": source, "time": time.time(), **(extra or {})}
            if degree is not None:
                event["degree"] = degree
            self.events.append(event)
            del self.events[:-LIBRARIAN_KEEP]
            now = time.monotonic()
            for target in targets if claim else []:
                self.claims[(network, claim_key(target))] = now
            if len(self.claims) > 4 * LIBRARIAN_KEEP:
                self.claims = {k: t for k, t in self.claims.items() if now - t < CLAIM_SECONDS}
            self.cond.notify_all()
        return event

    def claim(self, network: str, target: str) -> None:
        """Mark a change as already handled, so the file watcher stays quiet about it."""
        with self.cond:
            self.claims[(network, claim_key(target))] = time.monotonic()

    def claimed(self, network: str, target: str, since: float) -> bool:
        with self.cond:
            return self.claims.get((network, claim_key(target)), -1.0) >= since

    def after(self, seq: int) -> list[dict]:
        with self.cond:
            return [e for e in self.events if e["seq"] > seq]

    def wait(self, seq: int, timeout: float) -> list[dict]:
        with self.cond:
            self.cond.wait_for(lambda: self.seq > seq or STOPPING.is_set(), timeout)
            return [e for e in self.events if e["seq"] > seq]


BUS = EventBus()


def publish_note_event(kind: str, slug: str, rel: str, graph: dict) -> None:
    node = next((n for n in graph["nodes"] if n["id"] == rel), None)
    links = sorted(set(node["out"]) | set(node["backlinks"])) if node else []
    BUS.publish(kind, slug, [rel], links=links, source="lens", degree=len(links))


def text_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v)[:300] for v in value if isinstance(v, (str, int)) and str(v).strip()][:LIBRARIAN_MAX_TARGETS]


def same_store(value) -> bool:
    try:
        return os.path.normcase(str(expand(str(value)).resolve())) == os.path.normcase(str(store_path().resolve()))
    except (OSError, ValueError):
        return False


def vault_copies() -> dict[str, str]:
    """Personal notes imported from a notes vault, by their path inside that vault."""
    copies = {}
    for note in load_notes(store_path(), True):
        fields, _ = parse_frontmatter(note["raw"])
        value = str(fields.get("vault_path") or "").replace("\\", "/").strip("/")
        if value.lower().endswith(".md"):
            copies[value.lower()] = note["id"]
    return copies


def note_for_file(value: str, copies: dict[str, str]) -> tuple[str, str] | None:
    """The (network, note id) a file on disk is: in the store, in a book, or a vault page with a copy."""
    try:
        path = expand(value).resolve()
    except (OSError, ValueError):
        return None
    if path.suffix.lower() != ".md":
        return None
    for net in [network("personal"), *({**b, "personal": False} for b in books())]:
        try:
            return net["slug"], path.relative_to(net["root"].resolve()).as_posix()
        except (ValueError, OSError):
            continue
    text = path.as_posix().lower()
    for rel, note_id in copies.items():
        if text.endswith("/" + rel):
            root = pathlib.Path(path.as_posix()[: -len(rel)])
            # A vault, not any folder that happens to hold a file of the same name.
            others = [r for r in copies if r != rel][:6]
            if sum((root / r).is_file() for r in others) >= min(2, len(others)):
                return "personal", note_id
    return None


def librarian_event(request: dict) -> dict:
    kind = request.get("kind")
    if kind not in LIBRARIAN_KINDS:
        raise ApiError(400, "kind must be one of " + ", ".join(sorted(LIBRARIAN_KINDS)) + ".")
    # The engine names the store it wrote to; another store (a test, say) is not this graph.
    if request.get("store") and not same_store(request["store"]):
        return {"ok": True, "ignored": "another store"}
    links = text_list(request.get("links"))
    degree = request.get("degree")
    degree = degree if isinstance(degree, int) and not isinstance(degree, bool) else len(links)
    source = str(request.get("source") or "client")[:24]
    targets = text_list(request.get("targets"))
    if request.get("files"):
        # Absolute paths from a tool call: only notes of a graph count, everything else is dropped.
        copies, grouped = vault_copies(), {}
        for value in targets:
            found = note_for_file(value, copies)
            if found and found[1] not in grouped.setdefault(found[0], []):
                grouped[found[0]].append(found[1])
        seqs = [BUS.publish(kind, slug, ids, links, source=source, degree=degree)["seq"] for slug, ids in grouped.items() if ids]
        return {"ok": True, "seq": seqs[-1] if seqs else BUS.seq, "matched": sum(map(len, grouped.values()))}
    # An extracted spark names the Library note it came from.
    extra = {key: re.sub(r"[^A-Za-z0-9_.\-]", "", str(request[key]))[:120] for key in ("book", "note", "delivery") if request.get(key)}
    event = BUS.publish(kind, str(request.get("network") or "personal")[:80], targets, links, source=source,
                        degree=degree, extra=extra)
    return {"ok": True, "seq": event["seq"]}


def store_snapshot(root: pathlib.Path) -> dict[str, tuple[int, int]]:
    """Personal notes by id, and Library notes as `books/<slug>/<id>`."""
    snap = {rel: (stat.st_mtime_ns, stat.st_size) for rel, _, stat in note_files(root, True)}
    shelf = root / LIBRARY_DIR
    if shelf.is_dir():
        for folder in sorted(p for p in shelf.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))):
            for rel, _, stat in note_files(folder, False):
                snap[f"{LIBRARY_DIR}/{folder.name}/{rel}"] = (stat.st_mtime_ns, stat.st_size)
    return snap


def watched_event(kind: str, rel: str, known: set[str]) -> tuple[str, str, str]:
    """(kind, network, target) of a change the watcher saw, in Library terms for book notes."""
    if not rel.startswith(LIBRARY_DIR + "/"):
        return kind, "personal", rel
    _, slug, note = rel.split("/", 2)
    if kind == "create" and slug not in known:
        return "book_birth", slug, slug
    return ("library_edit" if kind == "edit" else kind), slug, note


def snapshot_books(snap: dict) -> set[str]:
    return {rel.split("/", 2)[1] for rel in snap if rel.startswith(LIBRARY_DIR + "/")}


def watch_store() -> None:
    """Turn direct file changes in the personal store into events that nothing else announced."""
    root, seen, pending, known = None, {}, {}, set()
    while not STOPPING.wait(WATCH_SECONDS):
        try:
            current_root = store_path()
            snap = store_snapshot(current_root)
        except OSError:
            continue
        now = time.monotonic()
        if current_root != root:
            root, seen, pending, known = current_root, snap, {}, snapshot_books(snap)
            continue
        for rel in snap.keys() - seen.keys():
            pending[rel] = ("create", now)
        for rel in seen.keys() - snap.keys():
            pending[rel] = ("delete", now)
        for rel in snap.keys() & seen.keys():
            if snap[rel] != seen[rel]:
                pending.setdefault(rel, ("edit", now))
        seen = snap
        for rel, (kind, at) in sorted(pending.items(), key=lambda item: item[1][1]):
            # One more round gives the writer time to announce the change itself.
            if now - at < WATCH_SECONDS * 0.9:
                continue
            del pending[rel]
            event_kind, net, target = watched_event(kind, rel, known)
            if event_kind == "book_birth":
                known.add(net)
                # The birth announces the book; its first note follows as a normal create.
                if not BUS.claimed(net, target, at - CLAIM_SECONDS):
                    BUS.publish(event_kind, net, [target], source="watch", claim=False)
                event_kind, target = "create", rel.split("/", 2)[2]
            if not BUS.claimed(net, target, at - CLAIM_SECONDS):
                BUS.publish(event_kind, net, [target], source="watch", claim=False)


# ---------------------------------------------------------------- Library: book notes, clusters, books

BOOK_HUB = "book-index"
PILLAR_TYPES = ("pillar", "theme")
HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
LIBRARY_ROUTE = re.compile(r"/api/library/(books|clusters)/([^/]+)(?:(/notes(?:/(.+))?)|(/wiki))?")


def clean_title(value) -> str:
    title = value.strip() if isinstance(value, str) else ""
    if not title or len(title) > 120 or any(ord(c) < 32 for c in title):
        raise ApiError(400, "A name needs 1 to 120 characters on one line.")
    return title


def write_text_atomic(path: pathlib.Path, text: str, newline: str = "\n") -> None:
    temp = path.with_name(f".{path.name}.lens-tmp")
    try:
        temp.write_bytes(text.replace("\n", newline).encode("utf-8"))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def book_folder(slug: str) -> pathlib.Path:
    # Only a folder the Library itself lists: the slug from the URL is never joined into a path.
    folder = next((f for f in library_folders() if f.name == slug and slug != "personal"), None)
    if folder is None:
        raise ApiError(404, f"No Library book named '{slug}'.")
    return folder


def find_book_note(folder: pathlib.Path, note: str) -> str:
    """The id of an existing note, from its slug or relative path, never leaving the book folder."""
    rel = (note if note.lower().endswith(".md") else f"{note}.md").replace("\\", "/")
    safe_note_path(folder, rel, False)
    listed = [r for r, _, _ in note_files(folder, False)]
    found = rel if rel in listed else next((r for r in listed if r.lower() == rel.lower()), None)
    if found is None:
        raise ApiError(404, f"The book has no note named '{note}'.")
    safe_note_path(folder, found, False)
    return found


def floating_notes(graph: dict) -> list[str]:
    if len(graph["nodes"]) < 2:
        return []
    return [n["id"] for n in graph["nodes"] if not n["out"] and not n["backlinks"]]


def book_note(slug: str, rel: str, graph: dict) -> dict:
    node = next((n for n in graph["nodes"] if n["id"] == rel), None)
    if node is None:
        raise ApiError(404, "That note is not visible in the book.")
    titles = {n["id"]: n["title"] for n in graph["nodes"]}
    fields, _ = parse_frontmatter(node["raw"])
    return {**node, "book": slug, "type": str(fields.get("type") or "concept"), "path": f"{LIBRARY_DIR}/{slug}/{rel}",
            "backlinkNotes": [{"id": i, "title": titles[i]} for i in node["backlinks"]]}


def book_note_response(slug: str, rel: str, graph: dict | None = None) -> dict:
    graph = graph or build_graph(book_folder(slug), False)
    return {"ok": True, "id": rel, "note": book_note(slug, rel, graph), "floating": floating_notes(graph)}


def save_book_note(slug: str, note: str, request: dict) -> dict:
    rel = find_book_note(book_folder(slug), note)
    saved = save_note({"network": slug, "id": rel, "content": request.get("content"), "baseHash": request.get("baseHash")})
    return book_note_response(slug, rel, saved["graph"])


def delete_book_note(slug: str, note: str, request: dict) -> dict:
    rel = find_book_note(book_folder(slug), note)
    removed = delete_note({"network": slug, "id": rel, "baseHash": request.get("baseHash")})
    rebuild_wikis()
    return {**removed, "floating": floating_notes(removed["graph"])}


def create_book_note(slug: str, request: dict) -> dict:
    """A new note inside a book, always linked into it so the book keeps no floating notes."""
    folder = book_folder(slug)
    title = clean_title(request.get("title"))
    content = request.get("content", "")
    if not isinstance(content, str):
        raise ApiError(400, "content must be text.")
    content = content.replace("\r\n", "\n")
    name = slugify(title)
    rel = f"{name}.md"
    taken = ApiError(409, f"A note named {rel} already exists in this book. Choose another title.")
    with write_lock:
        existing = build_graph(folder, False)["nodes"]
        if any(n["name"].lower() == name for n in existing):
            raise taken
        by_key: dict[str, dict] = {}
        for node in existing:
            for key in (node["name"].lower(), node["id"][:-3].lower(), slugify(node["title"])):
                by_key.setdefault(key, node)
        types = {n["id"]: str(parse_frontmatter(n["raw"])[0].get("type") or "") for n in existing}
        parent = None
        wanted = str(request.get("parent") or "")
        if wanted:
            parent = by_key.get(link_key(wanted))
            if parent is None:
                raise ApiError(400, f"The book has no note named '{wanted}' to link to.")
        parent = parent or by_key.get(BOOK_HUB) or next(
            (n for n in existing if types[n["id"]] in PILLAR_TYPES), existing[0] if existing else None)
        _, body = parse_frontmatter(content)
        targets = WIKILINK.findall(INLINE_CODE.sub("", FENCE.sub("", body)))
        if parent and not any(link_key(t) in by_key for t in targets):
            content = f"{content.rstrip()}\n\n## Links\n- [[{parent['name']}]]\n".lstrip("\n")
        if not content.startswith("---\n"):
            if not re.search(r"^#\s", content, re.M):
                content = f"# {title}\n\n{content}"
            front = ["---", f"title: {json.dumps(title, ensure_ascii=False)}", "type: principle", f"book: {slug}"]
            if parent and types[parent["id"]] in PILLAR_TYPES:
                front.append(f"pillar: {parent['name']}")
            content = "\n".join([*front, f"created: {dt.date.today().isoformat()}", "---", "", ""]) + content
        if not content.endswith("\n"):
            content += "\n"
        if len(content.encode("utf-8")) > MAX_NOTE_BYTES:
            raise ApiError(413, "The note is larger than 1 MB.")
        path = safe_note_path(folder, rel, False)
        try:
            with open(path, "xb") as out:  # never overwrites
                out.write(content.encode("utf-8"))
        except FileExistsError:
            raise taken from None
        hub = by_key.get(BOOK_HUB)
        if hub and list_in_wiki(folder / hub["id"], name, title):
            # The listing is part of this creation: no separate visit to the hub.
            BUS.claim(slug, hub["id"])
    changed(network(slug))
    rebuild_wikis()
    graph = graph_response(slug)
    publish_note_event("create", slug, rel, graph)
    return {**book_note_response(slug, rel, graph), "linked": parent["id"] if parent else None}


def list_in_wiki(hub: pathlib.Path, name: str, title: str) -> bool:
    """Add `- [[name]]` under the Book Wiki's `## Notes` section, unless the wiki links the note already."""
    data = hub.read_bytes()
    newline = "\r\n" if b"\r\n" in data else "\n"
    text = data.decode("utf-8-sig", "replace").replace("\r\n", "\n")
    _, body = parse_frontmatter(text)
    wanted = {name.lower(), slugify(title)}
    if any(link_key(t) in wanted for t in WIKILINK.findall(INLINE_CODE.sub("", FENCE.sub("", body)))):
        return False
    line = f"- [[{name}]]"
    section = re.search(r"^##[ \t]+Notes[ \t]*$", text, re.M | re.I)
    if section:
        following = re.search(r"^#{1,2}[ \t]", text[section.end():], re.M)
        at = section.end() + following.start() if following else len(text)
        text = f"{text[:at].rstrip()}\n{line}\n" + (f"\n{text[at:]}" if following else "")
    else:
        text = f"{text.rstrip()}\n\n## Notes\n{line}\n"
    write_text_atomic(hub, text, newline)
    return True


def load_registry() -> tuple[pathlib.Path, dict, list]:
    """books/_clusters.json ready to be edited. A file that cannot be read is never overwritten."""
    if not library_root().is_dir():
        raise ApiError(404, "There is no Library folder.")
    path = library_root() / CLUSTERS_FILE
    data = read_json(path) if path.is_file() else {}
    if not isinstance(data, (dict, list)):
        raise ApiError(500, "books/_clusters.json is not valid JSON, so it was left unchanged.")
    data = data if isinstance(data, dict) else {"clusters": data}
    if not isinstance(data.get("clusters"), list):
        data["clusters"] = []
    return path, data, data["clusters"]


def write_registry(path: pathlib.Path, data: dict) -> None:
    write_text_atomic(path, json.dumps(data, indent=2, ensure_ascii=False))


def cluster_row(rows: list, cid: str) -> tuple[dict, list[str]]:
    """A cluster's registry row and member books. A cluster that so far exists only as a domain gets its row here."""
    registry = [r for r in rows if isinstance(r, dict) and r.get("id")]
    members = {slug: c for slug, c in book_clusters(rows).items() if str(c["id"]) == cid}
    row = next((r for r in registry if str(r["id"]) == cid), None)
    if row is None:
        if not members:
            raise ApiError(404, f"There is no cluster named '{cid}'.")
        found = next(iter(members.values()))
        row = {"id": cid, "name": str(found.get("name") or cid), "color": str(found.get("color") or ""),
               "description": "", "books": []}
        rows.append(row)
    return row, list(members)


def update_cluster(cid: str, request: dict) -> dict:
    """Rename or recolour a cluster. Its pinned angle is never touched."""
    name = clean_title(request["name"]) if "name" in request else None
    color = request.get("color")
    if color is not None and not (isinstance(color, str) and HEX_COLOR.fullmatch(color)):
        raise ApiError(400, "color must be #RRGGBB.")
    if name is None and color is None:
        raise ApiError(400, "Send a name, a color, or both.")
    with write_lock:
        path, data, rows = load_registry()
        row, members = cluster_row(rows, cid)
        if name is not None:
            others = (r for r in rows if r is not row and isinstance(r, dict))
            if any(name.lower() in (str(r.get("id")).lower(), str(r.get("name") or "").lower()) for r in others):
                raise ApiError(409, f"Another cluster is already called {name}.")
            # Books that joined by the old name stay members under the new one.
            row["books"] = list(dict.fromkeys([*(row.get("books") or []), *members]))
            row["name"] = name
        if color is not None:
            row["color"] = color.upper()
        write_registry(path, data)
    rebuild_wikis()
    return {"ok": True, "cluster": row}


def set_field(text: str, key: str, value: str) -> str:
    """Set one flat frontmatter field, adding the frontmatter block when there is none."""
    line = f"{key}: {json.dumps(value, ensure_ascii=False)}"
    match = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?=\n|\Z)", text, re.S)
    if not match:
        return f"---\n{line}\n---\n\n{text}"
    block, found = re.subn(rf"^{re.escape(key)}:.*$", lambda _: line, match.group(1), count=1, flags=re.M)
    if not found:
        block = f"{line}\n{block}"
    return text[: match.start(1)] + block + text[match.end(1):]


def retitle_hub(hub: pathlib.Path, old: str, title: str) -> None:
    data = hub.read_bytes()
    newline = "\r\n" if b"\r\n" in data else "\n"
    text = data.decode("utf-8-sig", "replace").replace("\r\n", "\n")
    fields, body = parse_frontmatter(text)
    # A heading that repeats the old title follows the new one.
    heading = re.search(r"^#[ \t]+(.+?)[ \t]*$", body, re.M)
    if heading and heading.group(1) in (old, str(fields.get("title") or "")):
        text = text[: len(text) - len(body)] + body[: heading.start()] + f"# {title}" + body[heading.end():]
    text = set_field(text, "title", title)
    if "book_title" in fields:
        text = set_field(text, "book_title", title)
    write_text_atomic(hub, text, newline)


def update_book(slug: str, request: dict) -> dict:
    """Rename a book's display title, move it to another existing cluster, or both. The folder keeps its name."""
    folder = book_folder(slug)
    title = clean_title(request["title"]) if "title" in request else None
    target = request.get("cluster_id")
    if target is not None and not (isinstance(target, str) and target):
        raise ApiError(400, "cluster_id must name a cluster.")
    secondary = request.get("secondary_clusters")
    if secondary is not None and not (isinstance(secondary, list) and all(isinstance(c, str) for c in secondary)):
        raise ApiError(400, "secondary_clusters must be a list of cluster ids.")
    if title is None and target is None and secondary is None:
        raise ApiError(400, "Send a title, a cluster_id, secondary_clusters, or any of them.")
    hub, meta_path = folder / f"{BOOK_HUB}.md", folder / "book.json"
    with write_lock:
        path, data, rows = load_registry()
        meta = read_json(meta_path) if meta_path.is_file() else None
        if meta_path.is_file() and not isinstance(meta, dict):
            raise ApiError(500, f"{slug}/book.json is not valid JSON, so nothing was changed.")
        if target is not None:
            row, _ = cluster_row(rows, target)
            for other in rows:
                if isinstance(other, dict) and slug in (other.get("books") or []):
                    other["books"] = [b for b in other["books"] if b != slug]
            row["books"] = [*(row.get("books") or []), slug]
            if meta is not None:
                meta["cluster"] = meta["primary_cluster"] = target
        if secondary is not None or target is not None:
            if meta is None:
                meta = {}
            home = target or str(book_clusters(rows)[slug]["id"])
            wanted = cluster_ids(secondary) if secondary is not None else cluster_ids(meta.get("secondary_clusters"))
            meta["secondary_clusters"] = [c for c in wanted if c != home]
        if title is not None:
            old = library_meta(folder)["title"]
            if meta is None and not hub.is_file():
                meta = {}
            if meta is not None:
                meta["title"] = title
            if hub.is_file():
                retitle_hub(hub, old, title)
            titles = data.get("titles") if isinstance(data.get("titles"), dict) else {}
            data["titles"] = {**titles, slug: title}
        if meta is not None:
            write_text_atomic(meta_path, json.dumps(meta, indent=2, ensure_ascii=False))
        write_registry(path, data)
    if title is not None and hub.is_file():
        # Renaming is not a visit: the file watcher must not send the Librarian to the hub.
        BUS.claim(slug, hub.name)
        reindex_book(folder)
    rebuild_wikis()
    listed = next(b for b in library_response()["books"] if b["slug"] == slug)
    return {"ok": True, "book": {k: listed[k] for k in ("slug", "title", "cluster", "clusterName", "color", "secondary_clusters")}}


# Names Windows reserves for devices, plus the Lens's own network name.
RESERVED_SLUGS = {"personal", "con", "prn", "aux", "nul", *(f"{p}{n}" for p in ("com", "lpt") for n in range(1, 10))}
BOOK_TRASH = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*-\d{8}-\d{6}(?:-\d+)?")
TRASH_META = ".lens-trash.json"


def cluster_placement():
    """`book_extract.py`, whose pinned-angle and colour rules the book-to-network skill already uses."""
    for root in repo_roots():
        script = root / "scripts" / "book_extract.py"
        if script.is_file():
            spec = importlib.util.spec_from_file_location("lens_book_extract", script)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    return None


def free_book_slug(title: str) -> str:
    base = slugify(title, "book")
    taken = {book["slug"].lower() for book in books()} | RESERVED_SLUGS
    slug, n = base, 2
    while slug in taken or (library_root() / slug).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


def add_cluster(rows: list, wanted: dict) -> dict:
    """A new registry row in the widest empty arc around Core. No existing angle is touched."""
    name = clean_title(wanted.get("name"))
    color = wanted.get("color") or ""
    if color and not (isinstance(color, str) and HEX_COLOR.fullmatch(color)):
        raise ApiError(400, "color must be #RRGGBB.")
    known = [*rows, *book_clusters(rows).values()]
    ids = {str(r.get("id")).lower() for r in known if isinstance(r, dict)}
    if any(name.lower() in (str(r.get("id")).lower(), str(r.get("name") or "").lower()) for r in known if isinstance(r, dict)):
        raise ApiError(409, f"A cluster called {name} already exists. Choose it from the list.")
    base = slugify(name, "cluster")
    cid, n = base, 2
    while cid in ids:
        cid, n = f"{base}-{n}", n + 1
    row = {"id": cid, "name": name, "color": color.upper(), "description": "", "books": []}
    placement = cluster_placement()
    if placement:
        placed = [r for r in rows if isinstance(r, dict)]
        row["angle"], row["ring"] = placement.next_angle(placed, cid)
        row["color"] = row["color"] or placement.next_colour(placed, row["angle"])
    rows.append(row)
    return row


def book_clusters(rows: list) -> dict[str, dict]:
    """Each Library book's current cluster, by book slug."""
    registry = [r for r in rows if isinstance(r, dict) and r.get("id")]
    return {f.name: cluster_of(library_meta(f), registry) for f in library_folders()}


def library_entry(slug: str) -> dict:
    return next(b for b in library_response()["books"] if b["slug"] == slug)


def create_book(request: dict) -> dict:
    """A new book whose only note is its central wiki, registered in a cluster."""
    title = clean_title(request.get("title"))
    wiki = clean_title(request.get("wiki_title") or title)
    summary = " ".join(str(request.get("summary") or "").split())[:200]
    cid, new = request.get("cluster_id"), request.get("new_cluster")
    if bool(cid) == bool(new) or (cid and not isinstance(cid, str)) or (new and not isinstance(new, dict)):
        raise ApiError(400, "Send either cluster_id or new_cluster {name, color}.")
    secondary = request.get("secondary_clusters") or []
    if not (isinstance(secondary, list) and all(isinstance(c, str) for c in secondary)):
        raise ApiError(400, "secondary_clusters must be a list of cluster ids.")
    if not store_path().is_dir():
        raise ApiError(404, "The memory store folder does not exist.")
    with write_lock:
        library_root().mkdir(exist_ok=True)
        path, data, rows = load_registry()
        row = add_cluster(rows, new) if new else cluster_row(rows, cid)[0]
        slug = free_book_slug(title)
        folder = library_root() / slug
        folder.mkdir()
        related = [c for c in cluster_ids(secondary) if c != str(row["id"])]
        front = [f"title: {json.dumps(wiki, ensure_ascii=False)}", f"book: {slug}", f"cluster: {json.dumps(str(row['id']), ensure_ascii=False)}",
                 f"summary: {json.dumps(summary, ensure_ascii=False)}", "role: book-wiki", "type: framework",
                 *([f"secondary_clusters: {json.dumps(related)}"] if related else []),
                 f"created: {dt.date.today().isoformat()}"]
        # book.json is what the SessionStart catalog reads: title, domain, clusters and the when-to-consult line.
        meta = {"title": title, "domain": str(row["id"]), "cluster": str(row["id"]), "primary_cluster": str(row["id"]),
                "secondary_clusters": related, "summary": summary}
        try:
            write_text_atomic(folder / f"{BOOK_HUB}.md", "\n".join(["---", *front, "---", "", ""]))
            write_text_atomic(folder / "book.json", json.dumps(meta, indent=2, ensure_ascii=False))
            row["books"] = [*(b for b in row.get("books") or [] if b != slug), slug]
            write_registry(path, data)
        except OSError:
            shutil.rmtree(folder, ignore_errors=True)  # only the folder made a moment ago
            raise
        BUS.publish("book_birth", slug, [slug], source="lens")
        BUS.claim(slug, f"{BOOK_HUB}.md")
    reindex_book(folder)
    rebuild_wikis()
    graph = build_graph(folder, False)
    return {"ok": True, "slug": slug, "book": library_entry(slug), "cluster": row,
            "note": book_note(slug, f"{BOOK_HUB}.md", graph)}


def delete_book(slug: str) -> dict:
    """Move a whole book to the Lens trash, and drop its cluster when that leaves it empty."""
    folder = book_folder(slug)
    with write_lock:
        path, data, rows = load_registry()
        cid = str(book_clusters(rows)[slug]["id"])
        notes = [rel for rel, _, _ in note_files(folder, False)]
        shelf = claude_dir() / TRASH_NAME / "books"
        shelf.mkdir(parents=True, exist_ok=True)
        base = f"{slugify(slug, 'book')}-{time.strftime('%Y%m%d-%H%M%S')}"
        name, n = base, 2
        while (shelf / name).exists():
            name, n = f"{base}-{n}", n + 1
        kept = shelf / name
        # Claimed first: the file watcher must not report the notes one by one.
        for rel in notes:
            BUS.claim(slug, rel)
        try:
            os.rename(folder, kept)
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise ApiError(409, "A file of this book is in use, so nothing was moved. Close it and try again.") from None
            shutil.move(str(folder), str(kept))
        for row in rows:
            if isinstance(row, dict) and slug in (row.get("books") or []):
                row["books"] = [b for b in row["books"] if b != slug]
        if isinstance(data.get("titles"), dict):
            data["titles"].pop(slug, None)
        row = next((r for r in rows if isinstance(r, dict) and str(r.get("id")) == cid), None)
        emptied = not any(str(c["id"]) == cid for c in book_clusters(rows).values())
        if row is not None and emptied:
            rows.remove(row)
        # What an undo needs to put the book back where it was.
        write_text_atomic(kept / TRASH_META, json.dumps({"slug": slug, "cluster_id": cid, "cluster": row}, ensure_ascii=False))
        write_registry(path, data)
        BUS.publish("book_delete", slug, [slug], source="lens", extra={"cluster_removed": cid if emptied else ""})
    rebuild_wikis()
    return {"ok": True, "slug": slug, "trash": name, "cluster_removed": cid if emptied else None}


def restore_book(name: str) -> dict:
    if not BOOK_TRASH.fullmatch(name):
        raise ApiError(400, "That is not a trash entry.")
    kept = claude_dir() / TRASH_NAME / "books" / name
    with write_lock:
        meta = read_json(kept / TRASH_META)
        if not isinstance(meta, dict) or not re.fullmatch(r"[^\\/.:][^\\/:]*", str(meta.get("slug") or "")):
            raise ApiError(404, "There is nothing to restore under that entry.")
        slug, cid = str(meta["slug"]), str(meta.get("cluster_id") or "")
        library_root().mkdir(exist_ok=True)
        path, data, rows = load_registry()
        folder = library_root() / slug
        if folder.exists():
            raise ApiError(409, f"A book folder named {slug} exists again. The deleted copy stays in {short(kept)}.")
        shutil.move(str(kept), str(folder))
        (folder / TRASH_META).unlink(missing_ok=True)
        row = next((r for r in rows if isinstance(r, dict) and str(r.get("id")) == cid), None)
        saved = meta.get("cluster")
        if row is None and isinstance(saved, dict):
            row = {**saved, "books": []}
            # A newer cluster may stand where this one was; then it takes the widest empty arc instead.
            placement = cluster_placement()
            if placement and isinstance(row.get("angle"), (int, float)) and any(
                    isinstance(r.get("angle"), (int, float)) and r.get("ring", 0) == row.get("ring", 0)
                    and placement.angle_gap(r["angle"], row["angle"]) < 0.25 for r in rows if isinstance(r, dict)):
                row["angle"], row["ring"] = placement.next_angle(rows, cid)
            rows.append(row)
        if row is not None:
            row["books"] = [*(b for b in row.get("books") or [] if b != slug), slug]
        write_registry(path, data)
        BUS.publish("book_birth", slug, [slug], source="lens")
        for rel, _, _ in note_files(folder, False):
            BUS.claim(slug, rel)
    reindex_book(folder)
    rebuild_wikis()
    return {"ok": True, "slug": slug, "book": library_entry(slug)}


# ---------------------------------------------------------------- quick search

SEARCH_LIMIT = 20
search_cache: dict[str, tuple[tuple[int, int], dict]] = {}


def search_records(root: pathlib.Path, personal: bool) -> list[dict]:
    """Title and first line of every note, read again only when its file changed."""
    found = []
    for rel, path, stat in note_files(root, personal):
        if personal and rel.split("/", 1)[0] in SYSTEM_LOG_DIRS:
            continue
        key, stamp = str(path), (stat.st_mtime_ns, stat.st_size)
        cached = search_cache.get(key)
        if cached is None or cached[0] != stamp:
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
            except OSError:
                continue
            fields, body = parse_frontmatter(text)
            heading = re.search(r"^#\s+(.+?)\s*$", FENCE.sub("", body), re.M)
            title = fields.get("title") or (heading.group(1) if heading else None) or fields.get("name") or path.stem
            first = next((line.strip() for line in body.split("\n") if line.strip() and not line.startswith(("#", "---", "```"))), "")
            cached = search_cache[key] = (stamp, {"title": str(title), "stem": path.stem,
                                                  "snippet": str(fields.get("abstract") or first)[:160]})
        found.append({"id": rel, **cached[1]})
    return found


def title_score(query: str, words: list[str], title: str, stem: str = "") -> int:
    text, slug = title.casefold(), stem.casefold().replace("-", " ")
    if text == query:
        return 100
    if text.startswith(query):
        return 80
    if all(word in text for word in words):
        return 60
    return 50 if slug and all(word in slug for word in words) else 0


def fts_hits(database: pathlib.Path, sql: str, words: list[str]) -> list[tuple]:
    """Rows of a full-text query, every word as a prefix. A missing or busy index simply finds nothing."""
    if not database.is_file():
        return []
    expression = " AND ".join(f'"{word}"*' for word in words)
    try:
        connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=0.5)
        try:
            return connection.execute(sql, (expression,)).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return []


CORE_FTS = ("SELECT r.path, snippet(chunks, 4, '', '', '…', 12) FROM chunks JOIN records r ON r.name = chunks.name "
            "WHERE chunks MATCH ? AND r.invalid_at IS NULL ORDER BY bm25(chunks) LIMIT 40")
BOOK_FTS = ("SELECT slug, snippet(notes_fts, -1, '', '', '…', 12) FROM notes_fts WHERE notes_fts MATCH ? "
            "ORDER BY bm25(notes_fts, 0.0, 6.0, 4.0, 2.0, 1.0, 3.0) LIMIT 20")


def ranked_notes(query: str, words: list[str], records: list[dict], hits: dict[str, str]) -> list[tuple[int, dict, str]]:
    """(score, note, snippet) for notes matched by title or file name, by the full-text index, or both."""
    places = {key: place for place, key in enumerate(hits)}
    found = []
    for note in records:
        key = note["id"] if note["id"] in hits else note["stem"] if note["stem"] in hits else None
        score = title_score(query, words, note["title"], note["stem"])
        if key is not None:
            score += 30 - min(places[key], 20)
        if score:
            found.append((score, note, " ".join((hits.get(key) or note["snippet"]).split())[:160]))
    return found


def search(raw: str, limit: int = SEARCH_LIMIT) -> dict:
    """One ranked list over Core notes, Library books, cluster names and book notes."""
    query = " ".join(raw.split()).casefold()[:200]
    words = re.findall(r"[^\W_]+", query)[:12]
    if not words:
        return {"ok": True, "query": raw, "results": []}
    results: list[tuple[int, dict]] = []

    def add(score: int, scope: str, title: str, slug: str, note_id: str, snippet: str, book: dict | None = None) -> None:
        results.append((score, {
            "scope": scope, "title": title, "slug": slug, "id": note_id, "snippet": snippet,
            "book_slug": book["slug"] if book else "", "book_title": book["title"] if book else "",
            "cluster_name": book["cluster_name"] if book else "", "cluster_color": book["cluster_color"] if book else "",
        }))

    store = store_path()
    hits: dict[str, str] = {}
    for path, snippet in fts_hits(store / ".index" / "index.db", CORE_FTS, words):
        hits.setdefault(str(path).replace("\\", "/"), snippet)
    for score, note, snippet in ranked_notes(query, words, search_records(store, True), hits):
        add(score, "core", note["title"], note["stem"], note["id"], snippet)

    registry = cluster_registry()
    for folder in library_folders():
        meta = library_meta(folder)
        cluster = cluster_of(meta, registry)
        book = {"slug": folder.name, "title": meta["title"], "cluster_name": str(cluster.get("name") or cluster["id"]),
                "cluster_color": str(cluster.get("color") or "") or meta["color"]}
        score = title_score(query, words, meta["title"], folder.name)
        in_cluster = title_score(query, words, book["cluster_name"])
        if score or in_cluster:
            # A book outranks a note that matches equally well.
            add(max(score + 31 if score else 0, in_cluster - 5), "book", meta["title"], folder.name, f"{BOOK_HUB}.md", meta["summary"][:160], book)
        hits = {}
        for slug, snippet in fts_hits(folder / ".index" / "library.db", BOOK_FTS, words):
            hits.setdefault(str(slug), snippet)
        listed = bool(results) and results[-1][1]["scope"] == "book" and results[-1][1]["book_slug"] == folder.name
        for score, note, snippet in ranked_notes(query, words, search_records(folder, False), hits):
            # The wiki carries the book's own name: the book result already stands for it.
            if listed and note["stem"].lower() == BOOK_HUB and note["title"].casefold() == meta["title"].casefold():
                continue
            add(score, "book_note", note["title"], note["stem"], note["id"], snippet, book)

    results.sort(key=lambda item: (-item[0], item[1]["title"].casefold()))
    return {"ok": True, "query": raw, "results": [row for _, row in results[: max(1, min(50, limit))]]}


def library_route(method: str, path: str, request: dict) -> dict:
    match = LIBRARY_ROUTE.fullmatch(path)
    if not match:
        raise ApiError(404, "Not found.")
    kind, name, notes, note, wiki = match.groups()
    name, note = url_unquote(name), url_unquote(note) if note else None
    if kind == "clusters" and wiki and method in ("GET", "HEAD"):
        return cluster_wiki(name)
    if wiki:
        raise ApiError(405, "That method is not allowed here.")
    if kind == "clusters" and not notes and method == "PATCH":
        return update_cluster(name, request)
    if kind == "books" and not notes and method == "PATCH":
        return update_book(name, request)
    if kind == "books" and not notes and method == "DELETE":
        return delete_book(name)
    if kind == "books" and notes and not note and method == "POST":
        return create_book_note(name, request)
    if kind == "books" and note:
        if method in ("GET", "HEAD"):
            return book_note_response(name, find_book_note(book_folder(name), note))
        if method == "PUT":
            return save_book_note(name, note, request)
        if method == "DELETE":
            return delete_book_note(name, note, request)
    raise ApiError(405, "That method is not allowed here.")


# ---------------------------------------------------------------- HTTP

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/support.js": ("support.js", "text/javascript; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP}/{VERSION}"
    timeout = 30

    def log_message(self, *args):
        pass

    def reply(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, data: dict, status: int = 200) -> None:
        self.reply(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def guard(self) -> None:
        # Rejects DNS rebinding: only a loopback name may address this server.
        if (self.headers.get("Host") or "").lower() not in ALLOWED_HOSTS:
            raise ApiError(403, "Unknown host.")

    def run(self, action) -> None:
        try:
            self.guard()
            action()
        except ApiError as error:
            self.json({"ok": False, "error": error.message, **error.extra}, error.status)
        except (BrokenPipeError, ConnectionError):
            pass
        except Exception as error:  # report instead of dropping the connection
            print(f"{self.command} {self.path}: {error!r}", file=sys.stderr, flush=True)
            self.json({"ok": False, "error": f"{type(error).__name__}: {error}"}, 500)

    def do_GET(self):
        self.run(self.get)

    do_HEAD = do_GET

    def do_POST(self):
        self.run(self.post)

    def do_PUT(self):
        self.run(self.change)

    do_PATCH = do_DELETE = do_PUT

    def get(self) -> None:
        url = urlsplit(self.path)
        slug = (parse_qs(url.query).get("network") or ["personal"])[0]
        if url.path in STATIC:
            name, kind = STATIC[url.path]
            self.reply(200, (WEB / name).read_bytes(), kind)
        elif url.path == "/api/health":
            self.json({"app": APP, "version": VERSION, "pid": os.getpid()})
        elif url.path == "/api/networks":
            self.json(networks_response())
        elif url.path == "/api/graph":
            self.json(graph_response(slug))
        elif url.path == "/api/dream":
            self.json(dream_status())
        elif url.path == "/api/search":
            wanted = parse_qs(url.query)
            try:
                limit = int((wanted.get("limit") or [SEARCH_LIMIT])[0])
            except ValueError:
                limit = SEARCH_LIMIT
            self.json(search((wanted.get("q") or [""])[0], limit))
        elif url.path == "/api/state":
            net = network(slug)
            self.json({"signature": signature(net["root"], net["personal"]), "registry": registry_signature(),
                       "library": library_signature()})
        elif url.path == "/api/library":
            self.json(library_response())
        elif url.path == "/api/librarian/events":
            after = self.after_seq(url)
            fresh = after is not None and after <= BUS.seq
            self.json({"ok": True, "seq": BUS.seq, "events": BUS.after(after) if fresh else []})
        elif url.path == "/api/librarian/stream":
            self.stream(self.after_seq(url))
        elif LIBRARY_ROUTE.fullmatch(url.path):
            self.json(library_route("GET", url.path, {}))
        elif url.path == "/favicon.ico":
            self.reply(204, b"", "image/x-icon")
        else:
            raise ApiError(404, "Not found.")

    def after_seq(self, url) -> int | None:
        value = (parse_qs(url.query).get("after") or [self.headers.get("Last-Event-ID") or ""])[0]
        try:
            return max(0, int(value))
        except ValueError:
            return None

    def stream(self, after: int | None) -> None:
        """Server-Sent Events: each memory operation as it is published, plus a ping every 15 s."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "HEAD":
            return
        # A count from before a server restart is ahead of this one: start from now.
        seq = BUS.seq if after is None or after > BUS.seq else after
        self.wfile.write(f"retry: 1500\nevent: hello\ndata: {json.dumps({'seq': BUS.seq})}\n\n".encode("utf-8"))
        self.wfile.flush()
        ends = time.monotonic() + STREAM_SECONDS
        while not STOPPING.is_set() and time.monotonic() < ends:
            events = BUS.wait(seq, 15)
            if not events:
                self.wfile.write(b": ping\n\n")
            for event in events:
                seq = event["seq"]
                self.wfile.write(f"id: {seq}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

    def body(self) -> dict:
        """The JSON body of a writing request, once it is proven to come from this page or a local tool."""
        # A custom header and a JSON type cannot be sent cross-site without a CORS
        # preflight, which this server never grants.
        origin = self.headers.get("Origin")
        if origin and origin.lower() not in {f"http://{h}" for h in ALLOWED_HOSTS}:
            raise ApiError(403, "Cross-site request refused.")
        if self.headers.get("X-Lens") != "1" or not (self.headers.get("Content-Type") or "").startswith("application/json"):
            raise ApiError(403, "Missing request headers.")
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 <= length <= MAX_REQUEST_BYTES:
            raise ApiError(413, "Request too large.")
        try:
            request = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            raise ApiError(400, "The request body is not JSON.") from None
        if not isinstance(request, dict):
            raise ApiError(400, "The request body must be an object.")
        return request

    def change(self) -> None:
        request = self.body()
        self.json(library_route(self.command, urlsplit(self.path).path, request))

    def post(self) -> None:
        request = self.body()
        path = urlsplit(self.path).path
        if path == "/api/library/books":
            self.json(create_book(request))
        elif LIBRARY_ROUTE.fullmatch(path):
            self.json(library_route("POST", path, request))
        elif path == "/api/note":
            self.json(save_note(request))
        elif path == "/api/delete":
            self.json(delete_note(request))
        elif path == "/api/restore":
            self.json(restore_note(request))
        elif path == "/api/dream":
            self.json(start_dream(), 202)
        elif path == "/api/library/angles":
            self.json(save_cluster_angles(request))
        elif path == "/api/librarian/event":
            self.json(librarian_event(request))
        elif path == "/api/shutdown":
            self.json({"ok": True})
            threading.Thread(target=lambda: [s.shutdown() for s in SERVERS], daemon=True).start()
        else:
            raise ApiError(404, "Not found.")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse would let a second server share the port.
    allow_reuse_address = not WINDOWS


class Server6(Server):
    address_family = socket.AF_INET6


SERVERS: list[Server] = []


def serve(standalone: bool = False, watch_pid: int | None = None) -> int:
    try:
        SERVERS.append(Server(("127.0.0.1", PORT), Handler))
    except OSError as error:
        print(f"Cannot listen on 127.0.0.1:{PORT}: {error}", file=sys.stderr)
        return 1
    try:
        # `localhost` resolves to ::1 first on many machines.
        SERVERS.append(Server6(("::1", PORT), Handler))
    except OSError as error:
        print(f"IPv6 loopback unavailable: {error}", file=sys.stderr)
    for extra in SERVERS[1:]:
        threading.Thread(target=extra.serve_forever, daemon=True).start()
    threading.Thread(target=watch_store, daemon=True).start()
    if not standalone:
        threading.Thread(target=watch_claude, args=(watch_pid,), daemon=True).start()
    print(f"Second Brain Lens {VERSION} on {URL} and http://127.0.0.1:{PORT}", flush=True)
    try:
        SERVERS[0].serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STOPPING.set()
        with BUS.cond:
            BUS.cond.notify_all()
        for server in SERVERS:
            server.server_close()
    return 0


# ---------------------------------------------------------------- Claude watchdog

# The server stops after Claude exits, so it never outlives the session that started it.
CLAUDE_PROCESS_NAMES = {"claude", "claude.exe"}
WATCH_INTERVAL = 2.0  # seconds between checks
WATCH_GRACE = 5.0  # seconds without a Claude process before stopping, so a brief restart does not count


def list_processes() -> list[tuple[int, str]]:
    """Every running process as (pid, executable name). Windows and Linux spawn no subprocess."""
    if WINDOWS:
        return windows_processes()
    if sys.platform.startswith("linux"):
        return linux_processes()
    return ps_processes()


def windows_processes() -> list[tuple[int, str]]:
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for name in ("Process32FirstW", "Process32NextW"):
        getattr(kernel, name).argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
        getattr(kernel, name).restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL

    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, ctypes.c_void_p(-1).value):
        return []
    found = []
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found.append((entry.th32ProcessID, entry.szExeFile))
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return found


def linux_processes() -> list[tuple[int, str]]:
    found = []
    with os.scandir("/proc") as entries:
        for entry in entries:
            if not entry.name.isdigit():
                continue
            try:
                found.append((int(entry.name), pathlib.Path(entry.path, "comm").read_text().strip()))
            except OSError:
                continue  # the process exited while it was read
    return found


def ps_processes() -> list[tuple[int, str]]:
    """macOS: `ps` is the process list available without extra libraries."""
    try:
        listing = subprocess.run(["ps", "-A", "-o", "pid=,comm="], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in listing.splitlines():
        pid, _, path = line.strip().partition(" ")
        if pid.isdigit():
            found.append((int(pid), os.path.basename(path.strip())))
    return found


def claude_running(processes: list[tuple[int, str]]) -> bool:
    return any(name.lower() in CLAUDE_PROCESS_NAMES for _, name in processes)


def watch_claude(watch_pid: int | None = None) -> None:
    """Stop the server once Claude (or the watched PID, for tests) has been gone for WATCH_GRACE seconds."""
    last_seen = time.monotonic()
    while not STOPPING.wait(WATCH_INTERVAL):
        processes = list_processes()
        if watch_pid is not None:
            alive = any(pid == watch_pid for pid, _ in processes)
        else:
            alive = claude_running(processes)
        now = time.monotonic()
        if alive:
            last_seen = now
        elif now - last_seen >= WATCH_GRACE:
            print("Claude is not running; stopping the Lens server.", flush=True)
            for server in list(SERVERS):
                threading.Thread(target=server.shutdown, daemon=True).start()
            return


# ---------------------------------------------------------------- launcher

# Variables that tie a process to the Claude session that started it.
SESSION_VARS = (
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_PID", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA",
    "TRACEPARENT",
)
local = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def health() -> dict | None:
    try:
        with local.open(f"http://127.0.0.1:{PORT}/api/health", timeout=1.5) as response:
            data = json.load(response)
        return data if data.get("app") == APP else None
    except (OSError, ValueError, AttributeError):
        return None


def stop() -> bool:
    if health() is None:
        return False
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/api/shutdown", data=b"{}",
        headers={"Content-Type": "application/json", "X-Lens": "1"},
    )
    try:
        local.open(request, timeout=3).close()
    except OSError:
        return False
    for _ in range(40):
        if health() is None:
            return True
        time.sleep(0.1)
    return False


def spawn_detached(log: pathlib.Path, standalone: bool = False) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if k not in SESSION_VARS}
    command = [sys.executable, str(pathlib.Path(__file__).resolve())] + (["--standalone"] if standalone else [])
    with open(log, "ab") as out:
        options = dict(
            args=command, env=env, cwd=str(pathlib.Path.home()),
            stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=True,
        )
        if not WINDOWS:
            return subprocess.Popen(start_new_session=True, **options)
        # A hidden console (not DETACHED_PROCESS) is inherited by `mem` and its
        # children, so no window ever flashes.
        flags = NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
        except OSError:
            return subprocess.Popen(creationflags=flags, **options)


def ensure(standalone: bool = False) -> int:
    running = health()
    if running and running.get("version") == VERSION:
        print(json.dumps({"ok": True, "started": False, "url": URL}))
        return 0
    if running:
        stop()
    log = pathlib.Path(tempfile.gettempdir()) / f"{APP}.log"
    child = spawn_detached(log, standalone)
    for _ in range(80):
        if health():
            print(json.dumps({"ok": True, "started": True, "url": URL}))
            return 0
        if child.poll() is not None:
            break
        time.sleep(0.1)
    print(json.dumps({"ok": False, "error": f"The server did not start. Is port {PORT} taken? Log: {log}"}))
    return 1


def main(argv: list[str]) -> int:
    if "--ensure" in argv:
        return ensure(standalone="--standalone" in argv)
    if "--stop" in argv:
        was = health() is not None
        ok = stop() if was else True
        print("Stopped." if was and ok else "No server was running." if not was else "Could not stop the server.")
        return 0 if ok else 1
    watch_pid = int(argv[argv.index("--watch-pid") + 1]) if "--watch-pid" in argv else None
    return serve(standalone="--standalone" in argv, watch_pid=watch_pid)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
