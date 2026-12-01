"""The Library: book knowledge networks kept beside Core, never inside it.

Each book lives in `<store>/books/<book-slug>/` as plain Markdown concept notes plus an
optional `book.json` (title, domain, summary). Its search index is a private SQLite FTS5
file in `<book>/.index/library.db`, a cache rebuilt whenever a note is newer than it.
Core recall never reads this folder: `books` is a reserved directory of the store layout.

Books sit in domain clusters (`books/_clusters.json`). A book has one primary cluster, its home on
the Lens graph, plus optional `secondary_clusters` and `keywords` in its book.json. Each active
cluster gets a generated Cluster Wiki in `books/_clusters/<cluster>.md`; folders whose name starts
with `.` or `_` are never books.
"""

from __future__ import annotations

import collections
import concurrent.futures
import json
import os
import pathlib
import re
import sqlite3

from . import frontmatter
from .config import Config, LibraryConfig
from .paths import LIBRARY_DIRNAME, MEMORY_INDEX_FILENAME
from .search_index import to_match_query

BOOK_META = "book.json"
INDEX_DIRNAME = ".index"
INDEX_FILENAME = "library.db"
HUB_NOTE = "book-index"
CATALOG_MAX_BOOKS = 60
TEXT_LIMIT = 1600
SLUG_CHARS = 80
RECALL_LIMIT = 3
PASSAGE_WORDS = 24
RECALL_WORKERS = 8
HIT_LINKS = 12
CLUSTERS_FILE = "_clusters.json"
WIKI_DIRNAME = "_clusters"
RADAR_FROM_BOOKS = 10
RADAR_KEYWORDS = 12
RADAR_KEYWORDS_CROWDED = 8
RADAR_CROWDED_CLUSTERS = 8
RADAR_RULES = (
    "MANDATORY, DO NOT ANSWER FROM PRE-TRAINING: a question overlapping a listed book, cluster, or its adjacent "
    "real-world scenario calls library_recall FIRST (not memory_recall), even for famous books (user-edited "
    "personal rules). Use 3 to 5 English keywords (translate if needed). No overlap: ZERO library_* calls."
)
MAX_SECONDARY = 3
BOOK_KEYWORDS = 10
PILLAR_BOOST = 1.15
NOTE_READ_LIMIT = 12000
_STOPWORDS = frozenset(
    "a an and are as at be book books by consult for from how in into is it its of on or the this to "
    "when what why with your you use using about after before over under than then them they their "
    "chapter part notes note index guide playbook primer field volume".split()
)

_WIKILINK = re.compile(r"\[\[([^\[\]\n]+?)\]\]")
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.M)
_SECTION = re.compile(r"^##\s+(L[012])\b[^\n]*$", re.M)
_SLUG = re.compile(r"[^a-z0-9]+")
_CATALOG_START = re.compile(r"^# Library\b", re.M)

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS notes (slug TEXT PRIMARY KEY, title TEXT NOT NULL, type TEXT NOT NULL,"
    " chapter TEXT NOT NULL, l0 TEXT NOT NULL, l1 TEXT NOT NULL, links TEXT NOT NULL)",
    "CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5("
    "slug UNINDEXED, title, l0, l1, body, tags)",
)


def slugify(text: str) -> str:
    return _SLUG.sub("-", text.lower()).strip("-")[:SLUG_CHARS].rstrip("-")


