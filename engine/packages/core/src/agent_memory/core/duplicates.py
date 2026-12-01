"""Whether a proposed memory only repeats the text of one that already exists."""

from __future__ import annotations

import re

from .store import Store

IMPORTED_AUTHOR = "obsidian-migration"
SHINGLE_WORDS = 5
MIN_SHINGLES = 8
WORD = re.compile(r"\w+")


def shingles(text: str) -> set[tuple[str, ...]]:
    words = WORD.findall(text.lower())
    return {tuple(words[i : i + SHINGLE_WORDS]) for i in range(len(words) - SHINGLE_WORDS + 1)}


def repeated(store: Store, record_spec: dict[str, object], threshold: float) -> str | None:
    proposed = shingles(str(record_spec.get("body") or ""))
    if len(proposed) < MIN_SHINGLES:
        return None
    own = str(record_spec.get("name") or "")
    replacing = str(record_spec.get("supersedes") or "")
    for record in store.records():
        if record.name == own or (record.name == replacing and record.author != IMPORTED_AUTHOR):
            continue
        if len(proposed & shingles(record.body)) / len(proposed) >= threshold:
            return record.name
    return None
