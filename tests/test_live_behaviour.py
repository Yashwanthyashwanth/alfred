import time

from alfred.display.client import DisplayClient
from alfred.live.gemini import NOTED_RE, GeminiLive
from alfred.memory import MemoryStore


def test_noted_claims_are_detected():
    for s in ["Duly noted, sir.", "I have noted the path.", "I'll remember that.", "I shall keep that in mind"]:
        assert NOTED_RE.search(s), s
    for s in ["Playing the song now.", "Notable weather today."]:
        assert not NOTED_RE.search(s), s


def test_unprompted_speech_detection():
    g = GeminiLive.__new__(GeminiLive)
    g._user_text, g._tool_turn, g._last_heard = [], False, 0.0
    assert not g._prompted()                     # music/noise, nobody spoke
    g._last_heard = time.time()
    assert g._prompted()                         # Yashwanth just spoke
    g._last_heard, g._tool_turn = 0.0, True
    assert g._prompted()                         # continuing after a tool call


class FakePicker:
    def __init__(self, paths):
        self.paths = paths
        self.excluded = []

    def pick(self, query, folder=None, exclude=None):
        self.excluded.append(set(exclude or ()))
        left = [p for p in self.paths if str(p) not in (exclude or set())]
        return {"chosen": left[:1], "confident": True, "reason": "test"}


def test_asking_again_shows_a_different_picture(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    a, b = tmp_path / "204523.jpg", tmp_path / "204554.jpg"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    d = DisplayClient(store, [tmp_path])
    d.picker = FakePicker([a, b])
    d.cmd = lambda *args, **kw: None             # no real window in tests
    assert "204523" in d.show_photos("father")
    assert "204554" in d.show_photos("father")   # "show the other one"
    assert "already shown every picture" in d.show_photos("father")


def test_file_number_in_photo_request_opens_that_file(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    ev = tmp_path / "events" / "2026-12-05"
    ev.mkdir(parents=True)
    (ev / "204554.jpg").write_bytes(b"x")
    d = DisplayClient(store, [tmp_path / "events"])
    d.cmd = lambda *args, **kw: None
    d.port, d.token = 1, "t"
    assert "204554.jpg" in d.show_photos("204.554")
