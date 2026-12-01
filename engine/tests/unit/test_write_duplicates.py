from agent_memory.core import duplicates
from agent_memory.core.store import Store

LESSONS = (
    "Review the checklist before each release. Keep every rule to one line per mistake. "
    "Name the failing test before changing code and never guess at a cause. Describe one change "
    "at a time in short plain sentences. Confirm the target branch before pushing a commit. "
    "Check scheduled jobs through the scheduler itself because a manual success proves nothing."
)


def _store(tmp_path) -> Store:
    return Store(tmp_path / "store", agent="test")


def test_a_new_memory_that_copies_an_existing_one_is_named(tmp_path):
    store = _store(tmp_path)
    store.record(abstract="Lessons", type="reference", body=LESSONS, name="lessons")
    spec = {"abstract": "Release rules", "type": "reference", "body": "# Lessons\n\n" + LESSONS}
    assert duplicates.repeated(store, spec, 0.6) == "lessons"


def test_new_knowledge_and_short_bodies_pass(tmp_path):
    store = _store(tmp_path)
    store.record(abstract="Lessons", type="reference", body=LESSONS, name="lessons")
    fresh = {"abstract": "Port", "type": "fact", "body": "Lens listens on port 7432 on the loopback addresses only, and the engine posts events there."}
    assert duplicates.repeated(store, fresh, 0.6) is None
    assert duplicates.repeated(store, {"abstract": "x", "type": "fact", "body": "Keep every rule to one line"}, 0.6) is None


def test_superseding_a_memory_may_carry_its_text_unless_it_was_imported(tmp_path):
    store = _store(tmp_path)
    store.record(abstract="Lessons", type="reference", body=LESSONS, name="lessons")
    spec = {"abstract": "Lessons v2", "type": "reference", "body": LESSONS + " One more rule.", "supersedes": "lessons"}
    assert duplicates.repeated(store, spec, 0.6) is None
    record = store.find("lessons")
    text = record.path.read_text(encoding="utf-8").replace("author: test", f"author: {duplicates.IMPORTED_AUTHOR}")
    record.path.write_text(text, encoding="utf-8")
    assert duplicates.repeated(store, spec, 0.6) == "lessons"


def test_an_update_is_never_compared_with_itself(tmp_path):
    store = _store(tmp_path)
    store.record(abstract="Lessons", type="reference", body=LESSONS, name="lessons")
    assert duplicates.repeated(store, {"name": "lessons", "body": LESSONS}, 0.6) is None
