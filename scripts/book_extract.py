#!/usr/bin/env python3
"""Zero-token helpers for the book-to-network skill.

    python scripts/book_extract.py store
    python scripts/book_extract.py find <name words>
    python scripts/book_extract.py extract <book.pdf|.epub|.txt|.md|folder|name words> --out <root>   (writes <root>/<slug>/)
    python scripts/book_extract.py digest <store>/books/<slug>
    python scripts/book_extract.py validate <store>/books/<slug>
    python scripts/book_extract.py reindex <store>/books/<slug>
    python scripts/book_extract.py finalize <store>/books/<slug>
    python scripts/book_extract.py catalog <store>/books [--exclude <slug>]
    python scripts/book_extract.py event <kind> --book <slug> [--target <note>]...

`store` prints the memory store folder the Lens uses.
`find` prints the one .epub/.pdf/.md/.txt file in ~/Downloads, ~/Desktop or ~/Documents whose name
holds every query word (any case); `extract` does the same when its argument is not an existing path.
Exit 1: nothing matches. Exit 2: several match; they are listed and none is picked.
`extract` turns a book into batches/batch_NN.txt (clean text, in reading order, each at most
BATCH_TOKENS estimated tokens), toc.txt and a small manifest.json (book data, chapter titles, batch
list), so one model worker reads one batch and nothing else ever reads the whole book.
`digest` prints one line per note of a book (slug, type, pillar, title, L0), so a worker sees the
network without opening the notes.
`validate` is Pass 3: it links every floating note, joins every island to book-index, reports
broken links and builds the book's SQLite FTS5 index for library_recall.
`register` puts the book in a domain cluster of books/_clusters.json (join, create, recolour),
records its secondary clusters and radar keywords, then regenerates every Cluster Wiki. With `--links` it
keeps only the disciplines and cross-book bridges that have enough atomic notes behind them.
`catalog` prints one line per book, so a new book can be compared with the Library.
`rebuild-wikis` regenerates books/_clusters/<cluster>.md for every cluster (no model call).
`finalize` is the last step of /book: it rebuilds the index, the Cluster Wikis and the Library section of
<store>/MEMORY.md, then checks that the book is listed there and that library_recall finds it. Exit 1: a check failed.
`event` tells Second Brain Lens what happened, so the book orb fills in live.

Standard library only. PDF uses pymupdf or pypdf when installed; EPUB uses ebooklib when
installed and falls back to reading the zip with the standard library.
"""
from __future__ import annotations

import argparse
import collections
import html
import hashlib
import html.parser
import importlib.util
import json
import math
import os
import pathlib
import re
import sqlite3
import sys
import textwrap
import unicodedata
import urllib.request
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
MIN_CHAPTER_WORDS = 400
FALLBACK_CHUNK_WORDS = 6000
# A worker holds its system prompt, one batch and its own notes. 25K per batch keeps every Haiku
# request, cache included, well under the 100K-token price step.
BATCH_TOKENS = 25_000
TOKENS_PER_WORD = 1.35
BATCH_WORDS = int(BATCH_TOKENS / TOKENS_PER_WORD)
LINE_WIDTH = 1000  # long lines are wrapped so a file reader never cuts them
BOOK_TYPES = (".epub", ".pdf", ".md", ".txt")
SEARCH_FOLDERS = ("Downloads", "Desktop", "Documents")
SKIP_FOLDERS = {"node_modules", "__pycache__", "venv", "site-packages"}
LIST_LIMIT = 20
HEADING = re.compile(
    r"^\s*(?:(?:chapter|part|book|section)\s+(?:[0-9]+|[ivxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten"
    r"|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\b.*"
    r"|(?:prologue|epilogue|introduction|conclusion|preface|afterword)\b.{0,60})$",
    re.I,
)
PAGE_NUMBER = re.compile(r"^\s*(?:page\s*)?[0-9ivxlcdm]{1,6}\s*(?:of\s*\d+)?\s*$", re.I)
WIKILINK = re.compile(r"\[\[([^\[\]\n]+?)\]\]")


GERMAN_LETTERS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ẞ": "SS"})


def slugify(text: str) -> str:
    """An ASCII slug: German letters and accents are transliterated; a title with no Latin letters gets book-<hash>."""
    latin = unicodedata.normalize("NFKD", text.translate(GERMAN_LETTERS)).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", latin.lower()).strip("-")[:80].rstrip("-")
    if slug:
        return slug
    if not text.strip():
        return "book"
    return "book-" + hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:8]


# ---------------------------------------------------------------- locating a book file


def name_words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def find_books(query: str) -> list[pathlib.Path]:
    """Book files whose name holds every word of the query; a single exact name wins over longer ones."""
    name = pathlib.Path(query.strip().strip("\"'")).name
    suffix = pathlib.Path(name).suffix.lower()
    if suffix in BOOK_TYPES:
        name, kinds = name[: -len(suffix)], (suffix,)
    else:
        kinds = BOOK_TYPES
    wanted = name_words(name)
    if not wanted:
        return []
    matches = []
    for folder in SEARCH_FOLDERS:
        for root, folders, files in os.walk(pathlib.Path.home() / folder):
            folders[:] = [f for f in folders if not f.startswith(".") and f not in SKIP_FOLDERS]
            for file in files:
                path = pathlib.Path(root, file)
                joined = " ".join(name_words(path.stem))
                if path.suffix.lower() in kinds and all(word in joined for word in wanted):
                    matches.append(path)
    exact = [path for path in matches if name_words(path.stem) == wanted]
    return exact if len(exact) == 1 else sorted(matches)


def locate(query: str) -> pathlib.Path:
    """The one book file the query names; exits 1 when none matches and 2 after listing several."""
    matches = find_books(query)
    if not matches:
        sys.exit(f"No book file matches {query!r} in ~/Downloads, ~/Desktop or ~/Documents.")
    if len(matches) > 1:
        print(f"{len(matches)} files match {query!r}. Pick one and run again with its full path:")
        for n, path in enumerate(matches[:LIST_LIMIT], 1):
            print(f"  {n}. {path}")
        if len(matches) > LIST_LIMIT:
            print(f"  ... and {len(matches) - LIST_LIMIT} more: add more words of the file name")
        sys.exit(2)
    return matches[0]


def find(args) -> int:
    print(locate(args.query))
    return 0


# ---------------------------------------------------------------- extraction


