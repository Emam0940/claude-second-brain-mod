"""The Write executor keeps durable knowledge only; filing nothing is a normal result."""

import pytest
from agent_memory.core import distill, prompts, sessions, toolkit
from agent_memory.core.watermark import Watermark

CATEGORIES = (
    "permanent preferences",
    "architectural decisions",
    "root cause was not obvious",
    "new major project",
)
LEFT_OUT = (
    "phases and checklists",
    "command-line flags",
    "folder or file listings",
    "status of the current session",
    "debugging output",
)


def _flat(text):
    return " ".join(text.split()).lower()


@pytest.mark.parametrize("slot_table", [True, False])
@pytest.mark.parametrize("event_lane", [True, False])
def test_every_write_prompt_carries_the_whole_filter(slot_table, event_lane):
    brief = prompts.distill_brief(
        "slots", "sheet", "conversation", slot_table=slot_table, event_lane=event_lane
    )
    for prompt in (brief.tool_system(), brief.text_protocol()):
        flat = _flat(prompt)
        for phrase in (*CATEGORIES, *LEFT_OUT, "no_durable_memories", "update before you create"):
            assert phrase in flat, phrase


def test_the_filter_comes_before_the_type_table():
    brief = prompts.distill_brief("THE-SLOT-TABLE", "sheet", "conversation")
    assert brief.instructions.index(prompts.HIGH_SIGNAL_FILTER) < brief.instructions.index(
        "THE-SLOT-TABLE"
    )


def test_no_write_text_asks_for_a_memory_from_every_conversation(store):
    brief = prompts.distill_brief(prompts.slot_table(store.schemas.all()), "sheet", "conversation")
    flat = _flat(f"{brief.text_protocol()} {brief.tool_system()} {prompts.SUBMIT_NUDGE}")
    for demand in ("at least one event", "at least one per session", "write every memory"):
        assert demand not in flat, demand


def test_updates_are_asked_for_before_new_memories_and_keep_what_stays_true():
    flat = _flat(prompts.HIGH_SIGNAL_FILTER)
    assert flat.index("recall first") < flat.index("op new")
    for phrase in ("op update", "op supersede", "still true", "[[wikilinks]]"):
        assert phrase in flat, phrase


def test_the_nudge_does_not_press_for_memories():
    flat = _flat(prompts.SUBMIT_NUDGE)
    assert "pass the filter" in flat
    assert "no_durable_memories" in flat


class NothingDurable:
    """The executor that finds only routine work: one skip, no memory."""

    def converse(self, instructions, material, kit):
        reply = kit.call(toolkit.TOOL_SUBMIT, {toolkit.ARG_OPERATIONS: [{"op": "skip"}]})
        assert not reply.is_error, reply.text

    def __call__(self, prompt):
        raise AssertionError("a tool reasoner negotiates through its tools")


def test_a_routine_conversation_writes_nothing_and_is_not_asked_again(store):
    pointer = store.archive.append_session("routine", ["user: Run the tests.", "assistant: Ok."])
    messages = sessions.resolve(store.layout, pointer)
    report = distill.distill(store, "routine", messages, NothingDurable())
    assert report.batches[0].written == ()
    assert store.records() == []
    assert report.batches[0].rounds == 1
    assert Watermark(store.layout, store.clock).read("routine").distilled == len(messages)


def test_the_budget_caps_operations_and_merges_each_topic_into_one_note():
    flat = _flat(prompts.HIGH_SIGNAL_FILTER)
    for phrase in (
        "at most two operations",
        "default to skip",
        "one topic is at most one note",
        "single-file patch quirk",
        "tool output",
        "op update",
    ):
        assert phrase in flat, phrase


def test_the_plain_distill_prompt_carries_the_same_budget():
    flat = _flat(prompts.distill("segment", "hint"))
    assert "at most two operations in a batch" in flat
    assert "everything else gets skip" in flat
    assert "everything from the conversation" not in flat
