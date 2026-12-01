"""The injection track: a byte-prefix of MEMORY.md, never a summary of it.

Deterministic floor of the three read tracks — it costs no tool call and cannot miss."""

from __future__ import annotations

from . import library
from .store import Store

NEWLINE = b"\n"
TRUNCATED = "[Core index truncated — use memory_recall to search older notes]"


def payload(store: Store) -> str:
    if not store.config.recall.injection_enabled:
        return ""
    index = _memory_index(store)
    shelf = library.catalog(store.root)
    if index and shelf:
        return index.rstrip("\n") + "\n\n" + shelf
    return index or shelf


def _memory_index(store: Store) -> str:
    if not store.layout.memory_index.exists():
        return ""
    raw = store.layout.memory_index.read_bytes().decode("utf-8", errors="ignore")
    data = library.without_catalog(raw).encode("utf-8")
    budget = store.config.recall.injection_budget_bytes
    if len(data) <= budget:
        return data.decode("utf-8")
    cut = data.rfind(NEWLINE, 0, budget)
    head = data[: cut if cut > 0 else budget].decode("utf-8", errors="ignore")
    return head.rstrip("\n") + "\n" + TRUNCATED + "\n"