def clean_pages(pages: list[str]) -> list[str]:
    """Drop page numbers and the running headers/footers that repeat across pages."""
    def key(line: str) -> str:
        return re.sub(r"\d+", "#", line.strip().lower())

    edges = collections.Counter()
    for page in pages:
        lines = [l for l in page.splitlines() if l.strip()]
        for line in set(lines[:2] + lines[-2:]):
            edges[key(line)] += 1
    repeated = {k for k, n in edges.items() if n >= max(3, len(pages) * 0.3) and len(k) < 90}
    cleaned = []
    for page in pages:
        keep = [l for l in page.splitlines() if not PAGE_NUMBER.match(l) and key(l) not in repeated]
        cleaned.append("\n".join(keep))
    return cleaned


def join_lines(text: str) -> str:
    """Re-flow hard-wrapped lines into paragraphs and mend words split by a hyphen."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    paragraphs = re.split(r"\n\s*\n", text)
    out = []
    for para in paragraphs:
        lines = [l.strip() for l in para.splitlines() if l.strip()]
        if not lines:
            continue
        if len(lines) > 1 and all(len(l) < 70 for l in lines) and any(HEADING.match(l) for l in lines[:1]):
            out.append(lines[0])
            lines = lines[1:]
        out.append(" ".join(lines))
    return "\n\n".join(out)


def pdf_pages(path: pathlib.Path) -> tuple[list[str], list[tuple[str, int]], dict]:
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz

        doc = fitz.open(str(path))
        pages = [page.get_text("text") for page in doc]
        toc = [(title.strip(), page - 1) for level, title, page in doc.get_toc() if level == 1 and title.strip()]
        meta = {"title": (doc.metadata or {}).get("title") or "", "author": (doc.metadata or {}).get("author") or "",
                "sections": [(level, " ".join(title.split())) for level, title, _ in doc.get_toc() if level <= 2 and title.strip()]}
        return pages, toc, meta
    except ImportError:
        pass
    try:
        import pypdf
    except ImportError:
        sys.exit("Reading a PDF needs pymupdf or pypdf: pip install pymupdf")
    reader = pypdf.PdfReader(str(path))
    pages = [page.extract_text() or "" for page in reader.pages]
    toc = []
    try:
        for item in reader.outline:
            if not isinstance(item, list):
                toc.append((str(item.title).strip(), reader.get_destination_page_number(item)))
    except Exception:
        toc = []
    info = reader.metadata or {}
    return pages, toc, {"title": str(info.get("/Title") or ""), "author": str(info.get("/Author") or "")}


class TextOf(html.parser.HTMLParser):
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "section", "blockquote", "tr"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.heading = ""
        self._in_heading = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag in ("h1", "h2") and not self.heading:
            self._in_heading = True
        if tag in self.BLOCK:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        if tag in ("h1", "h2"):
            self._in_heading = False
        if tag in self.BLOCK:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_heading:
            self.heading += data
        self.parts.append(data)

    def text(self) -> str:
        return re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", "".join(self.parts))).strip()


def epub_sections(path: pathlib.Path) -> tuple[list[tuple[str, str]], dict]:
    """(title, text) per spine document, in reading order."""
    docs: list[bytes] = []
    meta = {"title": "", "author": ""}
    try:
        import ebooklib
        from ebooklib import epub

        book = epub.read_epub(str(path))
        for idref, _ in book.spine:
            item = book.get_item_with_id(idref)
            if item is not None and item.get_type() == ebooklib.ITEM_DOCUMENT:
                docs.append(item.get_content())
        meta["title"] = (book.get_metadata("DC", "title") or [("", {})])[0][0]
        meta["author"] = (book.get_metadata("DC", "creator") or [("", {})])[0][0]
    except ImportError:
        with zipfile.ZipFile(path) as zf:
            container = zf.read("META-INF/container.xml").decode("utf-8", "replace")
            opf_path = re.search(r'full-path="([^"]+)"', container).group(1)
            opf = zf.read(opf_path).decode("utf-8", "replace")
            base = opf_path.rsplit("/", 1)[0] + "/" if "/" in opf_path else ""
            manifest = {m.group(1): m.group(2) for m in re.finditer(r'<item\b[^>]*\bid="([^"]+)"[^>]*\bhref="([^"]+)"', opf)}
            manifest.update({m.group(2): m.group(1) for m in re.finditer(r'<item\b[^>]*\bhref="([^"]+)"[^>]*\bid="([^"]+)"', opf)})
            for idref in re.findall(r'<itemref\b[^>]*\bidref="([^"]+)"', opf):
                href = manifest.get(idref)
                if href:
                    try:
                        docs.append(zf.read(base + html.unescape(href)))
                    except KeyError:
                        pass
            title = re.search(r"<dc:title[^>]*>(.*?)</dc:title>", opf, re.S)
            author = re.search(r"<dc:creator[^>]*>(.*?)</dc:creator>", opf, re.S)
            meta = {"title": html.unescape(title.group(1)).strip() if title else "",
                    "author": html.unescape(author.group(1)).strip() if author else ""}
    sections = []
    for raw in docs:
        parser = TextOf()
        parser.feed(raw.decode("utf-8", "replace"))
        text = parser.text()
        if text:
            sections.append((" ".join(parser.heading.split()) or text.split("\n", 1)[0][:80], text))
    return sections, meta


def split_by_headings(text: str) -> list[tuple[str, str]]:
    chapters, title, buf = [], "Opening", []
    for line in text.splitlines():
        stripped = line.strip()
        md = re.match(r"^#{1,2}\s+(.+)$", stripped)
        if (md or (HEADING.match(stripped) and len(stripped) < 90)) and sum(len(b.split()) for b in buf) > 50:
            chapters.append((title, "\n".join(buf)))
            title, buf = (md.group(1) if md else stripped), []
        elif md or (HEADING.match(stripped) and len(stripped) < 90):
            title = md.group(1) if md else stripped
        else:
            buf.append(line)
    if buf:
        chapters.append((title, "\n".join(buf)))
    return chapters


def split_text(text: str, limit: int) -> list[str]:
    """Pieces of at most `limit` words, cut between paragraphs; inside an oversized paragraph between
    sentences, and inside an oversized sentence between words."""
    units: list[tuple[str, str]] = []  # (what joins it to the text before, text)
    for para in re.split(r"\n\s*\n", text):
        if len(para.split()) <= limit:
            units.append(("\n\n", para))
            continue
        gap = "\n\n"
        for sentence in re.split(r"(?<=[.!?])\s+", para):
            words = sentence.split()
            if len(words) <= limit:
                units.append((gap, sentence))
            else:
                for i in range(0, len(words), limit):
                    units.append((gap if i == 0 else " ", " ".join(words[i:i + limit])))
            gap = " "
    pieces, buf, size = [], "", 0
    for gap, unit in units:
        count = len(unit.split())
        if buf and size + count > limit:
            pieces.append(buf)
            buf, size = "", 0
        buf += (gap if buf else "") + unit
        size += count
    return pieces + [buf] if buf else pieces


def chunk_words(text: str, label: str) -> list[tuple[str, str]]:
    return [(f"{label} {n}", piece) for n, piece in enumerate(split_text(text, FALLBACK_CHUNK_WORDS), 1)]


def merge_small(chapters: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Front matter, copyright pages and one-page interludes join their neighbour."""
    merged: list[list[str]] = []
    for title, text in chapters:
        if merged and len(text.split()) < MIN_CHAPTER_WORDS:
            merged[-1][1] += "\n\n" + text
        elif merged and len(merged[-1][1].split()) < MIN_CHAPTER_WORDS:
            merged[-1] = [title, merged[-1][1] + "\n\n" + text]
        else:
            merged.append([title, text])
    return [(t, x) for t, x in merged]


