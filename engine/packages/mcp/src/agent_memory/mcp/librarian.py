"""Fire-and-forget notices to Second Brain Lens, so its Librarian can animate memory tool calls.

Local only and best effort: a 50 ms POST to the Lens server on the loopback address, sent from a
daemon thread after the tool has answered. Nothing is retried, nothing is logged, and a server
that is not running costs one refused connection. Set AGENT_MEMORY_LIBRARIAN=0 to turn it off.
"""

from __future__ import annotations

import json
import os
import pathlib
import threading
import urllib.request

ENV_OFF = "AGENT_MEMORY_LIBRARIAN"
TIMEOUT = 0.05
MAX_TARGETS = 4
MAX_BOOKS = 3

_KINDS = {
    "memory_recall": "search",
    "memory_read": "read",
    "memory_record": "create",
    "memory_correct": "edit",
    "memory_supersede": "edit",
    "memory_delete": "delete",
}
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def url() -> str:
    port = os.environ.get("LENS_PORT") or "7432"
    return f"http://127.0.0.1:{port}/api/librarian/event"


def _relative(root: pathlib.Path, value: object) -> str:
    """A note id as Lens names it (its path under the store), or the bare name when not a path."""
    text = str(value or "")
    try:
        path = pathlib.Path(text)
        if path.is_absolute():
            return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        pass
    return text.replace("\\", "/")


def _library_events(root: pathlib.Path, tool: str, arguments: dict, result: dict) -> list[dict]:
    """book_open then library_read for each book the hits came from, in rank order."""
    hits = [h for h in result.get("hits") or [] if isinstance(h, dict) and h.get("note")]
    by_book: dict[str, list[str]] = {}
    for hit in hits:
        by_book.setdefault(str(hit.get("book_slug") or result.get("book") or ""), []).append(str(hit["note"]))
    by_book.pop("", None)
    if not by_book and result.get("book"):
        by_book[str(result["book"])] = []
    events: list[dict] = []
    for book, notes in list(by_book.items())[:MAX_BOOKS]:
        base = {"network": book, "source": "mcp", "tool": tool, "store": str(root), "links": [], "degree": 0}
        events.append({**base, "kind": "book_open", "targets": [book]})
        if notes:
            events.append({**base, "kind": "library_read", "targets": list(dict.fromkeys(notes))[:MAX_TARGETS]})
    return events


def _spark(root: pathlib.Path, tool: str, event: dict, source: object, mode: object) -> dict:
    book, _, note = str(source).partition("/")
    default = "birth_note" if tool == "memory_record" else "inject"
    delivery = mode if mode in ("inject", "birth_note") else default
    return {**event, "kind": "extract_spark", "book": book, "note": note, "delivery": delivery}


def events_for(root: pathlib.Path, tool: str, arguments: dict, result: dict) -> list[dict]:
    if tool in ("library_recall", "library_read"):
        hits = result.get("hits") if tool == "library_recall" else [{"note": result.get("note"), "book_slug": result.get("book")}]
        return _library_events(root, tool, arguments, {**result, "hits": hits})
    event = event_for(root, tool, arguments, result)
    if event is None:
        return []
    source = arguments.get("source_book_note")
    if isinstance(source, str) and "/" in source:
        return [_spark(root, tool, event, source, arguments.get("delivery_mode"))]
    return [event]


def event_for(root: pathlib.Path, tool: str, arguments: dict, result: dict) -> dict | None:
    kind = _KINDS.get(tool)
    if kind is None:
        return None
    targets: list[str] = []
    links: list[str] = []
    if tool == "memory_recall":
        hits = result.get("hits") if isinstance(result.get("hits"), list) else []
        targets = [_relative(root, h.get("path") or h.get("name")) for h in hits if isinstance(h, dict)]
    elif tool == "memory_supersede":
        targets = [str(arguments.get("old") or ""), str(arguments.get("new") or "")]
    else:
        targets = [_relative(root, result.get("path") or result.get("name") or arguments.get("name"))]
        if tool == "memory_record" and isinstance(arguments.get("links"), list):
            links = [str(link) for link in arguments["links"]]
    unique = list(dict.fromkeys(t for t in targets if t))[:MAX_TARGETS]
    if not unique:
        return None
    return {"kind": kind, "network": "personal", "targets": unique, "links": links[:16],
            "degree": len(links), "source": "mcp", "tool": tool, "store": str(root)}


def _post(body: bytes) -> None:
    request = urllib.request.Request(
        url(), data=body, headers={"Content-Type": "application/json", "X-Lens": "1"}
    )
    try:
        _opener.open(request, timeout=TIMEOUT).close()
    except Exception:
        pass


def notify(root: pathlib.Path, tool: str, arguments: dict, result: dict) -> None:
    if os.environ.get(ENV_OFF, "").strip().lower() in {"0", "false", "off", "no"}:
        return
    try:
        events = events_for(root, tool, arguments, result)
    except Exception:
        return
    if events:
        bodies = [json.dumps(event).encode("utf-8") for event in events]
        threading.Thread(target=lambda: [_post(body) for body in bodies], daemon=True).start()
