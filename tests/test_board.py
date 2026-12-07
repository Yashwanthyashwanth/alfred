"""The hand-controlled board ("open interface"): install, commands, open/close, camera, sharing, ring."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from alfred.app.main import AppState
from alfred.interface import board as board_mod
from alfred.interface.board import REPO_URL, Board, call_interface_tool

PROPS = {"name": "Props", "items": ["logo.png"], "dirs": [
    {"name": "models", "items": ["models/Engine_V8.glb", "models/car.glb"], "dirs": []}]}


@pytest.fixture
def fake_server():
    """Stands in for barehands' server.py: records /cmd, serves /config, /props, /state."""
    got = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = {"/config": {"name": "Alfred", "orbs": []}, "/props": PROPS, "/state": {"cards": 2}}.get(self.path)
            self.send_response(200 if body is not None else 404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body or {}).encode())

        def do_POST(self):
            cmd = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            got.append(cmd)
            self.send_response(204 if cmd.get("src") != "rejected.glb" else 400)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], got
    srv.shutdown()


def _board(tmp_path, port=8794, **kw):
    (tmp_path / "barehands").mkdir(parents=True, exist_ok=True)
    (tmp_path / "barehands" / "server.py").write_text("# fake", encoding="utf-8")
    return Board(tmp_path, tmp_path / "props", port=port, **kw)


