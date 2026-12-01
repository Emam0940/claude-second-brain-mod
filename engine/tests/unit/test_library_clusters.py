import json
import pathlib
import shutil
import time

import pytest
from agent_memory.core import injection, library
from agent_memory.core.errors import ValidationError
from agent_memory.core.store import Store
from agent_memory.mcp import librarian, tools

NOTE = """---
title: "{title}"
type: {kind}
---
# {title}

## L0 Abstract
{l0}

## L1 Actionable Blueprint
- When: {when}

## Links
- [[book-index]]
"""


def write_book(root: pathlib.Path, slug: str, notes: dict[str, tuple[str, str]], **meta) -> pathlib.Path:
    folder = root / "books" / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "book.json").write_text(json.dumps({"title": slug.replace("-", " ").title(), **meta}), encoding="utf-8")
    (folder / "book-index.md").write_text(f"---\ntitle: {slug}\ntype: framework\n---\n# {slug}\n", encoding="utf-8")
    for name, (title, l0) in notes.items():
        (folder / f"{name}.md").write_text(NOTE.format(title=title, kind="principle", l0=l0, when="always"), encoding="utf-8")
    return folder


def write_registry(root: pathlib.Path, *rows: tuple[str, str]) -> None:
    (root / "books").mkdir(parents=True, exist_ok=True)
    data = {"clusters": [{"id": cid, "name": name, "books": []} for cid, name in rows]}
    (root / "books" / "_clusters.json").write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture()
def store(tmp_path: pathlib.Path) -> Store:
    return Store(tmp_path / "store", agent="test")


@pytest.fixture()
def shelf(store: Store) -> Store:
    write_registry(store.root, ("psychology", "Psychology"), ("strategy", "Strategy"))
    write_book(store.root, "two-minds", {"anchoring": ("Anchoring Effect", "First numbers pull later estimates.")},
               domain="psychology", cluster="psychology", summary="Consult for judgement and bias",
               keywords=["bias", "heuristics", "judgement"])
    write_book(store.root, "art-of-war", {
        "deception": ("Deception", "A believable feint earns surprise before the attack."),
        "terrain": ("Reading Terrain", "Match ground and tempo to break defences quickly."),
    }, domain="strategy", cluster="strategy", secondary_clusters=["psychology"],
       summary="Consult for conflict and competition", keywords=["strategy", "deception", "terrain"])
    return store


def test_radar_injects_nothing_without_books(store: Store):
    assert library.catalog(store.root) == ""
    assert injection.payload(store) == injection.payload(store).rstrip("\n") + ("\n" if injection.payload(store) else "")


def test_small_library_lists_one_line_per_book_grouped_by_cluster(shelf: Store):
    for n in range(3):
        write_book(shelf.root, f"extra-{n}", {"x": ("X", "y")}, domain="psychology", cluster="psychology")
    lines = [line for line in library.catalog(shelf.root).splitlines() if line.startswith("- ")]
    assert len(lines) == len(library.books(shelf.root)) == 5
    homes = [line.split("(", 1)[1].split(";")[0] for line in lines]
    assert homes == sorted(homes)
    assert any("strategy+psychology" in line for line in lines)


def test_fifty_books_switch_to_one_line_per_cluster_within_budget(store: Store):
    domains = ["psychology", "strategy", "productivity", "finance", "engineering", "health"]
    write_registry(store.root, *((d, d.title()) for d in domains))
    for n in range(50):
        domain = domains[n % len(domains)]
        write_book(store.root, f"book-{n:02d}-{domain}", {"x": ("X", "y")}, domain=domain, cluster=domain,
                   keywords=[f"{domain}-k{n % 9}", f"{domain}-core", "shared"],
                   secondary_clusters=[domains[(n + 1) % len(domains)]] if n % 7 == 0 else [])
    radar = library.catalog(store.root)
    cluster_lines = [line for line in radar.splitlines() if line.startswith("- **")]
    assert len(cluster_lines) == len(domains)
    assert not any("book-0" in line for line in radar.splitlines())
    assert all(len(line.split(": ", 1)[1].split(", ")) <= library.RADAR_KEYWORDS for line in cluster_lines)
    assert any("related" in line for line in cluster_lines)
    assert "library_recall(query)" in radar
    assert len(radar) < 1600
    for n in range(50, 100):
        domain = domains[n % len(domains)]
        write_book(store.root, f"book-{n:02d}-{domain}", {"x": ("X", "y")}, domain=domain, cluster=domain)
    assert len(library.catalog(store.root)) < len(radar) * 1.3


def test_global_recall_finds_the_note_without_naming_a_book(shelf: Store):
    found = library.recall(shelf.root, query="believable feint surprise")
    assert found["scope"] == "library" and found["searched"] == 2
    top = found["hits"][0]
    assert (top["book_slug"], top["note_slug"]) == ("art-of-war", "deception")
    assert top["cluster_name"] == "Strategy" and top["book_title"] and top["l0"] and top["l1"]
    assert top["source_book_note"] == "art-of-war/deception"