def read_book(source: pathlib.Path) -> tuple[list[tuple[str, str]], dict]:
    suffix = source.suffix.lower()
    meta = {"title": "", "author": ""}
    if source.is_dir():
        files = sorted(p for p in source.rglob("*") if p.suffix.lower() in (".md", ".txt") and not p.name.startswith("."))
        chapters = [(p.stem.replace("-", " ").replace("_", " "), p.read_text(encoding="utf-8-sig", errors="replace")) for p in files]
        meta["title"] = source.name.replace("-", " ").title()
    elif suffix == ".pdf":
        pages, toc, meta = pdf_pages(source)
        pages = clean_pages(pages)
        if len(toc) >= 3:
            starts = sorted({p for _, p in toc if 0 <= p < len(pages)})
            names = {p: t for t, p in reversed(toc)}
            bounds = starts + [len(pages)]
            chapters = [("Front matter", "\n".join(pages[:starts[0]]))] if starts[0] > 0 else []
            chapters += [(names[a], "\n".join(pages[a:b])) for a, b in zip(bounds, bounds[1:])]
        else:
            chapters = split_by_headings("\n\n".join(pages))
        chapters = [(t, join_lines(x)) for t, x in chapters]
    elif suffix == ".epub":
        chapters, meta = epub_sections(source)
    elif suffix in (".txt", ".md", ".markdown"):
        chapters = split_by_headings(source.read_text(encoding="utf-8-sig", errors="replace"))
    else:
        sys.exit(f"Unsupported input {source.name}: use PDF, EPUB, TXT, Markdown or a folder of them.")
    chapters = merge_small([(t.strip()[:100] or "Untitled", x.strip()) for t, x in chapters if x.strip()])
    if len(chapters) <= 1 and chapters and len(chapters[0][1].split()) > FALLBACK_CHUNK_WORDS * 1.5:
        chapters = chunk_words(chapters[0][1], "Part")
    meta["title"] = meta.get("title") or source.stem.replace("-", " ").replace("_", " ").title()
    return chapters, meta


def estimate_tokens(text: str) -> int:
    return int(len(text.split()) * TOKENS_PER_WORD)


def wrap_lines(text: str) -> str:
    return "\n".join(textwrap.fill(line, LINE_WIDTH, break_long_words=False, break_on_hyphens=False)
                     if len(line) > LINE_WIDTH else line for line in text.split("\n"))


def make_batches(chapters: list[tuple[str, str]]) -> list[dict]:
    """Chapters in order, grouped into batches of at most BATCH_WORDS words, headers counted. A chapter
    too long for one batch is split into consecutive parts."""
    batches: list[dict] = []
    for n, (title, text) in enumerate(chapters, 1):
        head, cont = f"=== Chapter {n}: {title} ===", f"=== Chapter {n}: {title} (continued) ==="
        fits = len(head.split()) + len(text.split()) <= BATCH_WORDS
        for part, piece in enumerate([text] if fits else split_text(text, BATCH_WORDS - len(cont.split()))):
            block = f"{cont if part else head}\n\n{piece}"
            size = len(block.split())
            if not batches or batches[-1]["words"] + size > BATCH_WORDS:
                batches.append({"blocks": [], "chapters": [], "words": 0})
            batches[-1]["blocks"].append(block)
            batches[-1]["words"] += size
            if n not in batches[-1]["chapters"]:
                batches[-1]["chapters"].append(n)
    return batches


def extract(args) -> int:
    given = pathlib.Path(args.source).expanduser()
    source = given.resolve() if given.exists() else locate(args.source)
    chapters, meta = read_book(source)
    # One work folder per book under --out, so a second run never reads the first one's files.
    slug = slugify(args.slug or meta.get("title") or source.stem)
    out = pathlib.Path(args.out).expanduser().resolve() / slug
    (out / "batches").mkdir(parents=True, exist_ok=True)
    for stale in [*(out / "batches").glob("batch_*.txt"), out / "plan.json", out / "manifest.json", out / "toc.txt"]:
        stale.unlink(missing_ok=True)
    batches = []
    for n, batch in enumerate(make_batches(chapters), 1):
        name = f"batches/batch_{n:02d}.txt"
        text = wrap_lines("\n\n".join(batch["blocks"])) + "\n"
        (out / name).write_text(text, encoding="utf-8")
        batches.append({"file": name, "tokens": estimate_tokens(text), "chapters": batch["chapters"]})
    sections = meta.get("sections") or [(1, f"{n} {title}") for n, (title, _) in enumerate(chapters, 1)]
    (out / "toc.txt").write_text("".join(f"{'  ' * (level - 1)}{title}\n" for level, title in sections), encoding="utf-8")
    words = sum(len(text.split()) for _, text in chapters)
    manifest = {"title": meta.get("title") or "", "author": meta.get("author") or "",
                "slug": slug, "source": source.name,
                "words": words, "tokens": int(words * TOKENS_PER_WORD), "max_batch_tokens": BATCH_TOKENS, "toc": "toc.txt",
                "chapters": [f"{n} {title[:60]}" for n, (title, _) in enumerate(chapters, 1)], "batches": batches}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"ok": True, "source": str(source), "work": str(out), "manifest": str(out / "manifest.json"), "slug": manifest["slug"],
                      "title": manifest["title"], "chapters": len(chapters), "words": words, "tokens": manifest["tokens"],
                      "batches": len(batches), "largest_batch_tokens": max((b["tokens"] for b in batches), default=0)}))
    return 0


