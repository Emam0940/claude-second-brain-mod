"""Lifecycle of the Lens server: it stops once Claude is gone, and runs on with --standalone.

Run from the repository root:
    python -m unittest discover -s mod/tests -p "test_*.py" -v
"""
from __future__ import annotations

import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "server.py"
_spec = importlib.util.spec_from_file_location("lens_server", SERVER)
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def healthy(port: int) -> bool:
    try:
        with OPENER.open(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as response:
            return json.load(response).get("app") == "second-brain-lens"
    except (OSError, ValueError):
        return False


def wait_healthy(port: int, seconds: float = 20) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if healthy(port):
            return
        time.sleep(0.2)
    raise AssertionError(f"The server did not answer on port {port}.")


class ClaudeMatchTest(unittest.TestCase):
    def test_claude_names_match_case_insensitively(self):
        self.assertTrue(server.claude_running([(1, "claude.exe")]))
        self.assertTrue(server.claude_running([(1, "Claude.exe")]))
        self.assertTrue(server.claude_running([(1, "Claude")]))  # macOS app binary
        self.assertTrue(server.claude_running([(1, "claude")]))  # Linux comm name

    def test_other_processes_do_not_match(self):
        self.assertFalse(server.claude_running([(1, "node.exe"), (2, "explorer.exe")]))

    def test_process_list_contains_this_process(self):
        self.assertIn(os.getpid(), [pid for pid, _ in server.list_processes()])


class ServerLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.store = tempfile.TemporaryDirectory()
        self.addCleanup(self.store.cleanup)
        self.log = tempfile.NamedTemporaryFile(suffix=".log", delete=False)
        self.log.close()
        self.addCleanup(os.remove, self.log.name)
        self.processes: list[subprocess.Popen] = []
        self.addCleanup(self.kill_all)

    def kill_all(self):
        for process in self.processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)

    def start_server(self, *args: str) -> tuple[subprocess.Popen, int]:
        port = free_port()
        env = dict(os.environ, LENS_PORT=str(port), AGENT_MEMORY_STORE=self.store.name, PYTHONUTF8="1")
        with open(self.log.name, "ab") as log:
            process = subprocess.Popen(
                [sys.executable, str(SERVER), *args], env=env, stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT,
            )
        self.processes.append(process)
        return process, port

    def start_mock(self, *args: str) -> subprocess.Popen:
        mock = subprocess.Popen([sys.executable, "-c", *args])
        self.processes.append(mock)
        return mock

    def test_server_stops_and_frees_its_port_when_the_watched_process_exits(self):
        mock = self.start_mock("import time; time.sleep(600)")
        process, port = self.start_server("--watch-pid", str(mock.pid))
        wait_healthy(port)

        mock.kill()
        mock.wait(timeout=10)
        killed = time.monotonic()
        code = process.wait(timeout=15)
        elapsed = time.monotonic() - killed

        self.assertEqual(code, 0)
        self.assertLessEqual(elapsed, 8.0, f"server took {elapsed:.1f}s to exit")
        self.assertTrue(port_is_free(port))
        print(f"\n  server exited {elapsed:.1f}s after the watched process was killed")

    def test_standalone_keeps_running_without_claude(self):
        gone = self.start_mock("pass")
        gone.wait(timeout=10)
        process, port = self.start_server("--standalone", "--watch-pid", str(gone.pid))
        wait_healthy(port)

        time.sleep(9)  # longer than the grace period plus one check
        self.assertIsNone(process.poll())
        self.assertTrue(healthy(port))

        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/shutdown", data=b"{}",
            headers={"Content-Type": "application/json", "X-Lens": "1"},
        )
        OPENER.open(request, timeout=3).close()
        self.assertEqual(process.wait(timeout=15), 0)


if __name__ == "__main__":
    unittest.main()