def test_global_recall_ranks_across_books_and_respects_limit(shelf: Store):
    found = library.recall(shelf.root, query="estimates OR surprise OR defences", limit=2)
    assert len(found["hits"]) == 2
    assert set(found["books"]) <= {"two-minds", "art-of-war"}


def test_cluster_recall_includes_books_tagged_with_a_secondary_cluster(shelf: Store):
    found = library.recall(shelf.root, query="match ground terrain", cluster="psychology")
    assert found["scope"] == "cluster" and found["searched"] == 2
    assert [h["book_slug"] for h in found["hits"]] == ["art-of-war"]
    by_name = library.recall(shelf.root, query="match ground", cluster="Psychology")
    assert by_name["hits"]
    only_cyber = library.recall(shelf.root, query="anchoring numbers", cluster="strategy")
    assert only_cyber["hits"] == []


def test_unknown_cluster_is_refused_through_dispatch(shelf: Store):
    with pytest.raises(ValidationError):
        tools.dispatch(shelf, tools.TOOL_LIBRARY_RECALL, {"query": "x", "cluster": "astrology"})
    found = tools.dispatch(shelf, tools.TOOL_LIBRARY_RECALL, {"query": "deception"})
    assert found["hits"][0]["book_slug"] == "art-of-war"


def test_cluster_wiki_lists_primary_and_cross_domain_books(shelf: Store):
    result = library.rebuild_wikis(shelf.root)
    assert set(result["written"]) == {"psychology", "strategy"}
    text = library.wiki_path(shelf.root, "psychology").read_text(encoding="utf-8")
    books_part, related_part = text.split("## Cross-Domain Related Books")
    assert "[[two-minds/book-index|Two Minds]]" in books_part
    assert "↗ Related from **Strategy**: [[art-of-war/book-index|Art Of War]]" in related_part
    assert library.rebuild_wikis(shelf.root)["written"] == []
    wiki = tools.dispatch(shelf, tools.TOOL_LIBRARY_CLUSTER_WIKI, {"cluster": "Psychology"})
    assert [b["slug"] for b in wiki["books"]] == ["two-minds"]
    assert [b["slug"] for b in wiki["related"]] == ["art-of-war"]
    assert wiki["markdown"] == text
    assert all(b["slug"] != "_clusters" for b in library.books(shelf.root))


def test_secondary_cluster_without_a_home_book_spawns_no_cluster(store: Store):
    write_book(store.root, "lone", {"x": ("X", "y")}, domain="finance", cluster="finance", secondary_clusters=["philosophy"])
    library.rebuild_wikis(store.root)
    assert set(library.clusters(store.root)) == {"finance"}
    assert not library.wiki_path(store.root, "philosophy").exists()
    assert library.recall(store.root, query="X", cluster="philosophy")["searched"] == 1
    time.sleep(0.01)
    write_book(store.root, "stoics", {"y": ("Y", "z")}, domain="philosophy", cluster="philosophy")
    library.rebuild_wikis(store.root)
    related = library.cluster_wiki(store.root, "philosophy")["related"]
    assert [b["slug"] for b in related] == ["lone"]


def test_stale_wiki_is_removed_when_its_cluster_empties(shelf: Store):
    library.rebuild_wikis(shelf.root)
    shutil.rmtree(shelf.root / "books" / "two-minds")
    result = library.rebuild_wikis(shelf.root)
    assert result["removed"] == ["psychology"]
    assert not library.wiki_path(shelf.root, "psychology").exists()


def test_library_read_returns_the_book_index(shelf: Store):
    note = tools.dispatch(shelf, tools.TOOL_LIBRARY_READ, {"book": "two-minds"})
    assert note["note"] == "book-index" and "two-minds" in note["text"]
    with pytest.raises(ValidationError):
        tools.dispatch(shelf, tools.TOOL_LIBRARY_READ, {"book": "two-minds", "note": "../../secret"})


def test_global_recall_events_visit_each_book_in_rank_order(tmp_path: pathlib.Path):
    result = {"hits": [{"note": "a", "book_slug": "one"}, {"note": "b", "book_slug": "two"}, {"note": "c", "book_slug": "one"}]}
    events = librarian.events_for(tmp_path, "library_recall", {"query": "q"}, result)
    assert [(e["kind"], e["network"]) for e in events] == [
        ("book_open", "one"), ("library_read", "one"), ("book_open", "two"), ("library_read", "two")]
    assert events[1]["targets"] == ["a", "c"]
    assert librarian.events_for(tmp_path, "library_recall", {"query": "q"}, {"hits": []}) == []
