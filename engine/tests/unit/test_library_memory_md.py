import json
import pathlib

import pytest

from agent_memory.core import injection, library
from agent_memory.core.store import Store


def write_book(root: pathlib.Path, slug: str, notes: dict[str, tuple[str, str, list[str]]], **meta) -> pathlib.Path:
    folder = root / "books" / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "book.json").write_text(json.dumps(meta), encoding="utf-8")
    for name, (title, l0, links) in notes.items():
        links_md = "\n".join(f"- [[{link}]]" for link in links)
        (folder / f"{name}.md").write_text(f"# {title}\n\n## L0 Abstract\n{l0}\n\n## Links\n{links_md}\n", encoding="utf-8")
    return folder


@pytest.fixture()
def store(tmp_path: pathlib.Path) -> Store:
    return Store(tmp_path / "store", agent="test")


def art_of_war(store: Store) -> pathlib.Path:
    return write_book(
        store.root, "the-art-of-war", {"terrain": ("Know the Terrain", "Choose ground before battle.", [])},
        title="The Art of War", domain="strategy", cluster="strategy",
        summary="Consult when planning a competitive campaign", keywords=["terrain", "deception"],
    )


def test_rebuild_writes_a_new_book_into_the_memory_md_library(store: Store):
    store.rebuild_index()
    assert "the-art-of-war" not in store.layout.memory_index.read_text(encoding="utf-8")

    art_of_war(store)
    store.rebuild_index()

    text = store.layout.memory_index.read_text(encoding="utf-8")
    assert text.startswith(store.config.memory_md.header)
    assert library.catalog(store.root) in text
    line = next(line for line in text.splitlines() if "the-art-of-war" in line)
    assert "[The Art of War]" in line and "strategy" in line


def test_refresh_adds_the_book_without_a_store_and_keeps_one_library_section(store: Store):
    store.rebuild_index()
    core = store.layout.memory_index.read_text(encoding="utf-8")
    art_of_war(store)

    library.refresh_memory_index(store.root)
    library.refresh_memory_index(store.root)

    text = store.layout.memory_index.read_text(encoding="utf-8")
    assert text.startswith(core.rstrip("\n"))
    assert text.count("# Library") == 1
    assert "the-art-of-war" in text


def test_injection_carries_one_fresh_library_section(store: Store):
    store.rebuild_index()
    art_of_war(store)
    library.refresh_memory_index(store.root)
    write_book(store.root, "second-book", {"a": ("A", "Alpha.", [])}, title="Second Book", cluster="strategy")

    payload = injection.payload(store)

    assert payload.count("# Library") == 1
    assert "the-art-of-war" in payload and "second-book" in payload


def test_removing_every_book_removes_the_library_section(store: Store):
    folder = art_of_war(store)
    store.rebuild_index()
    for path in folder.iterdir():
        path.unlink()
    folder.rmdir()

    library.refresh_memory_index(store.root)

    assert "# Library" not in store.layout.memory_index.read_text(encoding="utf-8")