# ---------------------------------------------------------------- pass 3: connectivity and index


def frontmatter(text: str) -> tuple[dict, str]:
    match = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", text, re.S)
    if not match:
        return {}, text
    fields = {}
    for line in match.group(1).splitlines():
        pair = re.match(r"([A-Za-z0-9_-]+):\s*(.*)$", line)
        if pair:
            fields[pair.group(1)] = pair.group(2).strip().strip("\"'")
    return fields, text[match.end():]


def load_book(folder: pathlib.Path) -> dict[str, dict]:
    notes = {}
    for path in sorted(folder.glob("*.md")):
        text = path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
        fields, body = frontmatter(text)
        heading = re.search(r"^#\s+(.+?)\s*$", body, re.M)
        notes[path.stem] = {"path": path, "text": text, "title": fields.get("title") or (heading.group(1) if heading else path.stem),
                            "chapter": fields.get("chapter", ""), "type": fields.get("type", ""), "pillar": fields.get("pillar", ""),
                            "targets": WIKILINK.findall(body)}
    return notes


def digest(args) -> int:
    """One line per note: slug | type | pillar | title | L0."""
    for slug, note in load_book(pathlib.Path(args.book).expanduser().resolve()).items():
        l0 = re.search(r"^##\s+L0\b[^\n]*\n(.*?)(?=^##\s|\Z)", note["text"], re.M | re.S)
        summary = " ".join(l0.group(1).split())[:120] if l0 else ""
        print(" | ".join([slug, note["type"], note["pillar"], note["title"], summary]))
    return 0


def resolve_links(notes: dict[str, dict]) -> tuple[dict[str, set[str]], list[tuple[str, str]]]:
    keys = {}
    for slug, note in notes.items():
        keys.setdefault(slug.lower(), slug)
        keys.setdefault(slugify(note["title"]), slug)
    adj: dict[str, set[str]] = {slug: set() for slug in notes}
    broken = []
    for slug, note in notes.items():
        for target in note["targets"]:
            name = target.split("|")[0].split("#")[0].strip()
            found = keys.get(name.lower().removesuffix(".md")) or keys.get(slugify(name))
            if not found:
                broken.append((slug, name))
            elif found != slug:
                adj[slug].add(found)
                adj[found].add(slug)
    return adj, broken


def add_link(note: dict, target: str, title: str) -> None:
    """Append [[target]] under the note's Links (or Concept Map) section, creating it if needed."""
    text = note["text"].rstrip("\n")
    line = f"- [[{target}]] — {title}"
    match = re.search(r"^##\s+(Links|Related|Concept Map)\b.*$", text, re.M | re.I)
    if match:
        nxt = re.search(r"^##\s", text[match.end():], re.M)
        at = match.end() + (nxt.start() if nxt else len(text) - match.end())
        text = text[:at].rstrip("\n") + "\n" + line + "\n" + ("\n" + text[at:] if nxt else "")
    else:
        text += "\n\n## Links\n" + line + "\n"
    note["text"] = text.rstrip("\n") + "\n"
    note["targets"].append(target)
    note["path"].write_text(note["text"], encoding="utf-8")


def components(adj: dict[str, set[str]]) -> list[set[str]]:
    seen, found = set(), []
    for start in adj:
        if start in seen:
            continue
        group, stack = set(), [start]
        while stack:
            node = stack.pop()
            if node in group:
                continue
            group.add(node)
            stack.extend(adj[node] - group)
        seen |= group
        found.append(group)
    return found


def connect(folder: pathlib.Path) -> dict:
    notes = load_book(folder)
    if "book-index" not in notes:
        sys.exit(f"{folder.name}: book-index.md is missing; write the hub notes first.")
    adj, broken = resolve_links(notes)
    fixed = []
    for slug in sorted(s for s, n in adj.items() if not n):
        chapter, pillar = notes[slug]["chapter"], notes[slug]["pillar"]
        peers = [s for s in notes if s != slug and chapter and notes[s]["chapter"] == chapter and adj[s]]
        target = pillar if pillar in notes and pillar != slug else max(peers, key=lambda s: len(adj[s])) if peers else "book-index"
        add_link(notes[slug], target, notes[target]["title"])
        adj[slug].add(target)
        adj[target].add(slug)
        fixed.append(f"{slug} -> {target}")
    for group in components(adj):
        if "book-index" in group:
            continue
        anchor = max(group, key=lambda s: len(adj[s]))
        add_link(notes["book-index"], anchor, notes[anchor]["title"])
        adj["book-index"].add(anchor)
        adj[anchor].add("book-index")
        fixed.append(f"book-index -> {anchor} (island of {len(group)})")
    degrees = [len(n) for n in adj.values()]
    return {"notes": len(notes), "edges": sum(degrees) // 2, "floating": sum(1 for d in degrees if d == 0),
            "components": len(components(adj)), "fixed": fixed, "broken": [f"{a} -> [[{b}]]" for a, b in broken][:40]}


HUBS = {"book-index", "action-playbook", "contradictions-and-limits"}
ATOMIC_TYPES = {"mental-model", "framework", "principle", "case-study", "anti-pattern"}


def topology(folder: pathlib.Path) -> dict:
    """The three-tier check: the root links to pillars, every atomic note to one pillar and to other atomic notes."""
    notes = load_book(folder)
    adj, _ = resolve_links(notes)
    pillars = {s for s, n in notes.items() if n["type"] in ("pillar", "theme")}
    atomic = [s for s in notes if s not in HUBS and s not in pillars]
    no_pillar = [s for s in atomic if not adj[s] & pillars]
    no_cross = [s for s in atomic if not adj[s] & set(atomic)]
    star = [s for s in atomic if adj[s] and adj[s] <= HUBS]
    root_to_atomic = sorted(adj.get("book-index", set()) & set(atomic))
    bad_type = [s for s in atomic if notes[s]["type"] not in ATOMIC_TYPES]
    report = {"pillars": len(pillars), "atomic": len(atomic), "no_pillar": no_pillar[:20], "no_cross_link": no_cross[:20],
              "star_links": star[:20], "root_links_atomic": root_to_atomic[:20], "bad_type": bad_type[:20]}
    report["topology_ok"] = 3 <= len(pillars) <= 6 and not (no_pillar or no_cross or star or bad_type)
    return report


