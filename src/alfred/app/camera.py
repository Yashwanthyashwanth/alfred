"""One webcam reader shared by the preview window and the live session."""

from __future__ import annotations

import threading
import time


class CameraFeed:
    def __init__(self, index: int = 0, width: int = 1280, height: int = 720, fps: float = 15):
        self.index, self.width, self.height, self.fps = index, width, height, fps
        self._frame = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: str | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self.error = None
        self._thread = threading.Thread(target=self._loop, daemon=True, name="camera-feed")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self._thread = None
        with self._lock:
            self._frame = None

    def _loop(self) -> None:
        import cv2
        cap = cv2.VideoCapture(self.index, cv2.CAP_MSMF)
        if not cap.isOpened():
            cap = cv2.VideoCapture(self.index)
        if not cap.isOpened():
            self.error = ("camera would not open (check Windows Settings > Privacy > Camera, "
                          "or close other apps using it)")
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        try:
            while not self._stop.is_set():
                ok, frame = cap.read()
                if ok:
                    with self._lock:
                        self._frame = frame
                else:
                    time.sleep(0.05)
                time.sleep(max(0.0, 1 / self.fps - 0.01))
        finally:
            cap.release()

    def frame(self):
        """Latest BGR frame (a copy), or None."""
        with self._lock:
            return None if self._frame is None else self._frame.copy()

    def jpeg(self, max_side: int = 768, quality: int = 80, mirror: bool = False) -> bytes | None:
        import cv2
        with self._lock:
            frame = None if self._frame is None else self._frame.copy()
        if frame is None:
            return None
        if mirror:
            frame = cv2.flip(frame, 1)
        h, w = frame.shape[:2]
        s = max_side / max(h, w)
        if s < 1:
            frame = cv2.resize(frame, (int(w * s), int(h * s)))
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        return buf.tobytes() if ok else None
