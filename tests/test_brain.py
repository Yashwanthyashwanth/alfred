import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from alfred.brain import BrainError, BrainManager, Message, is_kannada, parse_switch_command
from alfred.brain.openai_compat import OpenAICompatBrain


@pytest.mark.parametrize("text,expected", [
    ("use openai", "openai"),
    ("Alfred, use the local brain.", "ollama"),
    ("switch to claude", "claude"),
    ("Alfred switch to ChatGPT", "openai"),
    ("use ollama please", "ollama"),
    ("brain echo", "echo"),
    ("ಆಲ್ಫ್ರೆಡ್ ಲೋಕಲ್ ಬ್ರೇನ್ ಬಳಸು", "ollama"),
    ("use the hammer", None),
    ("I use openai at work every day", None),
    ("what is the weather", None),
])
def test_parse_switch_command(text, expected):
    assert parse_switch_command(text) == expected


def test_is_kannada():
    assert is_kannada("ನಮಸ್ಕಾರ")
    assert not is_kannada("hello")


class FailingBrain:
    name, is_local, streams = "bad", True, True

    def available(self):
        return True, "ok"

    def stream(self, messages):
        raise BrainError("boom")
        yield  # pragma: no cover


def test_default_is_ollama(cfg):
    cfg.raw["brain"].pop("default")
    assert BrainManager(cfg).active == "ollama"


def test_switch_and_fallback(cfg):
    from alfred.brain.echo import EchoBrain
    cfg.raw["brain"]["fallback"] = ["echo"]
    mgr = BrainManager(cfg, brains={"bad": FailingBrain(), "echo": EchoBrain()})
    ok, _ = mgr.switch("bad")
    assert ok and mgr.active == "bad"
    out = "".join(mgr.stream([Message("user", "hi")]))
    assert "You said: hi" in out and mgr.last_used == "echo"
    assert mgr.switch("nope")[0] is False


def test_all_fail_raises(cfg):
    mgr = BrainManager(cfg, brains={"bad": FailingBrain()})
    mgr.active = "bad"
    with pytest.raises(BrainError):
        list(mgr.stream([Message("user", "hi")]))


def test_unavailable_brain_cannot_be_selected(cfg):
    mgr = BrainManager(cfg)
    ok, msg = mgr.switch("claude")  # disabled by default
    assert not ok and "disabled" in msg


class _SSE(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _SSE.last_body = body
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in ["Good ", "evening, ", "sir."]:
            chunk = {"id": "1", "object": "chat.completion.chunk", "created": 0,
                     "model": body["model"],
                     "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


def test_openai_compatible_streaming_against_fake_ollama():
    srv = HTTPServer(("127.0.0.1", 0), _SSE)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        brain = OpenAICompatBrain("ollama", "qwen3:4b",
                                  f"http://127.0.0.1:{srv.server_port}/v1", None, is_local=True)
        assert brain.available()[0]
        out = "".join(brain.stream([Message("system", "be brief"), Message("user", "hello")]))
        assert out == "Good evening, sir."
        assert _SSE.last_body["model"] == "qwen3:4b"
        assert _SSE.last_body["messages"][0]["role"] == "system"
    finally:
        srv.shutdown()


def test_openai_without_key_is_unavailable(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    b = OpenAICompatBrain("openai", "gpt-6-luna", "https://api.openai.com/v1", "OPENAI_API_KEY")
    ok, why = b.available()
    assert not ok and "OPENAI_API_KEY" in why
    with pytest.raises(BrainError):
        list(b.stream([Message("user", "hi")]))