def engine_library():
    """The engine's own Library module, so the index and the Cluster Wikis match what library_recall reads."""
    sys.path.insert(0, str(HERE.parent / "engine" / "packages" / "core" / "src"))
    try:
        from agent_memory.core import library
    except ImportError as error:
        print(f"engine not importable ({error})", file=sys.stderr)
        return None
    return library


def build_index(folder: pathlib.Path) -> int:
    """Build the FTS5 index with the engine's own Library module, so library_recall reads it as is."""
    library = engine_library()
    if library is None:
        print("library_recall builds the index on first use", file=sys.stderr)
        return -1
    return library.build_index(folder, force=True)


def validate(args) -> int:
    folder = pathlib.Path(args.book).expanduser().resolve()
    report = connect(folder)
    report.update(topology(folder))
    report["indexed"] = build_index(folder)
    report["ok"] = report["floating"] == 0 and report["components"] == 1
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


def reindex(args) -> int:
    """Re-read only the notes of one book whose file changed since its index was built."""
    folder = pathlib.Path(args.book).expanduser().resolve()
    sys.path.insert(0, str(HERE.parent / "engine" / "packages" / "core" / "src"))
    from agent_memory.core import library

    def stamps(signature: str) -> dict[str, str]:
        return {part.rsplit(":", 2)[0]: part for part in signature.split("|") if part}

    files = {path.relative_to(folder).as_posix(): path for path in library.note_files(folder)}
    signature = library._signature(folder)
    connection = library._connect(folder)
    try:
        with connection:
            row = connection.execute("SELECT value FROM meta WHERE key = 'signature'").fetchone()
            # The index is keyed by file stem, so two files sharing one need the full build.
            partial = row is not None and len({path.stem for path in files.values()}) == len(files)
            if partial:
                old, new = stamps(row["value"]), stamps(signature)
                changed = [rel for rel in old.keys() | new.keys() if old.get(rel) != new.get(rel)]
                for rel in changed:
                    slug = pathlib.PurePosixPath(rel).stem
                    connection.execute("DELETE FROM notes WHERE slug = ?", (slug,))
                    connection.execute("DELETE FROM notes_fts WHERE slug = ?", (slug,))
                for rel in changed:
                    if rel not in files:
                        continue
                    note = library.parse_note(files[rel])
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
    finally:
        connection.close()
    updated = len(changed) if partial else library.build_index(folder, force=True)
    print(json.dumps({"ok": True, "notes": len(files), "updated": updated, "incremental": partial}))
    return 0


# ---------------------------------------------------------------- domain clusters

CLUSTERS_FILE = "_clusters.json"
# A restrained palette: no neon, and each colour stays apart from its neighbours.
PALETTE = [("warm-amber", "#D6AA6E"), ("muted-teal", "#68B2AA"), ("slate-blue", "#8096CC"), ("dusty-rose", "#CC8896"),
           ("sage-green", "#96B684"), ("soft-lavender", "#A99BD3"), ("ochre-gold", "#C9A24A"), ("coral-mist", "#D99482"),
           ("seafoam", "#7CC6B0"), ("steel-indigo", "#6E78B8"), ("copper-clay", "#C0805A"), ("pale-chartreuse", "#B8C77A"),
           ("plum-dusk", "#9A6E9A"), ("glacier-cyan", "#8CC4D8"), ("sand-bronze", "#B89A70"), ("moss-olive", "#8A9A5B")]
INNER_RING = 7


def colour(value: str | None) -> str | None:
    """A hex colour, or the hex of a palette name (amber, teal, slate-blue, ...)."""
    if not value:
        return None
    value = value.strip()
    if re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
        return "#" + value.lstrip("#").upper()
    key = slugify(value)
    for name, hexa in PALETTE:
        if key == name or key in name.split("-"):
            return hexa
    sys.exit(f"Unknown colour {value!r}: use #RRGGBB or one of {', '.join(n for n, _ in PALETTE)}")


def rgb(hexa: str) -> tuple[int, int, int]:
    h = hexa.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def hue(hexa: str) -> float:
    r, g, b = (v / 255 for v in rgb(hexa))
    hi, lo = max(r, g, b), min(r, g, b)
    if hi == lo:
        return 0.0
    d = hi - lo
    h = (g - b) / d % 6 if hi == r else (b - r) / d + 2 if hi == g else (r - g) / d + 4
    return h * 60


def hue_gap(a: str, b: str) -> float:
    d = abs(hue(a) - hue(b)) % 360
    return min(d, 360 - d)


def next_colour(clusters: list[dict], angle: float) -> str:
    """An unused palette colour while any is left, the one whose hue is farthest from the two nearest clusters around Core."""
    taken = {str(r.get("color") or "").upper() for r in clusters}
    free = [h for _, h in PALETTE if h not in taken] or [h for _, h in PALETTE]
    placed = [r for r in clusters if isinstance(r.get("angle"), (int, float)) and r.get("color")]
    near = sorted(placed, key=lambda r: angle_gap(float(r["angle"]), angle))[:2]
    if not near:
        return free[0]
    return max(free, key=lambda h: (min(hue_gap(h, str(r["color"])) for r in near), -free.index(h)))


def angle_gap(a: float, b: float) -> float:
    d = abs(a - b) % (2 * math.pi)
    return min(d, 2 * math.pi - d)


def next_angle(clusters: list[dict], seed: str) -> tuple[float, int]:
    """Where a new cluster goes: the middle of the widest empty arc, inner ring first. Existing angles never move."""
    ring = 0 if sum(1 for r in clusters if r.get("ring", 0) == 0 and isinstance(r.get("angle"), (int, float))) < INNER_RING else 1
    angles = sorted(float(r["angle"]) % (2 * math.pi) for r in clusters if r.get("ring", 0) == ring and isinstance(r.get("angle"), (int, float)))
    jitter = (int(hashlib.sha1(seed.encode("utf-8")).hexdigest()[:6], 16) / 0xFFFFFF - 0.5) * 0.16
    if not angles:
        return round((0.6 + ring * 0.45 + jitter) % (2 * math.pi), 4), ring
    gaps = [((angles[(i + 1) % len(angles)] - a) % (2 * math.pi) or 2 * math.pi, a) for i, a in enumerate(angles)]
    width, start = max(gaps)
    return round((start + width * (0.5 + jitter)) % (2 * math.pi), 4), ring


