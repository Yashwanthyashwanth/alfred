"""People recognition: confident when known, an honest "don't recognise" otherwise."""

import time
import types

import numpy as np

from alfred.live.gemini import GeminiLive
from alfred.memory import MemoryStore
from alfred.vision.analysis import People
from alfred.vision.picker import Picker


def _emb(seed):
    v = np.random.default_rng(seed).normal(size=128).astype(np.float32)
    return v / np.linalg.norm(v)


def _blend(a, b, w):
    """A face whose similarity to `a` is controlled by w (0 = a, 1 = b)."""
    v = (1 - w) * a + w * b
    return v / np.linalg.norm(v)


def _people(tmp_path):
    return People(MemoryStore(tmp_path / "m.db", tmp_path), tmp_path)


def _named(p, name, emb):
    pid = p._create([(1.0, emb, None)], 1.0)
    return p.rename(pid, name)


def test_known_face_is_named_and_one_glimpse_of_a_stranger_creates_nobody(tmp_path):
    p = _people(tmp_path)
    me = _named(p, "Yashwanth", _emb(1))
    pid, name, s = p.identify(_blend(_emb(1), _emb(50), 0.2))
    assert (pid, name) == (me, "Yashwanth") and s > 0.42
    pid, name, _ = p.identify(_emb(2))                    # a single sighting of someone new
    assert pid is None and name is None and p.display(pid, name) == "someone I don't recognise"
    assert len(p.list()) == 1                             # no junk "unknown person" entries


def test_stranger_seen_consistently_becomes_unknown_person(tmp_path):
    p = _people(tmp_path)
    friend = _emb(3)
    results = [p.identify(_blend(friend, _emb(60 + i), 0.05), ts=100.0 + i) for i in range(3)]
    assert results[0][0] is None and results[1][0] is None
    assert results[2][0] is not None and results[2][1] is None
    assert p.identify(friend)[0] == results[2][0]         # recognised from then on


def test_unsure_match_gives_no_name_and_learns_nothing(tmp_path):
    p = _people(tmp_path)
    me = _named(p, "Yashwanth", _emb(1))
    faces_before = p.list()[0]["faces"]
    unsure = _blend(_emb(1), _emb(7), 0.72)               # similarity in the 0.30-0.42 band
    s = float(p.scores(unsure)[0][1])
    assert 0.30 <= s < 0.42, s
    pid, name, _ = p.identify(unsure)
    assert pid is None and name is None
    assert p.list()[0]["faces"] == faces_before and p.list()[0]["id"] == me


def test_lookalike_between_two_people_is_not_guessed(tmp_path):
    p = _people(tmp_path)
    a, b = _emb(1), _emb(2)
    _named(p, "Amma", a)
    _named(p, "Appa", b)
    pid, name, _ = p.identify(_blend(a, b, 0.5))          # equally close to both
    assert pid is None and name is None


def test_samples_stay_varied_and_capped(tmp_path):
    p = _people(tmp_path)
    base = _emb(1)
    me = _named(p, "Yashwanth", base)
    for _ in range(10):                                   # the same pose over and over
        p.identify(base, ts=time.time())
    assert p.list()[0]["faces"] == 1
    for i in range(40):                                   # many different angles
        p.identify(_blend(base, _emb(100 + i), 0.35))
    assert p.list()[0]["faces"] <= People.MAX_FACES
    assert p.identify(base)[0] == me


def test_naming_someone_seen_only_briefly(tmp_path):
    p = _people(tmp_path)
    assert p.identify(_emb(4))[0] is None                 # glimpsed once
    pid = p.adopt_stranger()
    assert pid is not None
    p.rename(pid, "Chetan")
    assert p.identify(_emb(4))[1] == "Chetan"


def test_answer_after_a_slow_tool_call_is_not_muted():
    g = GeminiLive.__new__(GeminiLive)
    g._user_text, g._tool_turn, g._last_heard = [], False, time.time() - 10
    assert g._prompted()                                  # 10 s after Yashwanth spoke: still his turn
    g._last_heard = time.time() - 60
    assert not g._prompted()                              # music a minute later: stays quiet


class _Index:
    def search(self, query, k=24, within=None):
        return [{"path": f"C:/pics/{i}.jpg", "score": 1.0, "why": "looks similar"} for i in range(6)]


def test_picker_says_it_does_not_know_a_private_person(monkeypatch):
    pk = Picker(_Index())
    reply = types.SimpleNamespace(text='{"best": [1], "confident": true, "unknown_person": "Chetan", "reason": "x"}',
                                  usage_metadata=None)
    fake = types.SimpleNamespace(models=types.SimpleNamespace(generate_content=lambda **kw: reply))
    monkeypatch.setattr(pk, "_gemini", lambda: fake)
    monkeypatch.setattr("alfred.vision.picker.contact_sheet", lambda paths: b"jpg")
    monkeypatch.setattr("alfred.vision.picker.ImageIndexLike.confident", staticmethod(lambda c: False))
    out = pk.pick("Chetan")
    assert out["chosen"] == [] and "don't know what Chetan looks like" in out["reason"]
