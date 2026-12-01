import json
import pathlib
import time

import pytest

from agent_memory.core import injection, library
from agent_memory.core.config import Config
from agent_memory.core.errors import ValidationError
from agent_memory.core.store import Store
from agent_memory.mcp import librarian, tools

NOTE = """---
title: "{title}"
book: {book}
domain: {domain}
type: {kind}
chapter: "Ch 1"
tags: [focus, habits]
---
# {title}

## L0 Abstract
{l0}

## L1 Actionable Blueprint
- When: {when}
- Steps: do it

## L2 Deep Evidence
A story from the book.

## Links
{links}
"""


def write_book(root: pathlib.Path, slug: str, notes: dict[str, tuple[str, str, list[str]]], **meta) -> pathlib.Path:
    folder = root / "books" / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "book.json").write_text(json.dumps({"title": slug.title(), "domain": "craft", **meta}), encoding="utf-8")
    for name, (title, l0, links) in notes.items():
        body = NOTE.format(title=title, book=slug, domain="craft", kind="principle", l0=l0, when="always",
                           links="\n".join(f"- [[{link}]]" for link in links))
        (folder / f"{name}.md").write_text(body, encoding="utf-8")
    return folder


@pytest.fixture()
def store(tmp_path: pathlib.Path) -> Store:
    return Store(tmp_path / "store", agent="test")


def test_core_layout_never_reads_the_library(store: Store):
    write_book(store.root, "deep-work", {"focus": ("Focus Blocks", "Protect long blocks.", [])})
    assert all("books" not in path.parts for path in store.layout.truth_files())
    assert "books" in store.layout.reserved_dirnames


def test_catalog_is_empty_without_books_and_one_line_per_book(store: Store):
    assert library.catalog(store.root) == ""
    before = injection.payload(store)
    write_book(store.root, "deep-work", {"focus": ("Focus Blocks", "Protect long blocks.", [])},
               summary="Consult when planning focused work sessions or fighting distraction at work today")
    write_book(store.root, "atomic", {"cue": ("Habit Cue", "Make it obvious.", [])})
    lines = [line for line in library.catalog(store.root).splitlines() if line.startswith("- ")]
    assert len(lines) == len(library.books(store.root))
    limit = Config.load(store.root).library.summary_max_chars
    assert all(len(line.split("): ", 1)[-1]) <= limit + 1 for line in lines)
    after = injection.payload(store)
    assert after.startswith(before.rstrip("\n")) and lines[0] in after


def test_long_radar_descriptions_clip_on_a_word_boundary(store: Store):
    write_book(store.root, "long-one", {"cue": ("Habit Cue", "Make it obvious.", [])},
               summary="Consult when " + " ".join(["negotiating"] * 40))
    line = next(line for line in library.catalog(store.root).splitlines() if "long-one" in line)
    tail = line.split("): ", 1)[1]
    assert tail.endswith("…") and tail[:-1].split(" ")[-1] == "negotiating"
    assert len(tail) <= Config.load(store.root).library.summary_max_chars + 1


def test_recall_returns_l0_and_l1_of_the_best_note_only(store: Store):
    write_book(store.root, "deep-work", {
        "focus": ("Focus Blocks", "Protect long uninterrupted blocks for hard work.", ["shutdown"]),
        "shutdown": ("Shutdown Ritual", "End the day with a fixed checklist.", ["focus"]),
    })
    found = library.recall(store.root, "deep-work", "uninterrupted blocks", limit=1)
    assert [hit["note"] for hit in found["hits"]] == ["focus"]
    hit = found["hits"][0]
    assert "uninterrupted" in hit["l0"] and "When" in hit["l1"] and "story" not in hit["l1"]
    assert hit["source_book_note"] == "deep-work/focus"


def test_recall_passage_surfaces_a_rule_that_lives_only_in_the_body(store: Store):
    folder = write_book(store.root, "deep-work", {"focus": ("Focus Blocks", "Protect long blocks.", [])})
    (folder / "focus.md").write_text(
        (folder / "focus.md").read_text(encoding="utf-8").replace(
            "A story from the book.", "Test Rule (Two-Beat Pause): wait two beats before replying."),
        encoding="utf-8")
    hit = library.recall(store.root, "deep-work", "two beat pause")["hits"][0]
    assert "Two-Beat Pause" in hit["passage"]
    assert "Two-Beat Pause" not in hit["l0"] + hit["l1"]


