"""Photos and video recordings Alfred takes on request.

Photos: full camera resolution, JPEG quality 95, saved to <Pictures>\\alfred-photos and also
kept in Alfred's memory (a near-original AVIF copy plus a "photo" observation).

Videos: full camera resolution and frame rate, H.264 MP4 with the microphone's sound, saved to
<Videos>\\alfred-video-recording. Videos are not copied into memory; only a one-line note that
a recording was made (the camera history already keeps the meaningful frames).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np


def _known_folder(name: str, fallback: str) -> Path:
    """Windows Pictures / Videos folder (respects OneDrive redirection)."""
    guids = {"pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
             "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}"}
    try:
        import ctypes
        from ctypes import wintypes
        from uuid import UUID

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD),
                        ("d4", ctypes.c_ubyte * 8)]
        u = UUID(guids[name])
        g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            p = Path(out.value)
            ctypes.windll.ole32.CoTaskMemFree(out)
            return p
    except Exception:
        pass
    return Path.home() / fallback


def photos_dir(cfg=None) -> Path:
    p = cfg.get("media.photos_dir") if cfg is not None else None
    return Path(p) if p else _known_folder("pictures", "Pictures") / "alfred-photos"


def videos_dir(cfg=None) -> Path:
    p = cfg.get("media.videos_dir") if cfg is not None else None
    return Path(p) if p else _known_folder("videos", "Videos") / "alfred-video-recording"


def take_photo(frame_bgr: np.ndarray, out_dir: Path, store=None, history=None, note: str = "") -> Path:
    import cv2
    out_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    path = out_dir / time.strftime("alfred_%Y-%m-%d_%H-%M-%S.jpg", time.localtime(now))
    path.write_bytes(cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes())
    if store is not None:
        fid = None
        if history is not None:
            kept = history.keep_now("photo", caption=f"photo: {note}".strip(": "), frame=frame_bgr)
            fid = kept[0] if kept else None
        store.add_observation("photo", f"{note + '. ' if note else ''}saved to {path}", ts=now, frame_id=fid)
    return path


def _ffmpeg() -> str | None:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def screen_frame_source(blocked=lambda title: False, max_side: int = 1920):
    """Frames of the whole primary screen for a recording: .env windows blacked out (the same rule as
    screen sharing), scaled to at most max_side and with even sides (H.264 needs that)."""
    import cv2

    from ..app.screen import ScreenShare
    share = ScreenShare(None, extra_blocked=blocked)

    def frame():
        img = share.frame()
        if img is None:
            return None
        h, w = img.shape[:2]
        s = min(1.0, max_side / max(h, w))
        nw, nh = int(w * s) // 2 * 2, int(h * s) // 2 * 2
        return img if (nw, nh) == (w, h) else cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    return frame


class VideoRecorder:
    """Records a frame source (the camera or the screen) and optionally the mic until stop()."""

    def __init__(self, frame_source, out_dir: Path, fps: float = 30.0, mic_device=None,
                 with_audio: bool = True, prefix: str = "alfred"):
        self.prefix = prefix
        self.frame_source = frame_source
        self.out_dir = Path(out_dir)
        self.fps = fps
        self.mic_device = mic_device
        self.with_audio = with_audio
        self.path: Path | None = None
        self.started = 0.0
        self.frames = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._audio: list[bytes] = []
        self._mic = None

    @property
    def recording(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def seconds(self) -> float:
        return time.time() - self.started if self.recording else 0.0

    def start(self) -> Path:
        if self.recording:
            return self.path
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.started = time.time()
        self.path = self.out_dir / time.strftime(f"{self.prefix}_%Y-%m-%d_%H-%M-%S.mp4", time.localtime(self.started))
        self._stop.clear()
        self.frames = 0
        self._audio = []
        if self.with_audio:
            try:
                import sounddevice as sd
                self._mic = sd.RawInputStream(samplerate=48000, channels=1, dtype="int16",
                                              device=self.mic_device,
                                              callback=lambda d, f, t, s: self._audio.append(bytes(d)))
                self._mic.start()
            except Exception:
                self._mic = None
        self._thread = threading.Thread(target=self._loop, daemon=True, name="video-recorder")
        self._thread.start()
        return self.path

    def stop(self) -> Path | None:
        if not self.recording:
            return self.path
        self._stop.set()
        self._thread.join(timeout=30)
        return self.path

    def _loop(self) -> None:
        import cv2
        frame = None
        while frame is None and not self._stop.is_set():
            frame = self.frame_source()
            time.sleep(0.02)
        if frame is None:
            return
        h, w = frame.shape[:2]
        video_only = self.path.with_suffix(".video.mp4")
        ff = _ffmpeg()
        proc = None
        writer = None
        if ff:  # H.264 via ffmpeg: widely playable, near-original quality (CRF 18)
            proc = subprocess.Popen(
                [ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                 "-s", f"{w}x{h}", "-r", str(self.fps), "-i", "-", "-c:v", "libx264",
                 "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(video_only)],
                stdin=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            writer = cv2.VideoWriter(str(video_only), cv2.VideoWriter_fourcc(*"mp4v"), self.fps, (w, h))
        step = 1.0 / self.fps
        next_t = time.time()
        try:
            while not self._stop.is_set():
                f = self.frame_source()
                if f is not None and f.shape[:2] == (h, w):
                    frame = f
                if proc:
                    proc.stdin.write(frame.tobytes())
                else:
                    writer.write(frame)
                self.frames += 1
                next_t += step
                time.sleep(max(0.0, next_t - time.time()))
        finally:
            if proc:
                proc.stdin.close()
                proc.wait(timeout=60)
            if writer:
                writer.release()
            if self._mic is not None:
                self._mic.stop()
                self._mic.close()
            self._finish(video_only, ff)

    def _finish(self, video_only: Path, ff: str | None) -> None:
        if self._audio and ff:
            wav = self.path.with_suffix(".wav")
            with wave.open(str(wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(48000)
                wf.writeframes(b"".join(self._audio))
            r = subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(video_only), "-i", str(wav),
                                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", str(self.path)],
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode == 0:
                video_only.unlink(missing_ok=True)
                wav.unlink(missing_ok=True)
                return
            wav.unlink(missing_ok=True)
        os.replace(video_only, self.path)