KEYWORD_STOP = {"a", "an", "and", "the", "of", "to", "in", "on", "for", "with", "from", "by", "or", "at", "as", "is", "it",
                "how", "why", "what", "when", "your", "you", "book", "index", "chapter", "part", "notes", "note", "consult",
                "this", "that", "into", "over", "under", "about", "after", "before", "use", "using", "limits", "playbook",
                "action", "contradictions"}


def derive_keywords(folder: pathlib.Path, meta: dict, limit: int = 10) -> list[str]:
    """Radar keywords with no model call: pillar titles first, then the commonest note tags, then summary words."""
    notes = load_book(folder)
    found: list[str] = []
    for note in notes.values():
        if note["type"] in ("pillar", "theme"):
            phrase = " ".join(w for w in re.findall(r"[a-z0-9][a-z0-9'-]*", note["title"].lower()) if w not in KEYWORD_STOP)
            if phrase and len(phrase) <= 32:
                found.append(phrase)
    tags: collections.Counter = collections.Counter()
    for note in notes.values():
        raw = frontmatter(note["text"])[0].get("tags", "")
        tags.update(t.strip().strip("'\"").lower() for t in raw.strip("[]").split(",") if t.strip())
    found += [tag for tag, _ in tags.most_common(limit)]
    found += [w for w in re.findall(r"[a-z][a-z0-9-]{3,}", str(meta.get("summary") or "").lower()) if w not in KEYWORD_STOP]
    return list(dict.fromkeys(k for k in found if k))[:limit]


def slug_list(value: str | None) -> list[str]:
    return list(dict.fromkeys(slugify(part) for part in (value or "").split(",") if slugify(part)))


def write_hub_fields(folder: pathlib.Path, fields: dict) -> None:
    """Mirror the cluster fields into book-index.md frontmatter, lists written as inline JSON."""
    hub = folder / "book-index.md"
    if not hub.is_file():
        return
    data = hub.read_bytes()
    newline = "\r\n" if b"\r\n" in data else "\n"
    text = data.decode("utf-8-sig", "replace").replace("\r\n", "\n")
    lines = {key: f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items()}
    match = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?=\n|\Z)", text, re.S)
    if not match:
        text = "---\n" + "\n".join(lines.values()) + "\n---\n\n" + text
    else:
        block = match.group(1)
        for key, line in lines.items():
            block, found = re.subn(rf"^{re.escape(key)}:.*$", lambda _, line=line: line, block, count=1, flags=re.M)
            if not found:
                block += "\n" + line
        text = text[: match.start(1)] + block + text[match.end(1):]
    hub.write_bytes(text.replace("\n", newline).encode("utf-8"))


def rebuild_wikis(books: pathlib.Path) -> dict:
    """Regenerate every books/_clusters/<cluster>.md with the engine's generator. books is the Library folder."""
    library = engine_library()
    if library is None:
        return {"ok": False, "reason": "engine not importable"}
    return {"ok": True, **library.rebuild_wikis(pathlib.Path(books).parent)}


def rebuild_wikis_command(args) -> int:
    result = rebuild_wikis(pathlib.Path(args.books).expanduser().resolve())
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


# ---------------------------------------------------------------- cross-book bridges

# The substantive threshold: a shared discipline is recorded only on this much evidence, so a passing mention never links.
MIN_DISCIPLINE_NOTES = 3
MIN_DISCIPLINE_SHARE = 0.10  # of the book's atomic notes
MIN_BRIDGE_NOTES = 2  # on each side of a declared cross-book bridge
MIN_REASON_WORDS = 5
MAX_LINKS = 3  # secondary disciplines per book, and declared bridges per book


def atomic_notes(folder: pathlib.Path) -> set[str]:
    return {slug for slug, note in load_book(folder).items() if slug not in HUBS and note["type"] not in ("pillar", "theme")}


def evidence(value, atomic: set[str]) -> list[str]:
    """The distinct atomic notes a claim names: [[slug]], slug.md or slug. Hubs, pillars and missing notes do not count."""
    names = (str(item).strip().strip("[]").split("|")[0].removesuffix(".md") for item in value if isinstance(item, str)) if isinstance(value, list) else []
    return [name for name in dict.fromkeys(names) if name in atomic]


def weigh_disciplines(folder: pathlib.Path, cluster: str, claimed: dict) -> tuple[dict[str, list[str]], list[dict]]:
    """The disciplines with enough evidence, best first and at most MAX_LINKS, and why each other one was refused."""
    atomic = atomic_notes(folder)
    needed = max(MIN_DISCIPLINE_NOTES, math.ceil(len(atomic) * MIN_DISCIPLINE_SHARE))
    passed, rejected = {}, []
    for name, notes in claimed.items():
        slug, found = slugify(name), evidence(notes, atomic)
        if not slug or slug == cluster:
            rejected.append({"discipline": name, "why": "it is the book's own cluster" if slug else "not a discipline slug"})
        elif len(found) < needed:
            rejected.append({"discipline": slug, "why": f"{len(found)} of {len(atomic)} atomic notes rely on it, {needed} are needed"})
        else:
            passed[slug] = found
    ranked = sorted(passed, key=lambda slug: -len(passed[slug]))
    rejected += [{"discipline": slug, "why": f"over the limit of {MAX_LINKS}"} for slug in ranked[MAX_LINKS:]]
    return {slug: passed[slug] for slug in ranked[:MAX_LINKS]}, rejected


def weigh_bridges(folder: pathlib.Path, cluster: str, claimed: list) -> tuple[list[dict], list[dict]]:
    """The declared cross-book bridges that hold up, and why each other one was refused."""
    atomic, passed, rejected = atomic_notes(folder), {}, []
    for row in claimed:
        row = row if isinstance(row, dict) else {}
        name = str(row.get("book") or "")
        target = folder.parent / name
        known = name and slugify(name) == name and name != folder.name and (target / "book.json").is_file()
        mine, theirs = evidence(row.get("notes"), atomic), evidence(row.get("target_notes"), atomic_notes(target) if known else set())
        reason, via = " ".join(str(row.get("reason") or "").split())[:200], slugify(str(row.get("via") or ""))
        other = lens_server().library_meta(target) if known else {}
        if not known:
            why = "no other book has that slug"
        elif slugify(str(other.get("cluster") or other.get("domain"))) == cluster:
            why = "both books are in the same cluster"
        elif not via or len(reason.split()) < MIN_REASON_WORDS:
            why = f"it needs a `via` discipline and a reason of at least {MIN_REASON_WORDS} words"
        elif min(len(mine), len(theirs)) < MIN_BRIDGE_NOTES:
            why = f"it needs {MIN_BRIDGE_NOTES} atomic notes in each book, got {len(mine)} here and {len(theirs)} there"
        else:
            passed.setdefault(name, {"book": name, "via": via, "reason": reason, "notes": mine, "target_notes": theirs})
            continue
        rejected.append({"bridge": name, "why": why})
    ranked = sorted(passed.values(), key=lambda row: -len(row["notes"]) - len(row["target_notes"]))
    rejected += [{"bridge": row["book"], "why": f"over the limit of {MAX_LINKS}"} for row in ranked[MAX_LINKS:]]
    return ranked[:MAX_LINKS], rejected


