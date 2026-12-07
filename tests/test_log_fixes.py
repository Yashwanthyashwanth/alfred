"""Bugs found in Alfred's logs (2026-12-06/07): phantom camera toggles, photos while the board holds the camera,
Gemini busy during make_model, a search nobody agreed to, the Chrome warning bar, invented gesture advice."""

import time
from types import SimpleNamespace

import numpy as np
import pytest

from alfred.interface import board as board_mod
from alfred.interface.blender_gen import BlenderGenerator
from alfred.live.gemini import GeminiLive
from alfred.vision import control
from alfred.vision.control import MediaControl


def live(heard_ago=1.0, video_on=True):
    g = GeminiLive.__new__(GeminiLive)
    g.video_on, g._last_heard, g.events = video_on, time.time() - heard_ago, []
    g.on_event = lambda kind, data: g.events.append((kind, data))
    return g


# ---- camera_control: 30 unprompted on/off pairs in two days -------------------------------------------------------

def test_a_normal_camera_request_still_works():
    g = live()
    assert g._camera_control(False) == "Camera off; voice only now." and g.video_on is False
    assert g._session_tool("camera_control", {"on": True}) == "Camera on." or g.video_on is True    # later, a separate request
    assert g.events[0] == ("camera", False)


def test_camera_calls_nobody_asked_for_are_ignored():
    g = live(heard_ago=120)                                    # a greeting after the wake word: nobody has spoken
    assert g._camera_control(True).startswith("Ignored: nobody asked") and g.video_on is True and g.events == []


def test_an_on_off_pair_in_one_breath_leaves_the_camera_as_it_was():
    g = live(video_on=False)
    assert g._camera_control(True) == "Camera on." and g.video_on is True              # first call of the pair
    out = g._camera_control(False)                                                     # one second later, the opposite
    assert out.startswith("Ignored") and g.video_on is False                           # back to the original state
    assert g.events == [("camera", True), ("camera", False)]
    g2 = live(video_on=True)
    g2._camera_control(False)
    g2._cam_call = (time.time() - 30, False, True)                                     # much later: a real change of mind
    assert g2._camera_control(True) == "Camera on." and g2.video_on is True


# ---- photos and screenshots while the board has the webcam ------------------------------------------------------

class Store:
    def __init__(self):
        self.obs = []

    def add_observation(self, kind, value, **kw):
        self.obs.append((kind, value))


class Cfg(dict):
    def get(self, key, default=None):
        return super().get(key, default)


def media(tmp_path, board_open, board_frame):
    started = []
    cam = SimpleNamespace(running=False, fps=15, start=lambda: started.append(1), frame=lambda: None)
    mc = MediaControl(Cfg({"media.photos_dir": str(tmp_path / "photos")}), Store(), cam, on_action=lambda text: None)
    mc.board_open, mc.board_frame = lambda: board_open, lambda: board_frame
    return mc, started


def test_a_photo_while_the_board_is_open_saves_the_boards_view(tmp_path):
    mc, started = media(tmp_path, True, np.full((40, 60, 3), 90, np.uint8))
    out = mc.take_photo("the options list")
    assert out.startswith("Photo saved to") and started == []                         # Alfred's own camera was not started
    assert list((tmp_path / "photos").glob("alfred_*.jpg")) and "the board's view" in mc.store.obs[0][1]


def test_without_any_picture_the_message_is_unchanged(tmp_path):
    mc, _ = media(tmp_path, False, None)
    mc._frame = lambda wait_s=0: None                           # no need to wait four seconds for a camera that is not there
    assert "isn't giving a picture" in mc.take_photo()


def test_take_screenshot_saves_the_screen(tmp_path, monkeypatch):
    mc, _ = media(tmp_path, False, None)
    monkeypatch.setattr(control, "screen_frame_source", lambda blocked, max_side=0: (lambda: np.full((50, 80, 3), 120, np.uint8)))
    out = mc.take_screenshot("the globe list")
    assert out.startswith("Screenshot saved to") and list((tmp_path / "photos").glob("alfred-screenshot_*.jpg"))
    monkeypatch.setattr(control, "screen_frame_source", lambda blocked, max_side=0: (lambda: None))
    assert "couldn't capture" in mc.take_screenshot()


# ---- Gemini busy (503) while writing a Blender script -----------------------------------------------------------

def busy_error(code=503):
    from google.genai import errors
    return errors.ServerError(code, {"error": {"code": code, "message": "high demand", "status": "UNAVAILABLE"}})


def generator(tmp_path, monkeypatch, behaviour):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    gen = BlenderGenerator(tmp_path)
    gen.RETRY_WAIT_S = (0.0, 0.0)
    calls = []

    def generate_content(model, contents, config):
        calls.append(model)
        return behaviour(model, len(calls))
    gen._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    return gen, calls


def test_a_busy_model_is_retried_then_the_fallback_model_answers(tmp_path, monkeypatch):
    def behaviour(model, n):
        if model == "gemini-3.5-flash-lite":
            raise busy_error()
        return SimpleNamespace(text="```python\nimport bpy\n```", usage_metadata=None)
    gen, calls = generator(tmp_path, monkeypatch, behaviour)
    assert "import bpy" in gen._gemini("a stool")
    assert calls == ["gemini-3.5-flash-lite"] * 3 + ["gemini-3.5-flash"]


def test_when_everything_is_busy_alfred_says_what_happened_and_that_blender_is_fine(tmp_path, monkeypatch):
    def behaviour(model, n):
        raise busy_error()
    gen, calls = generator(tmp_path, monkeypatch, behaviour)
    rel, msg = gen.make("an earth globe")
    assert rel == "" and "too busy" in msg and "Blender itself is fine" in msg and "no Blender script was written" in msg
    assert len(calls) == 6                                                              # 3 tries on each of the two models


def test_other_errors_are_not_retried(tmp_path, monkeypatch):
    def behaviour(model, n):
        raise busy_error(400)
    gen, calls = generator(tmp_path, monkeypatch, behaviour)
    assert "couldn't get the script written" in gen.make("a thing")[1] and len(calls) == 1


# ---- the board: ask first, Chrome flags, real gestures ------------------------------------------------------------

def test_search_waits_for_a_yes(tmp_path):
    b = board_mod.Board(tmp_path, tmp_path / "props")
    out = b.search_models("earth globe")
    assert "ask the user first" in out and "agreed=true" in out and b.online.results == []
    tool = next(t for t in board_mod.INTERFACE_TOOLS if t[0] == "search_models")
    assert "agreed" in tool[2] and tool[2]["agreed"][0] == "BOOLEAN"


def test_chrome_opens_without_the_warning_bar_flag(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(board_mod.Board, "chrome_path", staticmethod(lambda: "chrome.exe"))
    monkeypatch.setattr(board_mod.subprocess, "Popen", lambda args, **kw: seen.append(args) or SimpleNamespace(poll=lambda: None))
    b = board_mod.Board(tmp_path, tmp_path / "props")
    b._launch_browser()
    assert seen and not any("fake-ui" in a for a in seen[0]) and any(a.startswith("--app=") for a in seen[0])


def test_alfred_knows_the_real_gestures():
    p = board_mod.INTERFACE_PROMPT.format(user="Yashwanth")
    assert "pinch" in p and "rotate" in p and "clap clears" in p and "claw" not in p.lower()


@pytest.mark.parametrize("name", ["camera_control", "take_screenshot"])
def test_tools_are_declared(name):
    from alfred.live.gemini import SESSION_TOOLS
    from alfred.vision.control import MEDIA_TOOLS
    assert name in {t[0] for t in SESSION_TOOLS + MEDIA_TOOLS}