def test_index_follows_note_changes(store: Store):
    folder = write_book(store.root, "deep-work", {"focus": ("Focus Blocks", "Protect blocks.", [])})
    assert library.recall(store.root, "deep-work", "pomodoro")["hits"] == []
    time.sleep(0.02)
    write_book(store.root, "deep-work", {"timer": ("Timers", "Use a pomodoro timer.", ["focus"])})
    assert [h["note"] for h in library.recall(store.root, "deep-work", "pomodoro")["hits"]] == ["timer"]
    assert library.index_path(folder).is_file()


def test_graph_resolves_links_by_slug_and_title(store: Store):
    folder = write_book(store.root, "deep-work", {
        "focus": ("Focus Blocks", "a", ["Shutdown Ritual"]), "shutdown": ("Shutdown Ritual", "b", ["focus", "missing"]),
    })
    graph = library.graph(folder)
    assert graph["edges"] == [["focus", "shutdown"]]


def test_unknown_book_and_bad_source_are_refused(store: Store):
    with pytest.raises(ValidationError):
        tools.dispatch(store, tools.TOOL_LIBRARY_RECALL, {"book": "nope", "query": "x"})
    for bad in ("../escape/x", "no-slash", "a/../../b", "A B/c"):
        with pytest.raises(ValidationError):
            tools.dispatch(store, tools.TOOL_RECORD, {"abstract": "x", "type": "fact", "source_book_note": bad})


def test_library_tools_through_dispatch(store: Store):
    write_book(store.root, "deep-work", {"focus": ("Focus Blocks", "Protect long blocks.", [])})
    listed = tools.dispatch(store, tools.TOOL_LIBRARY_LIST, {})
    assert [b["slug"] for b in listed["books"]] == ["deep-work"]
    found = tools.dispatch(store, tools.TOOL_LIBRARY_RECALL, {"book": "Deep Work", "query": "blocks"})
    assert found["hits"] and found["book"] == "deep-work"


def test_recall_events_open_the_book_then_read_its_notes(tmp_path: pathlib.Path):
    result = {"book": "deep-work", "hits": [{"note": "focus"}, {"note": "shutdown"}]}
    events = librarian.events_for(tmp_path, "library_recall", {"book": "deep-work", "query": "q"}, result)
    assert [e["kind"] for e in events] == ["book_open", "library_read"]
    assert all(e["network"] == "deep-work" for e in events)
    assert events[1]["targets"] == ["focus", "shutdown"]


def test_a_source_book_note_turns_the_write_into_a_spark(tmp_path: pathlib.Path):
    arguments = {"abstract": "x", "type": "fact", "source_book_note": "deep-work/focus"}
    events = librarian.events_for(tmp_path, "memory_record", arguments, {"name": "a", "path": "fact/a.md"})
    assert len(events) == 1
    spark = events[0]
    assert spark["kind"] == "extract_spark" and spark["book"] == "deep-work" and spark["note"] == "focus"
    assert spark["network"] == "personal" and spark["targets"] == ["fact/a.md"]
    plain = librarian.events_for(tmp_path, "memory_record", {"abstract": "x", "type": "fact"}, {"name": "a"})
    assert [e["kind"] for e in plain] == ["create"]


def test_a_spark_names_how_it_is_delivered(tmp_path: pathlib.Path):
    source = {"source_book_note": "deep-work/focus"}
    record = librarian.events_for(tmp_path, "memory_record", {"abstract": "x", "type": "fact", **source}, {"name": "a"})
    correct = librarian.events_for(tmp_path, "memory_correct", {"name": "a", **source}, {"name": "a"})
    supersede = librarian.events_for(tmp_path, "memory_supersede", {"old": "a", "new": "b", **source}, {"name": "a"})
    override = librarian.events_for(tmp_path, "memory_record", {"abstract": "x", "type": "fact", "delivery_mode": "inject", **source}, {"name": "a"})
    assert [e[0]["delivery"] for e in (record, correct, supersede, override)] == ["birth_note", "inject", "inject", "inject"]


def test_delivery_mode_is_checked(store: Store):
    with pytest.raises(ValidationError):
        tools.dispatch(store, tools.TOOL_RECORD, {"abstract": "x", "type": "fact", "delivery_mode": "teleport"})
