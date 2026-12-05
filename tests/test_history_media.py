import time

import cv2
import numpy as np

from alfred.memory import MemoryStore
from alfred.vision.history import FrameHistory, load_frame
from alfred.vision.media import VideoRecorder, take_photo


def _room(seed=1, h=720, w=1280):
    rng = np.random.default_rng(seed)
    img = cv2.GaussianBlur(rng.integers(0, 255, (h, w, 3)).astype(np.uint8), (0, 0), 8)
    cv2.putText(img, "Alfred", (100, 300), cv2.FONT_HERSHEY_SIMPLEX, 4, (255, 255, 255), 8)
    return img


def test_history_drops_duplicates_and_keeps_changes(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    h = FrameHistory(store, tmp_path, lambda: None, heartbeat_s=10_000)
    a, b = _room(1), _room(1).copy()
    b[100:600, 400:900] = (20, 200, 240)        # something big appears
    t = 0.0
    kept = [h.consider(a, (t := t + 1)) for _ in range(20)] + [h.consider(b, (t := t + 1)) for _ in range(5)]
    h.flush()
    assert sum(kept) == 2                       # first frame + the change
    assert h.stats.dropped == 23
    files = list((tmp_path / "history").rglob("*.avif"))
    assert len(files) == 2 and store.stats()["frame"] == 2


def test_small_movements_and_constant_motion(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    h = FrameHistory(store, tmp_path, lambda: None, heartbeat_s=10_000, active_every_s=30)
    base = _room(6)
    kept = 0
    for t in range(120):                      # two minutes of constant motion
        f = base.copy()
        x = 100 + (t * 97) % 900
        f[200:600, x:x + 260] = (30, 160, 230)
        kept += h.consider(f, float(t))
    h.flush()
    assert kept == 4                          # t=0, then one per 30 s of activity


def test_kept_frames_are_small_and_near_original(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    h = FrameHistory(store, tmp_path, lambda: None)
    img = _room(2)
    fid, path, _ = h.keep_now("event", frame=img)
    back = load_frame(path)
    assert back.shape == img.shape                       # full resolution
    assert cv2.PSNR(img, back) > 40                      # visually near-identical
    assert path.stat().st_size < img.nbytes / 20         # >20x smaller than raw


def test_heartbeat_keeps_one_during_long_still_periods(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    h = FrameHistory(store, tmp_path, lambda: None, heartbeat_s=60)
    img = _room(3)
    kept = sum(h.consider(img, float(t)) for t in range(0, 300))
    h.flush()
    assert kept == 5                                      # t=0, 60, 120, 180, 240


def test_take_photo_saves_original_and_memory(tmp_path):
    store = MemoryStore(tmp_path / "m.db", tmp_path)
    h = FrameHistory(store, tmp_path, lambda: None)
    img = _room(4)
    path = take_photo(img, tmp_path / "alfred-photos", store, h, note="me with the new lamp")
    assert path.exists() and path.parent.name == "alfred-photos"
    assert cv2.imread(str(path)).shape == img.shape
    obs = [tuple(r) for r in store.conn.execute("SELECT slot, value FROM observation")]
    assert any(s == "photo" and "new lamp" in v and str(path) in v for s, v in obs)


def test_video_recorder_writes_playable_mp4(tmp_path):
    frames = [_room(5, 360, 640)]

    def src():
        f = frames[0].copy()
        cv2.putText(f, str(time.time()), (20, 340), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
        return f
    rec = VideoRecorder(src, tmp_path / "alfred-video-recording", fps=15, with_audio=False)
    path = rec.start()
    time.sleep(1.5)
    rec.stop()
    assert path.exists() and path.suffix == ".mp4" and path.stat().st_size > 1000
    cap = cv2.VideoCapture(str(path))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    ok, f = cap.read()
    cap.release()
    assert ok and f.shape[:2] == (360, 640) and n >= 10
