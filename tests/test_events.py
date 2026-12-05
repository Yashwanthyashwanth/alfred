import numpy as np

from alfred.memory import MemoryStore
from alfred.vision.events import EventWatcher, SceneGate, _tiny


def _scene(seed, h=360, w=640):
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), np.uint8)
    for _ in range(12):  # big blocks, like furniture
        x, y = rng.integers(0, w - 120), rng.integers(0, h - 90)
        img[y:y + 90, x:x + 120] = rng.integers(30, 230, 3)
    return img


def _with_object(img, x=260, y=120, color=(240, 240, 240)):
    out = img.copy()
    out[y:y + 160, x:x + 140] = color  # something large appears and stays
    return out


class FakeJudge:
    def __init__(self, significant=True):
        self.calls = 0
        self.significant = significant

    def __call__(self, jpeg, prompt):
        self.calls += 1
        return {"activity": f"state {self.calls}", "people": 1, "holding": "a cup",
                "significant": self.significant, "reason": "test"}


def _watcher(tmp_path, judge):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    return EventWatcher(store, tmp_path, lambda: None, judge,
                        gate=SceneGate(cooldown_s=0)), store


def test_static_scene_records_only_the_start(tmp_path):
    judge = FakeJudge()
    w, store = _watcher(tmp_path, judge)
    room = _scene(1)
    for i in range(30):
        w.check(room, now=float(i))
    assert judge.calls == 1 and w.stats.saved == 1


def test_brief_movement_that_returns_is_ignored(tmp_path):
    judge = FakeJudge()
    w, _ = _watcher(tmp_path, judge)
    room = _scene(2)
    moved = _with_object(room)
    t = 0.0
    for _ in range(5):
        w.check(room, now=(t := t + 1))
    w.check(moved, now=(t := t + 1))   # one or two frames of motion...
    w.check(moved, now=(t := t + 1))
    for _ in range(10):                 # ...then back to the same scene
        w.check(room, now=(t := t + 1))
    assert judge.calls == 1


def test_new_settled_state_is_judged_and_saved_small(tmp_path):
    judge = FakeJudge()
    w, store = _watcher(tmp_path, judge)
    room = _scene(3)
    drinking = _with_object(room)
    t = 0.0
    for _ in range(5):
        w.check(room, now=(t := t + 1))
    for _ in range(8):
        w.check(drinking, now=(t := t + 1))
    assert judge.calls == 2 and w.stats.saved == 2
    ev = w.events[0]
    assert ev.image.exists() and ev.image.stat().st_size < 30_000
    assert store.stats()["observation"] >= 2


def test_not_significant_verdict_saves_nothing_and_does_not_retrigger(tmp_path):
    judge = FakeJudge(significant=False)
    w, _ = _watcher(tmp_path, judge)
    room = _scene(4)
    shifted = _with_object(room, color=(10, 10, 10))
    t = 0.0
    for _ in range(5):
        w.check(room, now=(t := t + 1))
    for _ in range(20):
        w.check(shifted, now=(t := t + 1))
    assert judge.calls == 2          # start + one judgement of the new state
    assert w.stats.saved == 1        # only the starting state


def test_lighting_change_alone_is_not_a_candidate():
    room = _scene(5)
    brighter = np.clip(room.astype(np.int16) + 35, 0, 255).astype(np.uint8)
    g = SceneGate(cooldown_s=0)
    g.update(_tiny(room), 0)
    fired = [g.update(_tiny(brighter), float(i)) for i in range(1, 10)]
    assert not any(fired)


def test_save_event_stores_small_photo_and_memory(tmp_path):
    import cv2

    from alfred.vision.events import save_event
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    jpg = cv2.imencode(".jpg", _scene(9, 720, 1280))[1].tobytes()
    ev = save_event(store, tmp_path, jpg, "WhatsApp video call started", "with Ravi",
                    source="screen", people="Ravi")
    assert ev.image.exists() and ev.image.stat().st_size < 30_000
    assert ev.image.name.endswith("_screen.jpg")
    obs = store.conn.execute("SELECT slot, value FROM observation").fetchall()
    assert ("event", "WhatsApp video call started. with Ravi") in [tuple(o) for o in obs]
    assert ("people", "Ravi") in [tuple(o) for o in obs]
