import pathlib

from agent_memory.core import injection
from agent_memory.core.store import Store


def make_store(tmp_path: pathlib.Path, text: str, budget: int) -> Store:
    store = Store(tmp_path / "store", agent="test")
    store.config.recall.injection_budget_bytes = budget
    store.layout.memory_index.parent.mkdir(parents=True, exist_ok=True)
    store.layout.memory_index.write_text(text, encoding="utf-8", newline="")
    return store


def test_index_within_budget_is_injected_byte_for_byte(tmp_path: pathlib.Path):
    text = "# MEMORY.md\n\n- [a](a.md) - first\n- [b](b.md) - second\n"
    store = make_store(tmp_path, text, budget=len(text.encode("utf-8")))
    assert injection.payload(store) == text
    assert injection.TRUNCATED not in injection.payload(store)


def test_truncated_index_ends_with_the_marker_on_a_whole_line(tmp_path: pathlib.Path):
    lines = [f"- [note-{i}](note-{i}.md) - abstract {i}" for i in range(200)]
    text = "# MEMORY.md\n\n" + "\n".join(lines) + "\n"
    budget = len(text.encode("utf-8")) // 3
    store = make_store(tmp_path, text, budget=budget)
    injected = injection.payload(store)
    body, marker = injected.rstrip("\n").rsplit("\n", 1)
    assert marker == injection.TRUNCATED
    assert len(body.encode("utf-8")) <= budget
    assert text.startswith(body)
    assert lines[-1] not in injected
