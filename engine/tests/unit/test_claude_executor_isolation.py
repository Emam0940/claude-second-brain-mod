"""The Claude Code executor is a worker, not the user's session: nothing personal loads into it."""

import json
import pathlib

import pytest
from agent_memory.executor import hosts

SERVER = hosts.ToolServer(name="memory", command="python", args=(), tools=("recall",))
PERSONAL = {
    "env": {"ANTHROPIC_BASE_URL": "https://gateway.example"},
    "apiKeyHelper": "print-key",
    "hooks": {"SessionStart": []},
    "enabledPlugins": {"some@plugin": True},
    "outputStyle": "chatty",
}


def _spec():
    return hosts.HostSpec(name=hosts.HOST_CLAUDE_CODE, binary="claude", model="a-model")


def _after(command, flag):
    return command[command.index(flag) + 1]


@pytest.fixture
def config_dir(tmp_path, monkeypatch):
    folder = tmp_path / "claude-config"
    folder.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    return folder


def _spy(monkeypatch, seen, during=None):
    def invoke(self, command, payload, environment, workdir, answer_file, **options):
        seen["command"] = command
        if "--settings" in command:
            path = pathlib.Path(_after(command, "--settings"))
            seen["settings"] = json.loads(path.read_text(encoding="utf-8"))
        if during:
            during(pathlib.Path(answer_file).parent)
        return hosts.HostResult("done", True, 0.0)

    monkeypatch.setattr(hosts.Host, "_invoke", invoke)


def _converse():
    return hosts.Host(_spec()).converse("material", system_prompt="instructions", server=SERVER)


def _run():
    return hosts.Host(_spec()).run("prompt", tools_enabled=False)


def test_tool_and_text_commands_load_no_setting_source(tmp_path):
    dialect = hosts.DIALECTS[hosts.HOST_CLAUDE_CODE]
    tool = dialect.tool_command(
        _spec(),
        system_prompt="s",
        instructions_file=tmp_path / "i.md",
        server=SERVER,
        answer_file=tmp_path / "a.txt",
    )
    text = dialect.command(
        _spec(),
        tools_enabled=False,
        system_prompt="s",
        max_turns=1,
        store_root=None,
        answer_file=tmp_path / "a.txt",
    )
    assert _after(tool, "--setting-sources") == ""
    assert _after(text, "--setting-sources") == ""


@pytest.mark.parametrize("call", [_converse, _run])
def test_only_the_users_login_settings_are_carried_over(config_dir, monkeypatch, call):
    (config_dir / "settings.json").write_text(json.dumps(PERSONAL), encoding="utf-8")
    seen: dict = {}
    _spy(monkeypatch, seen)

    assert call().ok

    assert seen["settings"] == {key: PERSONAL[key] for key in ("env", "apiKeyHelper")}


@pytest.mark.parametrize("content", [None, "not json", json.dumps({"hooks": {}})])
def test_no_settings_file_is_passed_when_there_is_nothing_to_carry(
    config_dir, monkeypatch, content
):
    if content is not None:
        (config_dir / "settings.json").write_text(content, encoding="utf-8")
    seen: dict = {}
    _spy(monkeypatch, seen)

    assert _converse().ok

    assert "--settings" not in seen["command"]


@pytest.mark.parametrize("call", [_converse, _run])
def test_a_scratch_folder_still_in_use_does_not_discard_the_answer(config_dir, monkeypatch, call):
    """Windows refuses to remove a folder while a child process still holds something in it."""
    held = []

    def keep_a_file_open(scratch):
        held.append((scratch / "held.txt").open("w", encoding="utf-8"))

    seen: dict = {}
    _spy(monkeypatch, seen, during=keep_a_file_open)
    try:
        assert call().ok
    finally:
        for handle in held:
            handle.close()
