"""Camera history: look at a frame every second, keep only the ones that matter.

Every second the latest webcam frame is compared (on a tiny 64x36 copy) with the last frame
that was kept. Frames that look the same are dropped in memory, without ever touching the
disk. A frame is kept when the scene has settled into something new (so fidgeting and small
body movements don't count), once every `active_every_s` while things keep moving, when an
event or photo asks for it, and as a slow heartbeat during long still periods. Kept frames are written at full resolution as AVIF
(quality 85): about 30-50 KB for a 720p frame, ~3x smaller than a high-quality JPEG and ~80x
smaller than the raw frame, while staying visually near-identical to the original (PSNR ~47 dB).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

AVIF_QUALITY = 85
AVIF_SPEED = 8


def encode_avif(frame_bgr: np.ndarray, path: Path, quality: int = AVIF_QUALITY) -> int:
    """Write a near-original-quality AVIF; returns its size in bytes."""
    import cv2
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)).save(
        path, "AVIF", quality=quality, speed=AVIF_SPEED)
    return path.stat().st_size


def load_frame(path: Path) -> np.ndarray:
    """Decode a stored frame (AVIF or JPEG) back to a full-resolution BGR image."""
    import cv2
    from PIL import Image
    return cv2.cvtColor(np.array(Image.open(path).convert("RGB")), cv2.COLOR_RGB2BGR)


def write_thumb(frame_bgr: np.ndarray, path: Path, side: int = 320, quality: int = 70) -> Path:
    import cv2
    h, w = frame_bgr.shape[:2]
    s = side / max(h, w)
    small = cv2.resize(frame_bgr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else frame_bgr
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes())
    return path


@dataclass
class HistoryStats:
    seen: int = 0
    kept: int = 0
    dropped: int = 0
    bytes_kept: int = 0
    raw_bytes_seen: int = 0


class FrameHistory:
    def __init__(self, store, data_dir: Path, frame_source, interval_s: float = 1.0,
                 change_threshold: float = 0.06, heartbeat_s: float = 600.0,
                 quality: int = AVIF_QUALITY, settle_max: float = 0.03, active_every_s: float = 30.0):
        self.store = store
        self.data_dir = Path(data_dir)
        self.frame_source = frame_source
        self.interval_s = interval_s
        self.change_threshold = change_threshold
        self.heartbeat_s = heartbeat_s
        self.quality = quality
        self.settle_max = settle_max
        self.active_every_s = active_every_s
        self._prev_tiny: np.ndarray | None = None
        self.stats = HistoryStats()
        self.recent: deque = deque(maxlen=10)       # (ts, frame) of the last ~10 s, in memory
        self._last_kept_tiny: np.ndarray | None = None
        self._last_kept_ts = 0.0
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="frame-encode")
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if not self.running:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="frame-history")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _path_for(self, ts: float, tag: str = "") -> Path:
        lt = time.localtime(ts)
        name = time.strftime("%H%M%S", lt) + f"_{int((ts % 1) * 1000):03d}" + (f"_{tag}" if tag else "")
        return self.data_dir / "history" / time.strftime("%Y-%m-%d", lt) / f"{name}.avif"

    def _save(self, ts: float, frame: np.ndarray, tag: str, caption: str | None) -> tuple[int, Path]:
        path = self._path_for(ts, tag)
        size = encode_avif(frame, path, self.quality)
        fid = self.store.add_frame(path.relative_to(self.data_dir).as_posix(), ts=ts, caption=caption)
        with self._lock:
            self.stats.kept += 1
            self.stats.bytes_kept += size
        return fid, path

    def consider(self, frame: np.ndarray, now: float | None = None) -> bool:
        """Keep or drop one frame. Returns True if it will be kept. Public for tests."""
        from .events import _tiny, change
        now = now if now is not None else time.time()
        tiny = _tiny(frame)
        self.recent.append((now, frame))
        with self._lock:
            self.stats.seen += 1
            self.stats.raw_bytes_seen += frame.nbytes
        prev, self._prev_tiny = self._prev_tiny, tiny
        first = self._last_kept_tiny is None
        differs = first or change(self._last_kept_tiny, tiny) >= self.change_threshold
        settled = prev is not None and change(prev, tiny) <= self.settle_max
        since = now - self._last_kept_ts
        keep = (first
                or (differs and settled)                         # a new, steady scene
                or (differs and since >= self.active_every_s)    # sample ongoing activity
                or since >= self.heartbeat_s)                     # proof of life when still
        if not keep:
            with self._lock:
                self.stats.dropped += 1
            return False
        self._last_kept_tiny = tiny
        self._last_kept_ts = now
        self._pool.submit(self._save, now, frame.copy(), "", None)
        return True

    def keep_now(self, tag: str = "event", caption: str | None = None,
                 frame: np.ndarray | None = None) -> tuple[int, Path, np.ndarray] | None:
        """Keep the current frame right away (for events and photos), synchronously."""
        if frame is None:
            frame = self.frame_source()
        if frame is None:
            return None
        now = time.time()
        fid, path = self._save(now, frame, tag, caption)
        from .events import _tiny
        self._last_kept_tiny = _tiny(frame)
        self._last_kept_ts = now
        return fid, path, frame

    def flush(self, timeout: float = 10.0) -> None:
        """Wait for queued encodes (tests, shutdown)."""
        self._pool.submit(lambda: None).result(timeout=timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            t0 = time.time()
            frame = self.frame_source()
            if frame is not None:
                try:
                    self.consider(frame, t0)
                except Exception:
                    pass
            self._stop.wait(max(0.0, self.interval_s - (time.time() - t0)))
