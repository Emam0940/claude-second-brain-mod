"""`setup.py` registers the agent-memory MCP server with eager loading, on a fake Claude config folder."""
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import setup  # noqa: E402


class EagerMemoryTools(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = pathlib.Path(tmp.name).resolve()
        self.store = home / "store"
        self.state = home / ".claude.json"
        patcher = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.entry = {"type": "stdio", "command": str(setup.executable("mem-mcp")), "args": [],
                      "env": {"AGENT_MEMORY_STORE": str(self.store)}}
        self.commands = []

    def write(self, entry):
        data = {"theme": "keep", "mcpServers": {"agent-memory": entry}} if entry else {"theme": "keep"}
        self.state.write_text(json.dumps(data), encoding="utf-8")

    def saved(self):
        return json.loads(self.state.read_text(encoding="utf-8"))

    def claude_cli(self, command, *args, **options):
        """Stands in for `claude mcp add` and for `mem setup`."""
        self.commands.append([str(part) for part in command])
        if "add" in self.commands[-1]:
            self.write(self.entry)
        return mock.Mock(returncode=0, stdout='{"checks": []}', stderr="")

    def wire(self, hooks_ready):
        with mock.patch.object(setup, "run", self.claude_cli), \
             mock.patch.object(setup, "hooks_wired", lambda store: hooks_ready or bool(self.commands)), \
             mock.patch.object(setup.shutil, "which", lambda name: name):
            setup.wire_memory(self.store, False, setup.Backup())

    def test_a_fresh_install_writes_always_load(self):
        self.write(None)
        self.wire(hooks_ready=False)
        self.assertIs(self.saved()["mcpServers"]["agent-memory"]["alwaysLoad"], True)
        self.assertEqual(self.saved()["theme"], "keep")

    def test_a_rerun_adds_always_load_to_an_older_entry(self):
        self.write(self.entry)
        self.wire(hooks_ready=True)
        self.assertEqual(self.saved()["mcpServers"]["agent-memory"], {**self.entry, "alwaysLoad": True})
        self.assertEqual(self.commands, [])

    def test_a_rerun_accepts_always_load_and_changes_nothing(self):
        self.write({**self.entry, "alwaysLoad": True})
        before = self.state.read_bytes()
        self.wire(hooks_ready=True)
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(self.commands, [])

    def test_a_user_who_turned_it_off_keeps_it_off(self):
        self.write({**self.entry, "alwaysLoad": False})
        before = self.state.read_bytes()
        self.wire(hooks_ready=True)
        self.assertEqual(self.state.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