def library_root(store_root: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(store_root) / LIBRARY_DIRNAME


def _scan(book_dir: pathlib.Path) -> list[tuple[str, str, int, int]]:
    """(relative path, path, mtime_ns, size) of every note, from directory listings alone."""
    found: list[tuple[str, str, int, int]] = []
    pending = [(os.fspath(book_dir), "")]
    while pending:
        folder, prefix = pending.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir(follow_symlinks=False):
                pending.append((entry.path, f"{prefix}{entry.name}/"))
            elif entry.name.lower().endswith(".md") and entry.is_file():
                stat = entry.stat()
                found.append((f"{prefix}{entry.name}", entry.path, stat.st_mtime_ns, stat.st_size))
    return sorted(found)


def note_files(book_dir: pathlib.Path) -> list[pathlib.Path]:
    return [pathlib.Path(path) for _, path, _, _ in _scan(book_dir)]


def _read(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")


def parse_note(path: pathlib.Path) -> dict[str, object]:
    """One concept note: its frontmatter, title, L0/L1/L2 sections and wikilink targets."""
    fields, body = frontmatter.parse(_read(path))
    heading = _HEADING.search(body)
    title = str(fields.get("title") or (heading.group(1) if heading else path.stem))
    sections: dict[str, str] = {}
    marks = list(_SECTION.finditer(body))
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(body)
        text = body[mark.end():end]
        text = re.split(r"^##\s+", text, maxsplit=1, flags=re.M)[0] if mark.group(1) == "L2" else text
        sections[mark.group(1)] = text.strip()
    tags = fields.get("tags")
    links = [t.split("|")[0].split("#")[0].strip() for t in _WIKILINK.findall(body)]
    return {
        "slug": path.stem, "title": title, "type": str(fields.get("type") or "concept"),
        "chapter": str(fields.get("chapter") or ""), "domain": str(fields.get("domain") or ""),
        "tags": [str(t) for t in tags] if isinstance(tags, list) else [str(tags)] if tags else [],
        "l0": sections.get("L0", ""), "l1": sections.get("L1", ""), "l2": sections.get("L2", ""),
        "body": body, "links": list(dict.fromkeys(link for link in links if link)),
    }


def _settings(store_root: pathlib.Path) -> LibraryConfig:
    return Config.load(store_root).library


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def book_meta(book_dir: pathlib.Path, keyword_limit: int) -> dict[str, object]:
    """Title, domain and when-to-consult summary from book.json, else from the hub note."""
    meta: dict[str, object] = {}
    try:
        loaded = json.loads((book_dir / BOOK_META).read_text(encoding="utf-8-sig"))
        meta = loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        pass
    hub = book_dir / f"{HUB_NOTE}.md"
    wanted = ("title", "domain", "secondary_clusters", "keywords")
    if hub.is_file() and not all(key in meta for key in wanted):
        try:
            fields, _ = frontmatter.parse(_read(hub))
        except Exception:
            fields = {}
        meta.setdefault("title", fields.get("book_title") or fields.get("title"))
        meta.setdefault("domain", fields.get("domain"))
        meta.setdefault("summary", fields.get("summary"))
        for key in ("cluster", "primary_cluster", "secondary_clusters", "keywords"):
            if fields.get(key):
                meta.setdefault(key, fields[key])
    title = str(meta.get("title") or book_dir.name.replace("-", " ").title())
    summary = " ".join(str(meta.get("summary") or "").split())
    cluster = slugify(str(meta.get("cluster") or meta.get("primary_cluster") or ""))
    secondary = [slugify(item) for item in string_list(meta.get("secondary_clusters"))]
    return {
        "slug": book_dir.name, "title": title, "domain": str(meta.get("domain") or "general").lower(),
        "author": str(meta.get("author") or ""), "summary": summary, "cluster": cluster,
        "secondary_clusters": [s for s in dict.fromkeys(secondary) if s and s != cluster][:MAX_SECONDARY],
        "keywords": [k.lower() for k in string_list(meta.get("keywords"))][:keyword_limit],
    }


def string_list(value: object) -> list[str]:
    """A list of short strings from a JSON list or a comma-separated string, in order, without repeats."""
    if isinstance(value, str):
        value = re.split(r"[,;]", value)
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(text for text in (" ".join(str(item).split()) for item in value) if text))


def _listing(store_root: pathlib.Path) -> list[tuple[dict[str, object], str]]:
    """Every book with the signature of its notes, from one directory scan per book."""
    keyword_limit = _settings(store_root).keyword_store_limit
    root = library_root(store_root)
    if not root.is_dir():
        return []
    found = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith((".", "_")):
            continue
        notes = _scan(entry)
        if not notes and not (entry / BOOK_META).is_file():
            continue
        found.append(({**book_meta(entry, keyword_limit), "notes": len(notes)}, _signature_of(notes)))
    return found


def books(store_root: pathlib.Path) -> list[dict[str, object]]:
    return [book for book, _ in _listing(store_root)]


def registry(store_root: pathlib.Path) -> list[dict[str, object]]:
    """The cluster rows of books/_clusters.json, or none when it is missing or unreadable."""
    try:
        data = json.loads((library_root(store_root) / CLUSTERS_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    rows = data.get("clusters") if isinstance(data, dict) else data
    return [row for row in rows if isinstance(row, dict) and row.get("id")] if isinstance(rows, list) else []


def _home(book: dict[str, object], rows: list[dict[str, object]]) -> dict[str, object]:
    """A book's primary cluster: named in its metadata, or listing the book, or else its domain."""
    wanted = str(book.get("cluster") or "").lower()
    for row in rows:
        if wanted and wanted in (str(row["id"]).lower(), slugify(str(row.get("name") or ""))):
            return row
    for row in rows:
        if book["slug"] in (row.get("books") or []):
            return row
    for row in rows:
        if book["domain"] in (str(row["id"]).lower(), str(row.get("name") or "").lower()):
            return row
    own = str(book.get("cluster") or book["domain"])
    return {"id": own, "name": own.replace("-", " ").title()}


def shelf(store_root: pathlib.Path) -> list[dict[str, object]]:
    """Every book with its primary cluster id and name resolved against the registry."""
    rows, found = registry(store_root), []
    for book, signature in _listing(store_root):
        home = _home(book, rows)
        cid = str(home["id"])
        found.append({**book, "cluster": cid, "cluster_name": str(home.get("name") or cid), "_signature": signature,
                      "secondary_clusters": [s for s in book["secondary_clusters"] if s != cid]})
    return found


def _fallback_keywords(book: dict[str, object]) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9-]{3,}", f"{book['title']} {book['summary']}".lower())
    return [w for w in dict.fromkeys(words) if w not in _STOPWORDS][:BOOK_KEYWORDS]


def book_keywords(book: dict[str, object]) -> list[str]:
    return list(book.get("keywords") or []) or _fallback_keywords(book)


def clusters(store_root: pathlib.Path, listed: list[dict[str, object]] | None = None) -> dict[str, dict[str, object]]:
    """Active clusters (at least one primary book) with their books, related books and keywords.

    A secondary cluster that no book calls home stays on the book only: it is never listed here,
    and its related books appear the moment a primary book creates it.
    """
    listed = shelf(store_root) if listed is None else listed
    settings = _settings(store_root)
    found: dict[str, dict[str, object]] = {}
    for book in sorted(listed, key=lambda b: (str(b["cluster_name"]).lower(), str(b["title"]).lower())):
        row = found.setdefault(str(book["cluster"]), {"id": book["cluster"], "name": book["cluster_name"],
                                                       "books": [], "related": []})
        row["books"].append(book)  # type: ignore[union-attr]
    for book in listed:
        for cid in book["secondary_clusters"]:  # type: ignore[union-attr]
            if cid in found:
                found[cid]["related"].append(book)  # type: ignore[union-attr]
    for row in found.values():
        weights: collections.Counter[str] = collections.Counter()
        for weight, group in ((settings.primary_keyword_weight, row["books"]), (1, row["related"])):
            for book in group:  # type: ignore[union-attr]
                weights.update({word: weight for word in book_keywords(book)})
        row["keywords"] = [word for word, _ in weights.most_common(RADAR_KEYWORDS)]
    return found


def resolve_cluster(store_root: pathlib.Path, name: str, listed: list[dict[str, object]] | None = None) -> str:
    """A cluster id from its id or name: an active cluster, a registry row, or a secondary-only slug."""
    listed = shelf(store_root) if listed is None else listed
    known: dict[str, str] = {}
    for row in registry(store_root):
        known.setdefault(str(row["id"]), str(row.get("name") or row["id"]))
    for book in listed:
        known.setdefault(str(book["cluster"]), str(book["cluster_name"]))
        for cid in book["secondary_clusters"]:  # type: ignore[union-attr]
            known.setdefault(str(cid), str(cid))
    wanted = slugify(name)
    for cid, title in known.items():
        if name == cid or wanted in (cid, slugify(title)):
            return cid
    raise LookupError(f"no cluster named {name!r}; clusters: {', '.join(sorted(known)) or 'none'}")


def catalog(store_root: pathlib.Path) -> str:
    """The SessionStart Library radar: nothing with no books, one line per book under
    RADAR_FROM_BOOKS books, one line per cluster from then on, so its size follows clusters, not books."""
    listed = shelf(store_root)
    if not listed:
        return ""
    settings = _settings(store_root)
    if len(listed) >= RADAR_FROM_BOOKS:
        return _cluster_radar(store_root, listed)
    lines = [f"# Library (books). {RADAR_RULES}"]
    for book in sorted(listed, key=lambda b: (str(b["cluster"]), str(b["title"]).lower()))[:CATALOG_MAX_BOOKS]:
        home = "+".join([str(book["cluster"]), *book["secondary_clusters"]])  # type: ignore[misc]
        tail = f": {_clip(str(book['summary']), settings.summary_max_chars)}" if book["summary"] else ""
        lines.append(f"- [{book['title']}] ({home}; {book['slug']}){tail}")
    return "\n".join(lines) + "\n"


def without_catalog(index_text: str) -> str:
    """MEMORY.md text up to its Library section, which is always last."""
    found = _CATALOG_START.search(index_text)
    return index_text[: found.start()] if found else index_text


def with_catalog(index_text: str, store_root: pathlib.Path) -> str:
    """MEMORY.md text with its Library section replaced by the current catalog of books/."""
    core, shelf = without_catalog(index_text), catalog(store_root)
    if not shelf:
        return core
    return core.rstrip("\n") + "\n\n" + shelf if core.strip() else shelf


def refresh_memory_index(store_root: pathlib.Path) -> str:
    """Rewrite only the Library section of <store>/MEMORY.md, so a new book is listed without a full rebuild."""
    path = pathlib.Path(store_root) / MEMORY_INDEX_FILENAME
    try:
        old = path.read_text(encoding="utf-8")
    except OSError:
        old = ""
    text = with_catalog(old, store_root)
    if text != old:
        temp = path.with_name(f".{path.name}.tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(path)
    return text


def _cluster_radar(store_root: pathlib.Path, listed: list[dict[str, object]]) -> str:
    found = clusters(store_root, listed)
    per_line = RADAR_KEYWORDS if len(found) <= RADAR_CROWDED_CLUSTERS else RADAR_KEYWORDS_CROWDED
    lines = [f"# Library radar ({len(listed)} books in {len(found)} clusters). {RADAR_RULES}"]
    for row in sorted(found.values(), key=lambda r: (-len(r["books"]), str(r["name"]).lower())):  # type: ignore[arg-type]
        related = f", +{len(row['related'])} related" if row["related"] else ""  # type: ignore[arg-type]
        count = len(row["books"])  # type: ignore[arg-type]
        words = ", ".join(row["keywords"][:per_line])  # type: ignore[index]
        lines.append(f"- **{row['name']}** ({count} book{'s' if count != 1 else ''}{related}): {words}")
    lines.append("Search every book with `library_recall(query)` (add `cluster=` to narrow); "
                 "`library_cluster_wiki(cluster)` gives a domain overview.")
    return "\n".join(lines) + "\n"


def resolve(store_root: pathlib.Path, name: str, listed: list[dict[str, object]] | None = None) -> pathlib.Path:
    """A book folder by slug, title or unique slug prefix."""
    listed = books(store_root) if listed is None else listed
    wanted = slugify(name)
    for book in listed:
        if book["slug"] == name or book["slug"] == wanted or slugify(str(book["title"])) == wanted:
            return library_root(store_root) / str(book["slug"])
    prefixed = [b for b in listed if wanted and str(b["slug"]).startswith(wanted)]
    if len(prefixed) == 1:
        return library_root(store_root) / str(prefixed[0]["slug"])
    known = ", ".join(str(b["slug"]) for b in listed) or "none"
    raise LookupError(f"no book named {name!r}; books: {known}")


def _signature_of(scan: list[tuple[str, str, int, int]]) -> str:
    return "|".join(f"{rel}:{mtime}:{size}" for rel, _, mtime, size in scan)


def _signature(book_dir: pathlib.Path) -> str:
    return _signature_of(_scan(book_dir))


def index_path(book_dir: pathlib.Path) -> pathlib.Path:
    return book_dir / INDEX_DIRNAME / INDEX_FILENAME


def _connect(book_dir: pathlib.Path) -> sqlite3.Connection:
    path = index_path(book_dir)
    exists = path.is_file()
    if not exists:
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    if not exists:
        _create_schema(connection)
    return connection


def _create_schema(connection: sqlite3.Connection) -> None:
    for statement in SCHEMA:
        connection.execute(statement)


def _refresh(connection: sqlite3.Connection, book_dir: pathlib.Path, force: bool, signature: str | None = None) -> None:
    """Rebuild the index on this connection when a note changed since the last build."""
    signature = _signature(book_dir) if signature is None else signature
    try:
        row = connection.execute("SELECT value FROM meta WHERE key = 'signature'").fetchone()
    except sqlite3.OperationalError:
        _create_schema(connection)
        row = None
    if row and row["value"] == signature and not force:
        return
    with connection:
        connection.execute("DELETE FROM notes")
        connection.execute("DELETE FROM notes_fts")
        for path in note_files(book_dir):
            note = parse_note(path)
            connection.execute(
                "INSERT OR REPLACE INTO notes VALUES (?, ?, ?, ?, ?, ?, ?)",
                (note["slug"], note["title"], note["type"], note["chapter"], note["l0"], note["l1"],
                 json.dumps(note["links"])),
            )
            connection.execute(
                "INSERT INTO notes_fts VALUES (?, ?, ?, ?, ?, ?)",
                (note["slug"], note["title"], note["l0"], note["l1"], note["body"], " ".join(note["tags"])),
            )
        connection.execute("INSERT OR REPLACE INTO meta VALUES ('signature', ?)", (signature,))


def build_index(book_dir: pathlib.Path, force: bool = False) -> int:
    """Rebuild the book's FTS5 index when a note changed since the last build. Returns notes indexed."""
    connection = _connect(book_dir)
    try:
        _refresh(connection, book_dir, force)
        return int(connection.execute("SELECT count(*) FROM notes").fetchone()[0])
    finally:
        connection.close()


def _passage(connection: sqlite3.Connection, slug: str, expression: str) -> str:
    found = connection.execute(
        "SELECT snippet(notes_fts, 4, '', '', ' ... ', ?) FROM notes_fts WHERE notes_fts MATCH ? AND slug = ?",
        (PASSAGE_WORDS, f"body : ({expression})", slug),
    ).fetchone()
    return found[0] if found and found[0] else ""


def _book_hits(book_dir: pathlib.Path, book: dict[str, object], expression: str, limit: int) -> list[dict[str, object]]:
    connection = _connect(book_dir)
    try:
        _refresh(connection, book_dir, False, book.get("_signature"))  # type: ignore[arg-type]
        rows = connection.execute(
            "SELECT n.slug, n.title, n.type, n.chapter, n.l0, n.l1, n.links, "
            "bm25(notes_fts, 0.0, 6.0, 4.0, 2.0, 1.0, 3.0) AS rank "
            "FROM notes_fts JOIN notes n ON n.slug = notes_fts.slug "
            "WHERE notes_fts MATCH ? ORDER BY rank LIMIT ?",
            (expression, limit),
        ).fetchall()
        passages = {row["slug"]: _passage(connection, row["slug"], expression) for row in rows}
    finally:
        connection.close()
    return [
        {"note": row["slug"], "note_slug": row["slug"], "title": row["title"], "type": row["type"],
         "chapter": row["chapter"], "l0": row["l0"][:TEXT_LIMIT], "l1": row["l1"][:TEXT_LIMIT],
         "passage": passages[row["slug"]],
         "links": json.loads(row["links"])[:HIT_LINKS], "source_book_note": f"{book_dir.name}/{row['slug']}",
         "book_slug": book_dir.name, "book_title": book["title"], "cluster": book["cluster"],
         "cluster_name": book["cluster_name"],
         "_rank": float(row["rank"]) * (PILLAR_BOOST if row["type"] in ("pillar", "theme") or row["slug"] == HUB_NOTE else 1.0)}
        for row in rows
    ]


def recall(store_root: pathlib.Path, book: str | None = None, query: str = "", limit: int = RECALL_LIMIT,
           cluster: str | None = None) -> dict[str, object]:
    """The best concept notes for a query (L0 abstract and L1 blueprint only), ranked by BM25 across
    one book, the books of a cluster (primary or secondary), or the whole Library."""
    listed = shelf(store_root)
    limit = max(1, int(limit))
    scope: dict[str, object] = {"query": query}
    if book:
        book_dir = resolve(store_root, book, listed)
        chosen = [b for b in listed if b["slug"] == book_dir.name]
        scope.update(scope="book", book=book_dir.name, title=chosen[0]["title"] if chosen else book_meta(book_dir, _settings(store_root).keyword_store_limit)["title"])
    elif cluster:
        cid = resolve_cluster(store_root, cluster, listed)
        chosen = [b for b in listed if b["cluster"] == cid or cid in b["secondary_clusters"]]  # type: ignore[operator]
        scope.update(scope="cluster", cluster=cid)
    else:
        chosen = listed
        scope.update(scope="library")
    expression = to_match_query(query)
    hits: list[dict[str, object]] = []
    if expression:
        def search(entry: dict[str, object]) -> list[dict[str, object]]:
            return _book_hits(library_root(store_root) / str(entry["slug"]), entry, expression, limit)

        if len(chosen) > 1:
            with concurrent.futures.ThreadPoolExecutor(min(RECALL_WORKERS, len(chosen))) as pool:
                for found in pool.map(search, chosen):
                    hits.extend(found)
        else:
            for entry in chosen:
                hits.extend(search(entry))
    hits.sort(key=lambda hit: float(hit["_rank"]))  # type: ignore[arg-type]
    hits = [{k: v for k, v in hit.items() if k != "_rank"} for hit in hits[:limit]]
    return {**scope, "searched": len(chosen), "books": list(dict.fromkeys(str(h["book_slug"]) for h in hits)), "hits": hits}


def read_note(store_root: pathlib.Path, book: str, note: str = HUB_NOTE) -> dict[str, object]:
    """One note of a book as text, found by slug or title among the book's own files."""
    book_dir = resolve(store_root, book)
    wanted = slugify(note.removesuffix(".md"))
    for path in note_files(book_dir):
        if path.stem.lower() == note.lower().removesuffix(".md") or slugify(path.stem) == wanted:
            text = _read(path)
            return {"book": book_dir.name, "note": path.stem, "text": text[:NOTE_READ_LIMIT],
                    "truncated": len(text) > NOTE_READ_LIMIT}
    raise LookupError(f"book {book_dir.name!r} has no note named {note!r}")


def wiki_path(store_root: pathlib.Path, cluster_id: str) -> pathlib.Path:
    return library_root(store_root) / WIKI_DIRNAME / f"{slugify(cluster_id)}.md"


def wiki_markdown(row: dict[str, object], names: dict[str, str], settings: LibraryConfig) -> str:
    """The Cluster Wiki of one active cluster, from metadata alone (no model call)."""
    primary, related = row["books"], row["related"]
    lines = ["---", f"title: {json.dumps('Cluster Wiki: ' + str(row['name']), ensure_ascii=False)}", "type: cluster-wiki",
             f"cluster: {row['id']}", f"books: {len(primary)}", f"related: {len(related)}", "generated: true", "---", "",  # type: ignore[arg-type]
             f"# {row['name']}", "",
             f"{len(primary)} book{'s' if len(primary) != 1 else ''} in this cluster"  # type: ignore[arg-type]
             + (f", {len(related)} related from other clusters." if related else "."),  # type: ignore[arg-type]
             "", f"Keywords: {', '.join(row['keywords']) or 'none yet'}", "", "## Books in this Cluster", ""]  # type: ignore[arg-type]
    for book in primary:  # type: ignore[union-attr]
        summary = f" — {book['summary']}" if book["summary"] else ""
        lines.append(f"- [[{book['slug']}/{HUB_NOTE}|{book['title']}]]{summary} ({book['notes']} notes)")
    lines += ["", "## Cross-Domain Related Books", ""]
    if not related:
        lines.append("None yet.")
    own = set(row["keywords"])  # type: ignore[arg-type]
    for book in related:  # type: ignore[union-attr]
        shared = [word for word in book_keywords(book) if word in own][:settings.shared_focus_keywords]
        focus = book["summary"] or (f"overlaps on {', '.join(shared)}" if shared else "")
        tail = f" — {focus}" if focus else ""
        home = names.get(str(book["cluster"]), str(book["cluster_name"]))
        lines.append(f"- ↗ Related from **{home}**: [[{book['slug']}/{HUB_NOTE}|{book['title']}]]{tail}")
    return "\n".join(lines) + "\n"


def rebuild_wikis(store_root: pathlib.Path) -> dict[str, list[str]]:
    """Write books/_clusters/<cluster>.md for every active cluster and remove the files of clusters
    that have none left. A file whose text is unchanged is not rewritten."""
    found = clusters(store_root)
    folder = library_root(store_root) / WIKI_DIRNAME
    written: list[str] = []
    if found:
        folder.mkdir(parents=True, exist_ok=True)
    names = {cid: str(row["name"]) for cid, row in found.items()}
    settings = _settings(store_root)
    for cid, row in found.items():
        path, text = wiki_path(store_root, cid), wiki_markdown(row, names, settings)
        try:
            same = path.read_text(encoding="utf-8") == text
        except OSError:
            same = False
        if not same:
            temp = path.with_name(f".{path.name}.tmp")
            temp.write_text(text, encoding="utf-8", newline="\n")
            temp.replace(path)
            written.append(cid)
    removed = []
    if folder.is_dir():
        keep = {wiki_path(store_root, cid).name for cid in found}
        for stale in folder.glob("*.md"):
            if stale.name not in keep:
                stale.unlink(missing_ok=True)
                removed.append(stale.stem)
    return {"written": written, "removed": removed, "clusters": sorted(found)}


def _brief(book: dict[str, object]) -> dict[str, object]:
    return {key: book[key] for key in ("slug", "title", "summary", "notes", "cluster", "cluster_name")}


def cluster_wiki(store_root: pathlib.Path, cluster: str) -> dict[str, object]:
    """A cluster's books, cross-domain related books and its Cluster Wiki text, built on the fly
    when the file is missing, so a read never writes."""
    listed = shelf(store_root)
    cid = resolve_cluster(store_root, cluster, listed)
    found = clusters(store_root, listed)
    row = found.get(cid)
    if row is None:
        tagged = [_brief(b) for b in listed if cid in b["secondary_clusters"]]  # type: ignore[operator]
        return {"cluster": cid, "active": False, "books": [], "related": tagged, "keywords": [], "markdown": ""}
    path = wiki_path(store_root, cid)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        text = wiki_markdown(row, {k: str(v["name"]) for k, v in found.items()}, _settings(store_root))
    return {"cluster": cid, "name": row["name"], "active": True, "books": [_brief(b) for b in row["books"]],  # type: ignore[union-attr]
            "related": [_brief(b) for b in row["related"]], "keywords": row["keywords"], "markdown": text}  # type: ignore[union-attr]


def graph(book_dir: pathlib.Path) -> dict[str, object]:
    """Nodes and resolved internal links of one book, for drawing and for the orphan check."""
    notes = [parse_note(path) for path in note_files(book_dir)]
    keys: dict[str, str] = {}
    for note in notes:
        keys.setdefault(str(note["slug"]).lower(), str(note["slug"]))
        keys.setdefault(slugify(str(note["title"])), str(note["slug"]))
    edges, seen = [], set()
    for note in notes:
        for target in note["links"]:  # type: ignore[union-attr]
            found = keys.get(str(target).lower().removesuffix(".md")) or keys.get(slugify(str(target)))
            if not found or found == note["slug"]:
                continue
            pair = tuple(sorted((str(note["slug"]), found)))
            if pair not in seen:
                seen.add(pair)
                edges.append(list(pair))
    nodes = [{"id": n["slug"], "title": n["title"], "type": n["type"], "chapter": n["chapter"]} for n in notes]
    return {"nodes": nodes, "edges": edges}