def test_first_use_downloads_barehands_once_pinned(tmp_path, monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "clone":
            (tmp_path / "barehands").mkdir()
            (tmp_path / "barehands" / "server.py").write_text("# fake", encoding="utf-8")
    monkeypatch.setattr(board_mod.subprocess, "run", fake_run)
    b = Board(tmp_path, tmp_path / "props", ref="abc123")
    assert not b.installed()
    b.install()
    b.install()                                           # second call: already there, no download
    assert [c[1] for c in calls] == ["clone", "-C"] and REPO_URL in calls[0] and calls[1][-1] == "abc123"


def test_config_points_the_board_at_alfred_and_the_props_folder(tmp_path):
    b = _board(tmp_path, port=8801)
    b.write_config()
    cfg = json.loads((tmp_path / "barehands" / "barehands.json").read_text(encoding="utf-8"))
    assert cfg["name"] == "Alfred" and cfg["port"] == 8801
    assert {"title": "Props", "path": str(tmp_path / "props"), "kind": "media"} in cfg["orbs"]
    assert (tmp_path / "props").is_dir()


def test_board_commands(tmp_path, fake_server):
    port, got = fake_server
    b = _board(tmp_path, port=port)
    assert "isn't open" in b.command("show", name="engine")
    b.is_open = True
    assert "Engine_V8.glb" in b.command("props")
    assert "Showing models/Engine_V8.glb" in b.command("show", name="engine v8")
    assert "Showing logo.png" in b.command("show", name="logo")
    assert "couldn't find a prop" in b.command("show", name="spaceship")
    assert b.command("card", title="PLAN", text="step one") == "Card added."
    assert "explode" in b.command("explode")
    assert b.command("look").startswith("On the board:")                       # a readable summary, not a raw dump
    assert got == [{"a": "hand", "src": "models/Engine_V8.glb"}, {"a": "add_img", "src": "logo.png"},
                   {"a": "add_card", "title": "PLAN", "body": "step one"}, {"a": "explode"}]
    assert "unknown board action" in b.command("dance")


def test_open_and_close_sequence(tmp_path, monkeypatch):
    events = []
    b = _board(tmp_path, on_share=lambda s: events.append(("share", getattr(s, "label", None) if s else None)),
               release_camera=lambda: events.append("camera released"),
               restore_camera=lambda: events.append("camera restored"),
               ring_state=lambda: "thinking")
    monkeypatch.setattr(b, "_start_server", lambda: events.append("server"))
    monkeypatch.setattr(b, "_launch_browser", lambda: events.append("chrome"))
    monkeypatch.setattr(b, "_find_window", lambda timeout=20.0: (4242, "barehands"))
    monkeypatch.setattr(b, "_minimise_alfred", lambda: events.append("alfred minimised"))
    monkeypatch.setattr(b, "_restore_alfred", lambda: events.append("alfred restored"))
    monkeypatch.setattr(b, "_stop_processes", lambda: events.append("stopped"))
    (tmp_path / "barehands" / "state").mkdir(exist_ok=True)
    assert "sharing: board" in b.open()
    assert events == ["camera released", "server", "chrome", "alfred minimised", ("share", "board")]
    assert "already open" in b.open()
    time.sleep(0.8)                                       # the ring follows Alfred's state
    assert (tmp_path / "barehands" / "state" / "state").read_text(encoding="utf-8") == "thinking"
    del events[:]
    assert "Alfred is back" in b.close()
    assert events == [("share", None), "stopped", "alfred restored", "camera restored"]
    assert "isn't open" in b.close()


def test_open_fails_cleanly_without_chrome(tmp_path, monkeypatch):
    events = []
    b = _board(tmp_path, release_camera=lambda: events.append("released"), restore_camera=lambda: events.append("restored"))
    monkeypatch.setattr(b, "_start_server", lambda: None)
    monkeypatch.setattr(Board, "chrome_path", staticmethod(lambda: None))
    out = b.open()
    assert "Chrome isn't installed" in out and not b.is_open
    assert events == ["released", "restored"]             # the webcam goes back to Alfred


def test_tool_dispatch_without_a_board():
    assert "isn't available" in call_interface_tool(None, "open_interface", {})


def test_app_hands_the_webcam_and_screen_to_the_board():
    cam = SimpleNamespace(running=True, stop=lambda: setattr(cam, "running", False))
    state = SimpleNamespace(camera=cam, camera_was_on=False, camera_switch_target=None, share=None, controller=None,
                            live=SimpleNamespace(controller=None), actions=[])
    AppState._board_release_camera(state)
    assert cam.running is False and state.camera_switch_target is False and state.camera_was_on
    share = SimpleNamespace(label="board")
    AppState._board_share(state, share)
    assert state.share is share and state.controller is not None and state.live.controller is state.controller
    assert state.controller.enabled is False              # seeing is not controlling
    AppState._board_share(state, None)
    assert state.share is None and state.live.controller is None
    state.camera_switch_target = None
    AppState._board_restore_camera(state)
    assert state.camera_switch_target is True


def test_ring_state_follows_live():
    now = time.time()
    ring = AppState.ring_state
    assert ring(SimpleNamespace(live=None)) == "idle"
    live = SimpleNamespace(player=SimpleNamespace(playing_until=now + 5), _awaiting_audio=False, _last_heard=now)
    assert ring(SimpleNamespace(live=live)) == "speaking"
    live = SimpleNamespace(player=SimpleNamespace(playing_until=0), _awaiting_audio=True, _last_heard=now - 2)
    assert ring(SimpleNamespace(live=live)) == "thinking"
    live = SimpleNamespace(player=SimpleNamespace(playing_until=0), _awaiting_audio=False, _last_heard=now - 1)
    assert ring(SimpleNamespace(live=live)) == "listening"
    live = SimpleNamespace(player=SimpleNamespace(playing_until=0), _awaiting_audio=False, _last_heard=now - 60)
    assert ring(SimpleNamespace(live=live)) == "idle"


def _glb_json(path):
    import struct
    data = path.read_bytes()
    assert data[:4] == b"glTF" and struct.unpack("<I", data[8:12])[0] == len(data)
    n = struct.unpack("<I", data[12:16])[0]
    return json.loads(data[20:20 + n])


def test_sample_props_are_valid_and_never_overwrite_yours(tmp_path):
    from alfred.interface.samples import write_samples
    made = write_samples(tmp_path / "props")
    assert [p.relative_to(tmp_path / "props").as_posix() for p in made] == [
        "models/sample_engine.glb", "models/sample_rocket.glb", "holo/sample_tower.glb"]
    for p in made:
        doc = _glb_json(p)
        assert doc["asset"]["version"] == "2.0" and len(doc["nodes"]) >= 5
        assert all("min" in a and "max" in a for a in doc["accessors"][0::3])    # positions need their bounds
    assert len(_glb_json(made[0])["nodes"]) == 14         # the engine has parts for "explode"
    assert write_samples(tmp_path / "props") == []        # a folder with models is left alone
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "car.glb").write_bytes(b"glTF")
    assert write_samples(mine) == [] and [p.name for p in mine.iterdir()] == ["car.glb"]


def test_opening_creates_sample_props_in_an_empty_props_folder(tmp_path):
    b = _board(tmp_path)
    b.write_config()
    assert (tmp_path / "props" / "models" / "sample_engine.glb").is_file()