def lens_server():
    """The Lens server module: the one place that decides which books bridge, so the script reports what the graph draws."""
    spec = importlib.util.spec_from_file_location("lens_server", HERE.parent / "mod" / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bridges_of(folder: pathlib.Path) -> list[dict]:
    """The colored arcs that touch one book, against every book in the Library."""
    lens = lens_server()
    try:
        rows = json.loads((folder.parent / CLUSTERS_FILE).read_text(encoding="utf-8")).get("clusters", [])
    except (OSError, ValueError):
        rows = []
    shelf = []
    for other in sorted(folder.parent.iterdir()):
        if other.is_dir() and not other.name.startswith((".", "_")) and (other / "book.json").is_file():
            meta = lens.library_meta(other)
            shelf.append({**meta, "cluster": str(lens.cluster_of(meta, rows)["id"]), "nodes": list(other.glob("*.md"))})
    return [row for row in lens.book_bridges(shelf) if folder.name in (row["source"], row["target"])]


def link_warnings(folder: pathlib.Path) -> list[str]:
    """Links recorded on this book that no longer meet the threshold, or never had evidence."""
    try:
        meta = json.loads((folder / "book.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cluster = str(meta.get("cluster") or meta.get("domain") or "")
    recorded = meta.get("discipline_evidence") or {}
    claimed = {name: recorded.get(name, []) for name in meta.get("secondary_clusters") or []}
    refused = weigh_disciplines(folder, cluster, claimed)[1] + weigh_bridges(folder, cluster, meta.get("bridges") or [])[1]
    return [f"{row.get('discipline') or row.get('bridge')}: {row['why']}" for row in refused]


def catalog(args) -> int:
    """One line per book, for comparing a new book with the Library: slug | cluster | secondaries | notes | summary | keywords | pillars."""
    books = pathlib.Path(args.books).expanduser().resolve()
    for folder in sorted(books.iterdir()) if books.is_dir() else []:
        if folder.name == args.exclude or folder.name.startswith((".", "_")) or not (folder / "book.json").is_file():
            continue
        meta = lens_server().library_meta(folder)
        pillars = [note["title"] for note in load_book(folder).values() if note["type"] in ("pillar", "theme")]
        print(" | ".join([folder.name, meta["cluster"] or meta["domain"], ",".join(meta["secondary_clusters"]), str(len(atomic_notes(folder))),
                          meta["summary"], ", ".join(meta["keywords"]), "; ".join(pillars)]))
    return 0


def register(args) -> int:
    folder = pathlib.Path(args.book).expanduser().resolve()
    path, meta_path = folder.parent / CLUSTERS_FILE, folder / "book.json"
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        registry = {"clusters": []}
    clusters = registry.setdefault("clusters", [])
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    name = args.cluster or meta.get("cluster") or meta.get("domain") or "general"
    wanted, chosen = colour(args.color), None
    for row in clusters:
        if slugify(name) in (row.get("id"), slugify(str(row.get("name") or ""))):
            chosen = row
    created = chosen is None
    if created:
        angle, ring = next_angle(clusters, slugify(name))
        chosen = {"id": slugify(name), "name": name.strip().title() if name.islower() else name.strip(),
                  "color": wanted or next_colour(clusters, angle), "description": args.description or "", "books": [],
                  "angle": angle, "ring": ring}
        clusters.append(chosen)
    elif wanted:
        chosen["color"] = wanted
    if args.description and not created:
        chosen["description"] = args.description
    for row in clusters:
        row["books"] = [b for b in row.get("books", []) if b != folder.name]
    chosen["books"].append(folder.name)
    meta["cluster"] = meta["primary_cluster"] = chosen["id"]
    # A secondary cluster that is not a cluster yet stays on the book only: no empty cluster is made for it.
    if args.secondary_clusters is not None:
        meta["secondary_clusters"] = [s for s in slug_list(args.secondary_clusters) if s != chosen["id"]][:3]
    meta["secondary_clusters"] = [s for s in meta.get("secondary_clusters") or [] if s != chosen["id"]]
    rejected: list[dict] = []
    if args.links:
        try:
            links = json.loads(pathlib.Path(args.links).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            sys.exit(f"Cannot read the links file: {error}")
        if isinstance(links.get("disciplines"), dict):
            passed, rejected = weigh_disciplines(folder, chosen["id"], links["disciplines"])
            meta["discipline_evidence"] = passed
            # Secondary clusters the user named on the command line win over the evidence.
            if args.secondary_clusters is None:
                meta["secondary_clusters"] = list(passed)
        if isinstance(links.get("bridges"), list):
            meta["bridges"], refused = weigh_bridges(folder, chosen["id"], links["bridges"])
            rejected += refused
    if args.keywords is not None:
        meta["keywords"] = list(dict.fromkeys(k.strip().lower() for k in args.keywords.split(",") if k.strip()))[:12]
    if not meta.get("keywords"):
        meta["keywords"] = derive_keywords(folder, meta)
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    path.write_text(json.dumps(registry, indent=2, ensure_ascii=False), encoding="utf-8")
    write_hub_fields(folder, {"cluster": chosen["id"], "secondary_clusters": meta["secondary_clusters"], "keywords": meta["keywords"]})
    wikis = rebuild_wikis(folder.parent)
    library = engine_library()
    if library is not None:
        library.refresh_memory_index(folder.parent.parent)
    pending = [s for s in meta["secondary_clusters"] if not any(s == r.get("id") for r in clusters)]
    print(json.dumps({"ok": True, "cluster": chosen["id"], "name": chosen["name"], "color": chosen["color"], "created": created,
                      "angle": chosen.get("angle"), "ring": chosen.get("ring", 0), "secondary_clusters": meta["secondary_clusters"],
                      "secondary_pending": pending, "keywords": meta["keywords"], "wikis": wikis,
                      "bridges": bridges_of(folder), "rejected": rejected}, ensure_ascii=False))
    return 0


def finalize(args) -> int:
    """The last step of /book: index, Cluster Wikis and the MEMORY.md Library section, then checks each one."""
    folder = pathlib.Path(args.book).expanduser().resolve()
    store = folder.parent.parent
    library = engine_library()
    if library is None:
        print(json.dumps({"ok": False, "reason": "engine not importable"}))
        return 1
    checks: dict[str, object] = {"notes": len(library.note_files(folder)), "hub": (folder / "book-index.md").is_file(),
                                 "book_json": (folder / "book.json").is_file()}
    checks["indexed"] = library.build_index(folder, force=True)
    wikis = library.rebuild_wikis(store)
    text = library.refresh_memory_index(store)
    row = next((b for b in library.shelf(store) if b["slug"] == folder.name), None)
    line = next((l for l in text.splitlines() if l.startswith("- ") and f"; {folder.name})" in l), "")
    cluster = str(row["cluster"]) if row else ""
    checks.update(cluster=cluster, cluster_registered=any(folder.name in (r.get("books") or []) for r in library.registry(store)),
                  wiki=cluster in wikis["clusters"], memory_md_line=line or None)
    if len(library.shelf(store)) >= library.RADAR_FROM_BOOKS:
        checks["memory_md_line"] = next((l for l in text.splitlines() if row and f"**{row['cluster_name']}**" in l), None)
    probe = " ".join(library.book_keywords(row)[:3]) if row else ""
    hits = library.recall(store, book=folder.name, query=probe)["hits"] if probe else []
    checks["recall_hits"] = len(hits)
    ok = (checks["notes"] > 0 and checks["hub"] and checks["book_json"] and checks["indexed"] == checks["notes"]
          and checks["cluster_registered"] and checks["wiki"] and bool(checks["memory_md_line"]) and checks["recall_hits"] > 0)
    # Bridges are worked out from every book.json on each read, so they are current; weak links are reported, not fatal.
    checks.update(bridges=bridges_of(folder), link_warnings=link_warnings(folder))
    print(json.dumps({"ok": ok, **checks}, ensure_ascii=False))
    return 0 if ok else 1


def list_clusters(args) -> int:
    path = pathlib.Path(args.books).expanduser().resolve() / CLUSTERS_FILE
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("clusters", [])
    except (OSError, ValueError):
        rows = []
    print(json.dumps([{k: r.get(k) for k in ("id", "name", "color", "description", "books", "angle", "ring")} for r in rows], ensure_ascii=False))
    return 0


def show_store(args) -> int:
    sys.path.insert(0, str(HERE.parent / "mod"))
    import server  # the Lens owns store discovery

    print(server.store_path())
    return 0


# ---------------------------------------------------------------- live events for the Lens


def event(args) -> int:
    port = os.environ.get("LENS_PORT") or "7432"
    body = {"kind": args.kind, "network": args.book, "targets": args.target or [args.book], "source": "book-to-network"}
    if args.kind == "extract_spark":
        body.update(network="personal", book=args.book, note=args.note or "", delivery=args.delivery)
    request = urllib.request.Request(f"http://127.0.0.1:{port}/api/librarian/event", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "X-Lens": "1"})
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=0.5).close()
        print('{"ok": true}')
    except OSError:
        print('{"ok": false, "reason": "Lens is not running"}')
    return 0


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # a Windows pipe defaults to cp1252, which breaks non-Latin file names
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("store", help="print the memory store folder")
    p.set_defaults(run=show_store)
    p = sub.add_parser("find", help="locate a book file by name in Downloads, Desktop and Documents")
    p.add_argument("query")
    p.set_defaults(run=find)
    p = sub.add_parser("extract", help="book file, folder or name -> batches/batch_NN.txt + toc.txt + manifest.json")
    p.add_argument("source")
    p.add_argument("--out", required=True)
    p.add_argument("--slug")
    p.set_defaults(run=extract)
    p = sub.add_parser("digest", help="one line per note of a book: slug, type, pillar, title, L0")
    p.add_argument("book")
    p.set_defaults(run=digest)
    p = sub.add_parser("validate", help="Pass 3: zero floating notes, one component, FTS5 index")
    p.add_argument("book")
    p.set_defaults(run=validate)
    p = sub.add_parser("reindex", help="update the FTS5 index for the notes that changed")
    p.add_argument("book")
    p.set_defaults(run=reindex)
    p = sub.add_parser("register", help="join, create or recolour the book's domain cluster")
    p.add_argument("book")
    p.add_argument("--cluster", help="existing cluster name to join, or a new cluster name")
    p.add_argument("--color", help="#RRGGBB or a palette name; recolours an existing cluster")
    p.add_argument("--description")
    p.add_argument("--secondary-clusters", help="comma-separated cluster slugs the book also serves (up to 3)")
    p.add_argument("--keywords", help="comma-separated radar keywords; derived from pillars, tags and summary when omitted")
    p.add_argument("--links", help="JSON file: disciplines with their evidence notes, and declared bridges to other books")
    p.set_defaults(run=register)
    p = sub.add_parser("catalog", help="one line per book of the Library, to compare a new book with")
    p.add_argument("books")
    p.add_argument("--exclude", help="the new book's slug")
    p.set_defaults(run=catalog)
    p = sub.add_parser("rebuild-wikis", help="regenerate books/_clusters/<cluster>.md for every cluster (no model call)")
    p.add_argument("books")
    p.set_defaults(run=rebuild_wikis_command)
    p = sub.add_parser("finalize", help="index, Cluster Wikis, MEMORY.md Library section, then verify the book is findable")
    p.add_argument("book")
    p.set_defaults(run=finalize)
    p = sub.add_parser("clusters", help="list the clusters of a books folder")
    p.add_argument("books")
    p.set_defaults(run=list_clusters)
    p = sub.add_parser("event", help="post a Librarian event to the running Lens")
    p.add_argument("kind", choices=["book_birth", "book_open", "book_close", "create", "library_read", "library_edit", "extract_spark"])
    p.add_argument("--book", required=True)
    p.add_argument("--target", action="append")
    p.add_argument("--note")
    p.add_argument("--delivery", choices=["inject", "birth_note"], default="birth_note")
    p.set_defaults(run=event)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
