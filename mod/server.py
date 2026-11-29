"""Second Brain Lens: a local web studio over an agent-memory store and book networks.

    python server.py            serve in the foreground
    python server.py --ensure   start a detached server if none answers, then exit
    python server.py --stop     stop the running server

Standard library only. Listens on the loopback addresses only.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

APP = "second-brain-lens"
VERSION = "1.2.4"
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
STORE_SKIP_DIRS = {"archive", "schemas"}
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


def find_mem() -> pathlib.Path | None:
    """The `mem` executable, preferring the engine/.venv that ships with the repo."""
    exe = "mem.exe" if WINDOWS else "mem"
    bin_dir = "Scripts" if WINDOWS else "bin"
    candidates: list[pathlib.Path] = []
    if os.environ.get("AGENT_MEMORY_MEM"):
        candidates.append(expand(os.environ["AGENT_MEMORY_MEM"]))
    # An installed plugin runs from a cache copy; its marketplace entry names the repo.
    repos = [HERE.parent]
    known = read_json(claude_dir() / "plugins" / "known_marketplaces.json")
    location = ((known or {}).get(APP) or {}).get("installLocation")
    if location:
        repos.append(pathlib.Path(location).parent)
    candidates += [repo / "engine" / ".venv" / bin_dir / exe for repo in repos]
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


def books() -> list[dict]:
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

    found, taken = [], {"personal"}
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
        return str((claude_dir() / "knowledge-networks.json").stat().st_mtime_ns)
    except OSError:
        return "none"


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


def new_memory(slug: str, title: str, content: str) -> str:
    """A new personal note needs the fields agent-memory requires, or `mem` skips it."""
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    abstract = " ".join(title.split())[:240]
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
    return {"ok": True, "id": str(rel).replace("\\", "/"), "graph": graph_response(slug)}


def changed(net: dict) -> None:
    if net["personal"]:
        threading.Thread(target=reindex, daemon=True).start()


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
        token = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}"
        kept = claude_dir() / TRASH_NAME / token
        kept.mkdir(parents=True)
        (kept / "note.md").write_bytes(data)
        meta = {"network": slug, "root": str(root), "id": rel}
        (kept / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        path.unlink()
    changed(net)
    return {"ok": True, "id": rel, "trash": token, "graph": graph_response(slug)}


def restore_note(request: dict) -> dict:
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
    return {"ok": True, "id": rel, "network": net["slug"], "graph": graph_response(net["slug"])}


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
        elif url.path == "/api/state":
            net = network(slug)
            self.json({"signature": signature(net["root"], net["personal"]), "registry": registry_signature()})
        elif url.path == "/favicon.ico":
            self.reply(204, b"", "image/x-icon")
        else:
            raise ApiError(404, "Not found.")

    def post(self) -> None:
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
        path = urlsplit(self.path).path
        if path == "/api/note":
            self.json(save_note(request))
        elif path == "/api/delete":
            self.json(delete_note(request))
        elif path == "/api/restore":
            self.json(restore_note(request))
        elif path == "/api/dream":
            self.json(start_dream(), 202)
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


def serve() -> int:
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
    print(f"Second Brain Lens {VERSION} on {URL} and http://127.0.0.1:{PORT}", flush=True)
    try:
        SERVERS[0].serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for server in SERVERS:
            server.server_close()
    return 0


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


def spawn_detached(log: pathlib.Path) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if k not in SESSION_VARS}
    with open(log, "ab") as out:
        options = dict(
            args=[sys.executable, str(pathlib.Path(__file__).resolve())], env=env, cwd=str(pathlib.Path.home()),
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


def ensure() -> int:
    running = health()
    if running and running.get("version") == VERSION:
        print(json.dumps({"ok": True, "started": False, "url": URL}))
        return 0
    if running:
        stop()
    log = pathlib.Path(tempfile.gettempdir()) / f"{APP}.log"
    child = spawn_detached(log)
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
        return ensure()
    if "--stop" in argv:
        was = health() is not None
        ok = stop() if was else True
        print("Stopped." if was and ok else "No server was running." if not was else "Could not stop the server.")
        return 0 if ok else 1
    return serve()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
