import json
import pathlib

from agent_memory.adapters import transcript


def _write(path: pathlib.Path, entries: list[dict]) -> pathlib.Path:
    path.write_text("\n".join(json.dumps(e) for e in entries), encoding="utf-8")
    return path


def test_claude_code_transcript_keeps_only_what_user_and_assistant_said(tmp_path):
    file_text = "# Lessons\n1. Do the work yourself."
    entries = [
        {"type": "user", "message": {"role": "user", "content": "read my lessons file"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "plan"},
            {"type": "text", "text": "Reading it now."},
            {"type": "tool_use", "name": "Bash", "input": {"command": "cat lessons.md"}},
        ]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": file_text},
        ]}},
        {"type": "api-request-blob", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": file_text},
        ]}},
        {"type": "api-request-blob", "message": {"role": "system", "content": [{"type": "text", "text": "system prompt"}]}},
        {"type": "attachment", "attachment": {"content": "hook output"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Done."}]}},
    ]
    found = transcript.items(_write(tmp_path / "s.jsonl", entries))
    joined = "\n".join(found)
    assert "read my lessons file" in joined and "Reading it now." in joined and "Done." in joined
    assert file_text not in joined
    assert "system prompt" not in joined and "hook output" not in joined
    assert "cat lessons.md" not in joined


def test_plain_role_text_lines_are_unchanged(tmp_path):
    entries = [{"role": "user", "text": "hello"}, {"role": "assistant", "content": "hi"}]
    assert transcript.items(_write(tmp_path / "p.jsonl", entries)) == ["user: hello", "assistant: hi"]
