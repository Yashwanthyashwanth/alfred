"""Screen recording by voice: frames, start/stop, time limit, and a real ffmpeg round trip."""

import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from alfred.vision import control, media
from alfred.vision.control import MediaControl
from alfred.vision.media import VideoRecorder, _ffmpeg, screen_frame_source


class Cfg(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class FakeStore:
    def __init__(self):
        self.obs = []

    def add_observation(self, kind, value, **kw):
        self.obs.append((kind, value))


class FakeRecorder:
    """Stands in for VideoRecorder: no ffmpeg, no screen."""
    instances = []

    def __init__(self, frame_source, out_dir, fps=30.0, mic_device=None, with_audio=True, prefix="alfred"):
        self.out_dir, self.fps, self.with_audio, self.prefix = out_dir, fps, with_audio, prefix
        self.path = out_dir / f"{prefix}_test.mp4"
        self.recording = False
        self.seconds = 12.0
        FakeRecorder.instances.append(self)

    def start(self):
        self.recording = True
        return self.path

    def stop(self):
        self.recording = False
        return self.path


@pytest.fixture
def mc(tmp_path, monkeypatch):
    FakeRecorder.instances = []
    monkeypatch.setattr(control, "VideoRecorder", FakeRecorder)
    monkeypatch.setattr(control, "screen_frame_source", lambda blocked: (lambda: None))
    cfg = Cfg({"media.videos_dir": str(tmp_path / "videos")})
    return MediaControl(cfg, FakeStore(), SimpleNamespace(running=False, fps=15), on_action=lambda text: None)


def test_start_and_stop_by_voice(mc, tmp_path):
    out = mc.start_screen_recording()
    assert "alfred-screen_test.mp4" in out and "no sound" in out and "60 minutes" in out
    rec = FakeRecorder.instances[0]
    assert rec.prefix == "alfred-screen" and rec.fps == 15 and rec.with_audio is False
    assert "Already recording the screen" in mc.start_screen_recording()
    out = mc.stop_recording()                              # "stop the recording" stops the screen one
    assert "Saved a 12-second screen recording to" in out and not rec.recording
    assert mc._screen_timer is None
    assert mc.stop_recording() == "Nothing is being recorded."
    assert [k for k, _ in mc.store.obs] == ["video", "video"]


def test_stop_recording_stops_camera_and_screen_together(mc):
    mc.recorder = FakeRecorder(None, Path("."))
    mc.recorder.recording = True
    mc.start_screen_recording()
    out = mc.stop_recording()
    assert "Saved a 12-second video" in out and "screen recording" in out


def test_time_limit_stops_it_by_itself(mc, monkeypatch):
    mc.cfg["media.screen_max_minutes"] = 0.001             # 0.06 s
    notes = []
    mc.on_action = notes.append
    mc.start_screen_recording()
    time.sleep(0.4)
    assert not FakeRecorder.instances[0].recording and any("time limit reached" in n for n in notes)


def test_screen_frames_are_even_sized_and_limited(monkeypatch):
    big = np.zeros((1801, 3201, 3), np.uint8)
    monkeypatch.setattr("alfred.app.screen.ScreenShare.__init__", lambda self, *a, **k: None)
    monkeypatch.setattr("alfred.app.screen.ScreenShare.frame", lambda self: big)
    h, w = screen_frame_source(max_side=1920)().shape[:2]
    assert max(h, w) <= 1920 and h % 2 == 0 and w % 2 == 0
    small = np.zeros((601, 801, 3), np.uint8)
    monkeypatch.setattr("alfred.app.screen.ScreenShare.frame", lambda self: small)
    assert screen_frame_source()().shape[:2] == (600, 800)  # not enlarged; odd sides trimmed by one
    monkeypatch.setattr("alfred.app.screen.ScreenShare.frame", lambda self: None)
    assert screen_frame_source()() is None


@pytest.mark.skipif(_ffmpeg() is None, reason="no ffmpeg")
def test_real_recorder_writes_a_playable_screen_mp4(tmp_path):
    n = {"i": 0}

    def frames():
        n["i"] += 1
        img = np.full((360, 640, 3), 30, np.uint8)
        img[:, : (n["i"] * 8) % 640] = (200, 120, 40)       # something moving
        return img
    rec = VideoRecorder(frames, tmp_path, fps=15, with_audio=False, prefix="alfred-screen")
    path = rec.start()
    time.sleep(1.5)
    rec.stop()
    assert path.name.startswith("alfred-screen_") and path.suffix == ".mp4" and path.stat().st_size > 1000
    assert not list(tmp_path.glob("*.video.mp4"))           # the temporary file is gone
    info = subprocess.run([_ffmpeg(), "-i", str(path)], capture_output=True, text=True).stderr
    assert "h264" in info and "640x360" in info


def test_media_module_keeps_camera_recordings_named_as_before(tmp_path, monkeypatch):
    rec = VideoRecorder(lambda: None, tmp_path, with_audio=False)
    monkeypatch.setattr(rec, "_loop", lambda: None)
    assert rec.start().name.startswith("alfred_") and media.VideoRecorder is VideoRecorder