SAMPLE_PAGE = """<!DOCTYPE html>
<!--
barehands: move things on your screen with your bare hands.
Copyright (C) 2026 Jared Rhodenizer
SPDX-License-Identifier: AGPL-3.0-or-later
-->
<html><head><title>barehands</title></head><body>
<div id="boot">BAREHANDS<br><span style="color:#a8d8cf;font-size:12px;letter-spacing:0.22em">by jaredrhod</span><br><span>loading</span></div>
<script>toast("barehands v1.0", 2000); const e = "BAREHANDS NEEDS ITS SERVER";</script></body></html>"""


def test_board_page_is_branded_but_keeps_the_licence_and_credit_in_the_source():
    from alfred.interface.board import brand_page
    page = brand_page(SAMPLE_PAGE)
    assert "<title>Alfred board</title>" in page and '<div id="boot">ALFRED<br>' in page
    assert 'toast("Alfred board"' in page and "THE BOARD NEEDS ITS SERVER" in page
    assert "by jaredrhod" not in page and "BAREHANDS<br>" not in page
    assert "Copyright (C) 2026 Jared Rhodenizer" in page and "AGPL-3.0-or-later" in page      # header kept
    assert page.index("<!DOCTYPE html>") < page.index("Modified by Alfred") < page.index("<html>")
    assert REPO_URL in page                                                                    # notice names the source
    assert brand_page("<html>no known strings</html>").endswith("<html>no known strings</html>")  # upstream changes are fine


def test_write_page_leaves_the_original_untouched(tmp_path):
    b = _board(tmp_path)
    (tmp_path / "barehands" / "stage.html").write_text(SAMPLE_PAGE, encoding="utf-8")
    (tmp_path / "barehands" / ".git" / "info").mkdir(parents=True)
    (tmp_path / "barehands" / ".git" / "info" / "exclude").write_text("# x\n", encoding="utf-8")
    assert b.write_page() == "alfred-stage.html" and b.write_page() == "alfred-stage.html"
    assert (tmp_path / "barehands" / "stage.html").read_text(encoding="utf-8") == SAMPLE_PAGE
    assert "by jaredrhod" not in (tmp_path / "barehands" / "alfred-stage.html").read_text(encoding="utf-8")
    assert (tmp_path / "barehands" / ".git" / "info" / "exclude").read_text(encoding="utf-8").count("alfred-stage.html") == 1


def test_missing_page_falls_back_to_the_original(tmp_path):
    assert _board(tmp_path).write_page() == "stage.html"      # no stage.html in the fake install


class FakeGenerator:
    def __init__(self, rel):
        self.rel, self.asked = rel, []

    def make(self, description, name=""):
        self.asked.append((description, name))
        return self.rel, ("Made it." if self.rel else "I couldn't build that.")


def test_make_model_shows_the_result_on_the_open_board(tmp_path, monkeypatch):
    from alfred.interface.board import Board, call_interface_tool
    gen = FakeGenerator("generated/stool/stool.glb")
    b = Board(tmp_path, tmp_path / "props", generator=gen)
    cmds = []
    monkeypatch.setattr(b, "_post", lambda cmd: cmds.append(cmd) or True)
    monkeypatch.setattr(b, "props", lambda: ["generated/stool/stool.glb"])
    assert "Open the interface to see it" in call_interface_tool(b, "make_model", {"description": "a stool", "name": "stool"})
    assert gen.asked == [("a stool", "stool")] and cmds == []
    b.is_open = True
    assert "Showing generated/stool/stool.glb" in b.make_model("a stool")
    assert cmds == [{"a": "hand", "src": "generated/stool/stool.glb"}]
    failed = Board(tmp_path, tmp_path / "props", generator=FakeGenerator(""))
    assert failed.make_model("a dragon") == "I couldn't build that."


def test_app_state_gives_the_board_its_generator_settings(tmp_path, monkeypatch):
    from alfred.app.main import AppState
    monkeypatch.setenv("ALFRED_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text('[interface]\ngenerate_model = "gemini-3.5-flash"\nblender_path = "C:/x/blender.exe"\n', encoding="utf-8")
    gen = AppState().board.generator
    assert (gen.model, gen.blender_path, gen.api_key_env) == ("gemini-3.5-flash", "C:/x/blender.exe", "GEMINI_API_KEY") and gen.usage is not None
