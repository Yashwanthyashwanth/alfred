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


RATE = 48000


def mix_audio(sources: list[tuple[int, list[tuple[float, np.ndarray]]]], t0: float, seconds: float,
              stereo: bool = True) -> np.ndarray:
    """Mix audio sources into one int16 track that lines up with the video.

    Each source is (sample rate, [(time the chunk ended, float32 samples shaped (n, channels))]).
    Chunks are placed by the clock, so silent stretches (a loopback device sends nothing while
    nothing plays) stay silent instead of squeezing the sound earlier. Output: 48 kHz."""
    n = max(int(seconds * RATE), 1)
    out = np.zeros((n, 2), np.float32)
    for rate, chunks in sources:
        cursor = 0
        for t_end, x in chunks:
            if x.ndim == 1:
                x = x[:, None]
            if rate != RATE and len(x) > 1:
                m = int(round(len(x) * RATE / rate))
                x = np.stack([np.interp(np.linspace(0, len(x) - 1, m), np.arange(len(x)), x[:, c])
                              for c in range(x.shape[1])], axis=1).astype(np.float32)
            x = np.repeat(x[:, :1], 2, axis=1) if x.shape[1] == 1 else x[:, :2]
            start = max(int(round((t_end - t0) * RATE)) - len(x), cursor, 0)
            end = min(start + len(x), n)
            if end > start:
                out[start:end] += x[: end - start]
            cursor = start + len(x)
    out = np.clip(out, -1.0, 1.0)
    pcm = (out * 32767).astype(np.int16)
    return pcm if stereo else pcm[:, :1]


class AudioCapture:
    """Your microphone and, optionally, what the laptop is playing (Alfred's voice, YouTube...).

    The laptop's sound is taken from the default output through WASAPI loopback (pyaudiowpatch). If
    that isn't available the recording simply has the mic, and `mode` says so."""

    def __init__(self, mic: bool = True, system: bool = False, mic_device=None):
        self.want_mic, self.want_system, self.mic_device = mic, system, mic_device
        self.mic_chunks: list[tuple[float, np.ndarray]] = []
        self.sys_chunks: list[tuple[float, np.ndarray]] = []
        self.sys_rate = RATE
        self.has_mic = self.has_system = False
        self._mic = self._pa = self._sys = None

    @property
    def mode(self) -> str:
        parts = (["your voice"] if self.has_mic else []) + (["the laptop's sound"] if self.has_system else [])
        return " and ".join(parts) or "no sound"

    def start(self) -> None:
        if self.want_mic:
            try:
                import sounddevice as sd
                self._mic = sd.RawInputStream(
                    samplerate=RATE, channels=1, dtype="int16", device=self.mic_device,
                    callback=lambda d, f, t, s: self.mic_chunks.append(
                        (time.time(), np.frombuffer(bytes(d), np.int16).astype(np.float32).reshape(-1, 1) / 32768)))
                self._mic.start()
                self.has_mic = True
            except Exception:
                self._mic = None
        if self.want_system:
            try:
                import pyaudiowpatch as pa
                self._pa = pa.PyAudio()
                dev = self._pa.get_default_wasapi_loopback()
                ch, self.sys_rate = int(dev["maxInputChannels"]), int(dev["defaultSampleRate"])

                def cb(data, frames, info, status):
                    self.sys_chunks.append((time.time(), np.frombuffer(data, np.int16).astype(np.float32).reshape(-1, ch) / 32768))
                    return (None, pa.paContinue)
                self._sys = self._pa.open(format=pa.paInt16, channels=ch, rate=self.sys_rate, input=True,
                                          input_device_index=dev["index"], frames_per_buffer=1024, stream_callback=cb)
                self.has_system = True
            except Exception:
                self.has_system = False
                if self._pa is not None:
                    self._pa.terminate()
                self._pa = self._sys = None

    def stop(self) -> None:
        if self._mic is not None:
            self._mic.stop()
            self._mic.close()
            self._mic = None
        if self._sys is not None:
            self._sys.stop_stream()
            self._sys.close()
            self._pa.terminate()
            self._sys = self._pa = None

    def write_wav(self, path: Path, t0: float, seconds: float) -> bool:
        if not (self.mic_chunks or self.sys_chunks):
            return False
        stereo = self.has_system
        pcm = mix_audio([(RATE, self.mic_chunks), (self.sys_rate, self.sys_chunks)], t0, seconds, stereo=stereo)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(2 if stereo else 1)
            wf.setsampwidth(2)
            wf.setframerate(RATE)
            wf.writeframes(pcm.tobytes())
        return True

def screen_frame_source(blocked=lambda title: False, max_side: int = 1920):
    """Frames of the whole primary screen for a recording: .env windows blacked out (the same rule as
    screen sharing), scaled to at most max_side and with even sides (H.264 needs that)."""
    import cv2

    from ..app.screen import ScreenShare
    share = ScreenShare(None, extra_blocked=blocked)
    share.cache_s = 0.25                                  # 15 frames a second: look at which windows show a few times a second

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
                 with_audio: bool = True, prefix: str = "alfred", system_audio: bool = False):
        self.prefix = prefix
        self.system_audio = system_audio
        self.audio: AudioCapture | None = None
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
        self.audio = None
        if self.with_audio or self.system_audio:
            self.audio = AudioCapture(mic=self.with_audio, system=self.system_audio, mic_device=self.mic_device)
            self.audio.start()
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
            if self.audio is not None:
                self.audio.stop()
            self._finish(video_only, ff)

    def _finish(self, video_only: Path, ff: str | None) -> None:
        wav = self.path.with_suffix(".wav")
        if self.audio is not None and ff and self.audio.write_wav(wav, self.started, max(self.frames / self.fps, 0.1)):
            r = subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(video_only), "-i", str(wav),
                                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", str(self.path)],
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode == 0:
                video_only.unlink(missing_ok=True)
                wav.unlink(missing_ok=True)
                return
            wav.unlink(missing_ok=True)
        os.replace(video_only, self.path)
