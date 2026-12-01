import json
import pathlib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from agent_memory.mcp import librarian


def test_each_memory_tool_maps_to_one_librarian_kind(tmp_path: pathlib.Path):
    note = tmp_path / "fact" / "default" / "a.md"
    cases = {
        "memory_recall": ({"query": "q"}, {"hits": [{"name": "a", "path": "fact/default/a.md"}]}),
        "memory_read": ({"name": "a"}, {"name": "a", "path": str(note)}),
        "memory_record": ({"abstract": "x", "type": "fact", "links": ["b"]}, {"name": "a", "path": str(note)}),
        "memory_correct": ({"name": "a"}, {"name": "a"}),
        "memory_supersede": ({"old": "a", "new": "b"}, {"name": "a"}),
        "memory_delete": ({"name": "a"}, {"name": "a"}),
    }
    kinds = {tool: librarian.event_for(tmp_path, tool, args, result) for tool, (args, result) in cases.items()}
    assert {event["kind"] for event in kinds.values()} == {"search", "read", "create", "edit", "delete"}
    assert kinds["memory_read"]["targets"] == ["fact/default/a.md"]
    assert kinds["memory_record"]["links"] == ["b"]
    assert kinds["memory_supersede"]["targets"] == ["a", "b"]
    assert all(event["store"] == str(tmp_path) for event in kinds.values())


def test_other_tools_and_empty_targets_send_nothing(tmp_path: pathlib.Path):
    assert librarian.event_for(tmp_path, "memory_trace", {"name": "a"}, {}) is None
    assert librarian.event_for(tmp_path, "memory_recall", {"query": "q"}, {"hits": []}) is None


def test_notify_posts_once_without_waiting_and_respects_the_off_switch(tmp_path, monkeypatch):
    received: list[dict] = []
    arrived = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()
            arrived.set()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("LENS_PORT", str(server.server_address[1]))
        monkeypatch.setenv(librarian.ENV_OFF, "0")
        librarian.notify(tmp_path, "memory_read", {"name": "a"}, {"name": "a"})
        assert not arrived.wait(0.3)
        monkeypatch.delenv(librarian.ENV_OFF)
        librarian.notify(tmp_path, "memory_read", {"name": "a"}, {"name": "a"})
        assert arrived.wait(2)
        assert len(received) == 1 and received[0]["kind"] == "read"
    finally:
        server.shutdown()


def test_notify_is_silent_when_no_server_listens(tmp_path, monkeypatch):
    monkeypatch.setenv("LENS_PORT", "9")
    librarian.notify(tmp_path, "memory_read", {"name": "a"}, {"name": "a"})
