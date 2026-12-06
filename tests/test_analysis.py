import numpy as np

from alfred.memory import MemoryStore
from alfred.vision.analysis import Look, People, SceneAnalyzer


def _an(tmp_path, **kw):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    return SceneAnalyzer(store, tmp_path, lambda: None, models=None, **kw), store


def _obs(store):
    return [tuple(r) for r in store.conn.execute("SELECT slot, value, subject FROM observation ORDER BY id")]


def test_appear_needs_two_of_three_and_repeats_are_quiet(tmp_path):
    a, store = _an(tmp_path)
    keys = Look(objects={"keys": 0.8, "person": 0.9}, people=[(1, "Yashwanth")])
    nothing = Look()
    assert a.record(keys, now=1) == []            # seen once: not yet
    assert a.record(nothing, now=2) == []
    changes = a.record(keys, now=3)                # 2 of last 3
    assert "keys appeared" in changes and "Yashwanth appeared" in changes
    for t in range(4, 20):                         # still there: nothing new logged
        assert a.record(keys, now=t) == []
    slots = [s for s, *_ in _obs(store)]
    assert slots.count("object") == 1 and slots.count("person") == 1


def test_brief_flicker_never_logged(tmp_path):
    a, store = _an(tmp_path)
    for t in range(10):
        a.record(Look(objects={"cup": 0.9}) if t == 5 else Look(), now=t)
    assert _obs(store) == []


def test_gone_after_missing_several_looks(tmp_path):
    a, store = _an(tmp_path, gone_after=5)
    cup = Look(objects={"cup": 0.9})
    for t in range(3):
        a.record(cup, now=t)
    changes = []
    for t in range(3, 10):
        changes += a.record(Look(), now=t)
    assert changes == ["cup gone"]
    assert ("object_gone", "cup", "scene") in _obs(store)


def test_refresh_keeps_last_seen_accurate(tmp_path):
    a, store = _an(tmp_path, refresh_s=600)
    keys = Look(objects={"keys": 0.9})
    for t in range(0, 1300, 10):
        a.record(keys, now=float(t))
    assert [s for s, *_ in _obs(store)].count("object") == 3   # t~10, ~610, ~1210


def _emb(seed):
    v = np.random.default_rng(seed).normal(size=128).astype(np.float32)
    return v / np.linalg.norm(v)


def _seen(p, emb, times=3):
    """A stranger seen a few times in a row (one sighting creates nobody)."""
    rng = np.random.default_rng(0)
    out = None
    for i in range(times):
        out = p.identify(emb + rng.normal(scale=0.01, size=128).astype(np.float32), ts=1000.0 + i)
    return out


def test_people_unknown_then_named_merged_and_deleted(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    p = People(store, tmp_path)
    mom = _emb(1)
    pid, name, _ = _seen(p, mom)
    assert name is None and p.display(pid, name) == f"unknown person {pid}"
    pid2, _, s = p.identify(mom + np.random.default_rng(9).normal(scale=0.02, size=128).astype(np.float32))
    assert pid2 == pid and s > 0.9                                 # same face recognised
    other, _, _ = _seen(p, _emb(2))
    assert other not in (None, pid)                                # a different face is someone new
    store.add_observation("person", f"unknown person {pid}", subject=f"person:{pid}")
    store.add_frame("history/x.avif", caption=f"seen: cup, unknown person {pid}")
    keep = p.rename(pid, "Mom")
    assert [x["display"] for x in p.list()][0] == "Mom"
    assert ("person", "Mom", f"person:{keep}") in _obs(store)
    # a second unknown group named Mom merges into the first
    merged = p.rename(other, "Mom")
    assert merged == keep and len(p.list()) == 1
    out = p.delete(keep)
    assert out["faces"] >= 2 and out["memories"] == 1 and p.list() == []
    assert not any("Mom" in str(r) for r in _obs(store))
