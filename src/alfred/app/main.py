"""`alfred app`: the desktop window.

Left: camera preview, laptop resources, network. Right: the conversation (Gemini Live voice
or text chat with the selected brain) and a Models tab to pick what runs each activity.
"""

from __future__ import annotations

import asyncio
import base64
import time
from collections import deque
from pathlib import Path

import httpx
from nicegui import app, run, ui

from ..assistant import Alfred
from ..brain import BrainError
from ..config import load_config
from .camera import CameraFeed
from .netmon import ENDPOINTS, latency, speed_test
from .settings import save_settings
from .sysmon import SysMon

LIVE_MODELS = ["gemini-4-live", "gemini-3.8-live", "gemini-3.8-live-extended-thinking"]
LIVE_VOICES = ["Charon", "Kore", "Puck", "Fenrir", "Aoede", "Orus", "Leda", "Zephyr"]
LANGS = {"": "Follow my language (Kannada / English)", "kn": "Kannada", "en-IN": "English (India)",
         "en-US": "English (US)", "en-GB": "English (UK)"}
BRAIN_MODELS = {
    "ollama": None,  # filled from the local Ollama install
    # free tier: 3.5 Flash-Lite allows 15 requests/min and 500/day; 3.8 Flash only 5/min, 20/day
    "gemini": ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.8-flash"],
    "openai": ["gpt-6-luna", "gpt-6.1-terra"],
    "groq": ["llama-3.3-70b-versatile"],
    "claude": ["claude-haiku-5-5", "claude-sonnet-5-5"],
}
HISTORY = 60  # seconds of resource history in the charts
EVENT_MODELS = {
    "gemini:gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite (fast, cloud)",
    "gemini:gemini-3.5-flash": "Gemini 3.5 Flash (smarter, cloud)",
    "ollama:qwen3-vl:4b-instruct": "Qwen3-VL 4B (local, slower)",
}

CSS = """
body { background: #0f1115; }
.alfred-card { background: #171a21 !important; border: 1px solid #262b36; border-radius: 14px; }
.metric-label { color: #8b93a7; font-size: 12px; text-transform: uppercase; letter-spacing: .06em; }
.metric-value { color: #e8ebf2; font-size: 20px; font-weight: 600; }
.spec { color: #c3c9d6; font-size: 13px; }
.q-message-text, .q-message-text-content, .q-message-text-content div { user-select: text !important; }
.copy-btn { opacity: .55; } .copy-btn:hover { opacity: 1; }
"""


class AppState:
    def __init__(self):
        self.cfg = load_config()
        self.alfred = Alfred(self.cfg)
        self.sysmon = SysMon()
        self.specs = self.sysmon.specs()
        v = self.cfg.section("vision")
        self.camera = CameraFeed(int(v.get("camera_index", 0)), int(v.get("width", 1280)),
                                 int(v.get("height", 720)))
        from ..vision.control import MediaControl
        from ..vision.history import FrameHistory
        self.history = FrameHistory(self.alfred.store, self.cfg.data_dir, self.camera.frame,
                                    change_threshold=float(self.cfg.get("history.change_threshold", 0.04)),
                                    heartbeat_s=float(self.cfg.get("history.heartbeat_s", 600)))
        self.media = MediaControl(self.cfg, self.alfred.store, self.camera, self.history,
                                  on_action=lambda text: self.actions.append(text))
        from ..display.client import DisplayClient
        from ..vision.media import photos_dir, videos_dir
        dd = Path(self.cfg.data_dir)
        self.display = DisplayClient(
            self.alfred.store, [photos_dir(self.cfg), videos_dir(self.cfg), dd / "history",
                                dd / "frames", dd / "thumbs", dd / "events"],
            extra_roots=lambda: list(self.workspace.folders) if self.workspace else [])
        self.display.on_action = lambda text: self.actions.append(text)
        self.camera_was_on = False
        self.camera_switch_target: bool | None = None   # the Camera card's switch follows this (set from threads)
        from ..interface.board import Board
        from ..vision.media import _known_folder
        self.board = Board(self.cfg.path("interface.dir", "interface"),
                           Path(self.cfg.get("interface.props_dir") or _known_folder("pictures", "Pictures") / "alfred-props"),
                           int(self.cfg.get("interface.port", 8794)), str(self.cfg.get("interface.ref", "eb23bed")),
                           display=self.display, on_share=self._board_share, release_camera=self._board_release_camera,
                           restore_camera=self._board_restore_camera, ring_state=self.ring_state,
                           on_action=lambda text: self.actions.append(text),
                           max_faces=int(self.cfg.get("interface.max_faces", 150_000)),
                           max_download_mb=float(self.cfg.get("interface.max_download_mb", 120)),
                           generate_model=str(self.cfg.get("interface.generate_model", "gemini-3.5-flash-lite")),
                           blender_path=str(self.cfg.get("interface.blender_path", "")),
                           api_key_env=str(self.cfg.get("brain.gemini.api_key_env", "GEMINI_API_KEY")),
                           usage=self.alfred.usage, on_notice=self._board_notice,
                           find_picture=lambda name: self.display.find_file(name),
                           camera_frame=lambda: self.camera.frame() if self.camera.running else None,
                           pause_gpu=self._gpu_pause, resume_gpu=self._gpu_resume)
        self.wake = None              # live.wake.WakeListener ("Alfred" wake word)
        self.start_live = None        # coroutine(initial_text, idle_close_s), set by the Talk tab
        self.loop = None
        self.analyzer = None          # vision.analysis.SceneAnalyzer, created when enabled
        from ..memory.facts import Facts
        from ..vision.analysis import People
        self.facts = Facts(self.alfred.store)
        self.facts.budget_tokens = int(self.cfg.get("memory.instruction_budget_tokens", 1500))
        self.people = People(self.alfred.store, self.cfg.data_dir)
        self._models = None
        self.index = None
        self.picker = None
        from ..memory.semantic import build_semantic, start_indexer
        self.semantic = build_semantic(self.alfred, self.cfg)
        self.facts.semantic = self.semantic
        start_indexer(self.semantic)
        self.scene_changes: list[str] = []
        self.live = None
        self.live_task: asyncio.Task | None = None
        self.hist = {k: deque(maxlen=HISTORY) for k in ("t", "cpu", "ram", "gpu", "vram")}
        self.latencies: deque[float] = deque(maxlen=20)
        self.chat_ms: float | None = None
        self.watcher = None
        self.new_events: list = []
        self.live_events: deque = deque(maxlen=50)
        self.share = None
        self.controller = None
        self.actions: list[str] = []
        self.workspace = None   # tools.workspace.Workspace, set by the Files & programs card
        self.toolchat = None    # tools.agent.ToolChat for typed chat with tools
        import re as _re
        extra = self.cfg.get("screen.blocked_titles", ["api key", "password"])
        self._blocked_re = _re.compile("|".join(_re.escape(p) for p in extra), _re.I) if extra else None
        self.media.blocked = self.blocked_title
        self.media.board_open = lambda: self.board.is_open
        self.media.board_frame = lambda: self.share.frame() if self.share is not None and getattr(self.share, "label", "") == "board" else None

    # ---- the hand-tracked board ("open interface") ----------------------------------------------

    def _board_share(self, share) -> None:
        """The board window becomes what Alfred sees (like picking it in the Screen handover card)."""
        from .screen import Controller
        if share is None:
            if self.share is not None and getattr(self.share, "label", "") == "board":
                self.share = None
                self.controller = None
                if self.live:
                    self.live.controller = None
            return
        self.share = share
        self.controller = Controller(share)          # off until you allow control, as with any shared window
        self.controller.on_action = lambda text: self.actions.append(text)
        if self.live:
            self.live.controller = self.controller

    def _board_notice(self, text: str) -> None:
        """Something happened on the board (a card was tapped): tell Live, quietly, from the picker thread."""
        if self.live is not None and self.loop is not None:
            asyncio.run_coroutine_threadsafe(self.live.note(text), self.loop)

    def _gpu_pause(self) -> None:
        """Photo-to-3D needs most of the GPU: stop the scene analysis (faces, objects) until it is done."""
        self._analyzer_was_on = bool(self.analyzer is not None and self.analyzer.running)
        if self._analyzer_was_on:
            self.analyzer.stop()
            time.sleep(1.5)                                  # let the look in progress finish

    def _gpu_resume(self) -> None:
        if getattr(self, "_analyzer_was_on", False) and self.analyzer is not None:
            self.analyzer.start()
            self._analyzer_was_on = False

    def _board_release_camera(self) -> None:
        """Chrome needs the webcam for hand tracking: stop Alfred's own capture first."""
        self.camera_was_on = self.camera.running
        if self.camera_was_on:
            self.camera.stop()
            self.camera_switch_target = False

    def _board_restore_camera(self) -> None:
        if self.camera_was_on:
            self.camera_switch_target = True

    def ring_state(self) -> str:
        """What the board's ring shows: speaking, thinking, listening or idle."""
        lv = self.live
        if lv is None:
            return "idle"
        now = time.time()
        if lv.player.playing_until > now:
            return "speaking"
        if lv._awaiting_audio and now - lv._last_heard < 20:
            return "thinking"
        return "listening" if now - lv._last_heard < 3 else "idle"

    def models(self):
        """One set of local vision models (CLIP, faces, objects) shared by every feature."""
        if self._models is None:
            from ..vision.analysis import OBJECTS, TAGS, Models
            self._models = Models(Path(self.cfg.root) / "models",
                                  list(self.cfg.get("analysis.objects", OBJECTS)),
                                  list(self.cfg.get("analysis.tags", TAGS)))
        return self._models

    def start_image_index(self) -> None:
        """Index Alfred's pictures and shared folders in the background (new ones every 2 min)."""
        import threading

        from ..vision.image_index import ImageIndex
        from ..vision.media import photos_dir
        from ..vision.picker import Picker
        dd = Path(self.cfg.data_dir)
        self.index = ImageIndex(
            self.alfred.store, dd,
            lambda: [dd / "events", dd / "history", dd / "frames", photos_dir(self.cfg)]
            + (list(self.workspace.folders) if self.workspace else []),
            self.models(), self.people, self.facts)
        self.picker = Picker(self.index, self.facts, self.alfred.usage,
                             user=self.cfg.get("general.user_name", "Yashwanth"))
        self.display.picker = self.picker

        def loop():
            while True:
                try:
                    self.index.update(limit=300)
                except Exception:
                    pass
                time.sleep(120)
        threading.Thread(target=loop, daemon=True, name="image-index").start()

    def faces_in(self, jpg: bytes) -> list[tuple[int | None, str, bool]]:
        """Faces in a Live frame (camera or shared screen) -> (person id or None, display name, named?)."""
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        out = []
        for emb, crop in self.models().faces(img):
            pid, name, _ = self.people.identify(emb, crop)
            out.append((pid, self.people.display(pid, name), bool(name)))
        return out

    def blocked_title(self, title: str) -> bool:
        """Windows the user never wants shared, beyond the built-in .env rule."""
        return bool(self._blocked_re and self._blocked_re.search(title or ""))

    def visual_jpeg(self) -> bytes | None:
        """What Alfred sees in Live: the shared screen if any, else the webcam while it is on."""
        if self.share is not None:
            return self.share.jpeg(max_side=1280, quality=70)
        return self.camera.jpeg(768, 80) if self.camera.running else None

    def reload(self, cfg):
        self.cfg = cfg
        brain = self.alfred.brains.active
        self.alfred = Alfred(cfg)
        self.alfred.semantic = self.semantic
        self.alfred.retriever.semantic = self.semantic
        if brain in self.alfred.brains.brains and brain != cfg.get("brain.default"):
            self.alfred.brains.switch(cfg.get("brain.default", brain))


def _log_error(where: str, e: BaseException) -> None:
    import traceback
    try:
        path = load_config().data_dir / "app.log"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {where}: {e!r}\n")
            fh.write("".join(traceback.format_exception(e)))
    except Exception:
        pass


def _ollama_models(cfg) -> list[str]:
    base = cfg.get("brain.ollama.base_url", "http://localhost:11434/v1").rsplit("/v1", 1)[0]
    try:
        r = httpx.get(f"{base}/api/tags", timeout=2)
        return sorted(m["name"] for m in r.json().get("models", []))
    except Exception:
        return []


def build(state: AppState) -> None:
    ui.add_css(CSS)
    ui.dark_mode(True)
    ui.colors(primary="#6c8cff")

    # ---------------------------------------------------------------- header
    with ui.header().classes("items-center justify-between bg-[#12151b] border-b border-[#262b36]"):
        with ui.row().classes("items-center gap-3"):
            ui.icon("support_agent", size="28px").classes("text-[#6c8cff]")
            ui.label("Alfred").classes("text-xl font-semibold")
        with ui.row().classes("items-center gap-2"):
            live_chip = ui.chip("Live: off", icon="mic_off").props("outline color=grey")
            brain_chip = ui.chip(f"Chat brain: {state.alfred.brains.active}",
                                 icon="psychology").props("outline color=primary")

    with ui.row().classes("w-full no-wrap gap-4 p-4 items-start"):
        # ============================================================ left column
        with ui.column().classes("w-[42%] min-w-0 shrink-0 gap-4"):
            # ---------------------------------------------------- camera
            with ui.card().classes("alfred-card w-full"):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label("Camera").classes("text-lg font-medium")
                    with ui.row().classes("items-center gap-2"):
                        mirror = ui.switch("Mirror", value=True)
                        cam_switch = ui.switch("On", value=False)
                cam_img = ui.interactive_image().classes("w-full rounded-lg bg-black min-h-[240px]")
                cam_note = ui.label("Camera is off. Turn it on to see yourself.").classes("spec")
                with ui.row().classes("w-full items-center gap-2"):
                    async def photo():
                        msg = await run.io_bound(state.media.take_photo, "")
                        ui.notify(msg, type="positive" if "saved" in msg else "warning")
                    ui.button("Take photo", icon="photo_camera", on_click=photo).props("outline dense")

                    async def record():
                        rec = state.media.recorder
                        if rec and rec.recording:
                            msg = await run.io_bound(state.media.stop_recording)
                        else:
                            msg = await run.io_bound(state.media.start_recording)
                        ui.notify(msg, type="positive")
                    rec_btn = ui.button("Record video", icon="fiber_manual_record", on_click=record
                                        ).props("outline dense color=red")
                hist_note = ui.label("").classes("spec")

                def refresh_media():
                    if state.camera_switch_target is not None:   # the board took or returned the webcam
                        cam_switch.value = state.camera_switch_target
                        state.camera_switch_target = None
                    # camera history runs whenever the camera is on
                    if state.camera.running and not state.history.running:
                        state.history.start()
                    elif not state.camera.running and state.history.running:
                        state.history.stop()
                    rec = state.media.recorder
                    if rec and rec.recording:
                        s = int(rec.seconds)
                        rec_btn.set_text(f"Stop recording {s // 60}:{s % 60:02d}")
                    elif rec_btn.text != "Record video":
                        rec_btn.set_text("Record video")
                    h = state.history.stats
                    if h.seen:
                        saved = (1 - h.bytes_kept / max(h.raw_bytes_seen, 1)) * 100
                        hist_note.set_text(
                            f"Camera history: looked at {h.seen} frames, kept {h.kept} "
                            f"({h.bytes_kept / 1e6:.1f} MB, full quality), dropped {h.dropped} "
                            f"repeats; {saved:.1f}% less space than raw.")
                ui.timer(1.0, refresh_media)

                def toggle_cam(e):
                    if e.value:
                        state.camera.start()
                        cam_note.set_text("Starting camera...")
                    else:
                        if state.media.recorder and state.media.recorder.recording:
                            state.media.stop_recording()
                        state.camera.stop()
                        cam_img.set_source("")
                        cam_note.set_text("Camera is off.")
                cam_switch.on_value_change(toggle_cam)

                cam_busy = {"v": False}

                async def refresh_cam():
                    if cam_busy["v"]:
                        return  # previous frame still encoding: skip rather than pile up
                    if not state.camera.running:
                        if state.camera.error:
                            cam_note.set_text(state.camera.error)
                            cam_switch.value = False
                        return
                    cam_busy["v"] = True
                    try:
                        jpg = await run.io_bound(state.camera.jpeg, 640, 60, mirror.value)
                    finally:
                        cam_busy["v"] = False
                    if jpg:
                        cam_img.set_source("data:image/jpeg;base64," + base64.b64encode(jpg).decode())
                        sending = state.live is not None and state.live.camera
                        cam_note.set_text("Alfred can see this (1 frame per second goes to Gemini)."
                                          if sending else "Preview only. Alfred sees it while Live is running.")
                ui.timer(1 / 8, refresh_cam)


            # ---------------------------------------------------- events
            with ui.card().classes("alfred-card w-full"):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label("Event diary").classes("text-lg font-medium")
                    ev_switch = ui.switch("Watch for events", value=False)
                ev_help = ui.label("").classes("spec")
                ev_model = ui.select(EVENT_MODELS, value=state.cfg.get("events.model",
                                     "gemini:gemini-3.5-flash-lite"),
                                     label="Judge model").classes("w-80")
                ev_stats = ui.label("").classes("spec")
                ev_row = ui.row().classes("w-full gap-2 no-wrap overflow-x-auto")

                def draw_events():
                    ev_row.clear()
                    evs = list(state.live_events) + (list(state.watcher.events) if state.watcher else [])
                    evs.sort(key=lambda e: e.ts, reverse=True)
                    with ev_row:
                        for ev in evs[:12]:
                            with ui.column().classes("gap-0 shrink-0 w-[150px]"):
                                if ev.image:
                                    ui.image(str(ev.image)).classes("w-[150px] rounded")
                                ui.label(time.strftime("%H:%M:%S", time.localtime(ev.ts))
                                         ).classes("metric-label")
                                ui.label(ev.activity).classes("spec leading-tight")

                def toggle_events(e):
                    from ..vision.events import EventWatcher, Judge
                    if not e.value:
                        if state.watcher:
                            state.watcher.stop()   # its thread also frees a local judge model
                        ev_stats.set_text("Stopped.")
                        return
                    old = state.watcher
                    if old is not None and old.running:
                        old.stop(wait=0.2)
                        if old.running:  # still finishing a judgement: don't start a second one
                            ui.notify("The previous check is still finishing; try again in a few "
                                      "seconds.", type="warning")
                            ev_switch.value = False
                            return
                    try:
                        judge = Judge(ev_model.value)
                    except Exception as err:
                        ui.notify(str(err), type="negative")
                        ev_switch.value = False
                        return
                    if not state.camera.running:
                        state.camera.start()
                        cam_switch.value = True
                    state.watcher = EventWatcher(
                        state.alfred.store, state.cfg.data_dir, state.camera.frame, judge,
                        user=state.cfg.get("general.user_name", "the user"),
                        on_event=lambda ev: state.new_events.append(ev),
                        usage=state.alfred.usage, history=state.history)
                    state.watcher.carry_over(old)
                    state.watcher.start()
                ev_switch.on_value_change(toggle_events)

                def refresh_events():
                    w = state.watcher
                    live_on = state.live is not None
                    # one model at a time: during Live, Live itself keeps the diary
                    if live_on and w and w.running:
                        w.stop()
                        ev_switch.value = False
                    ev_switch.set_visibility(not live_on)
                    ev_model.set_visibility(not live_on)
                    ev_help.set_text(
                        "Live is keeping the diary with the same Gemini Live model (camera or shared "
                        "screen): calls, visitors, new activities, important things on screen."
                        if live_on else
                        "Live keeps this diary by itself whenever it's on. With Live off, this switch "
                        "can run a separate watcher on the camera (uses the judge model below).")
                    if state.live is not None and state.live.record_events and not (w and w.running):
                        n = len(state.live.events)
                        ev_stats.set_text(f"Recording through Live: {n} event(s) this session.")
                    if w and w.running:
                        s = w.stats
                        judge = f", last judge {s.last_judge_s:.1f} s" if s.last_judge_s else ""
                        err = f"  ⚠ {s.errors[-1]}" if s.errors else ""
                        ev_stats.set_text(f"Looked at {s.looked} frames, judged {s.judged}, kept "
                                          f"{s.saved} photos ({s.bytes_saved / 1024:.0f} KB){judge}.{err}")
                    if state.new_events:
                        state.new_events.clear()
                        draw_events()
                ui.timer(1.0, refresh_events)

            # ---------------------------------------------------- what Alfred notices
            from .people_panel import build_people_panel
            build_people_panel(state)

            # ---------------------------------------------------- facts & corrections
            from .facts_panel import build_facts_panel
            build_facts_panel(state)

            # ---------------------------------------------------- screen
            with ui.card().classes("alfred-card w-full") as share_card:
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label("Screen handover").classes("text-lg font-medium")
                    share_btn = ui.button("Share with Alfred", icon="screen_share").props("outline")
                share_note = ui.label("Not sharing. Alfred can't see your screen.").classes("spec")
                share_img = ui.interactive_image().classes("w-full rounded-lg bg-black")
                share_img.set_visibility(False)
                with ui.row().classes("w-full items-center gap-3"):
                    control_sw = ui.switch("Let Alfred control mouse & keyboard", value=False)
                    control_sw.disable()
                ui.label("Emergency stop: slam the mouse into the top-left corner of the screen, "
                         "or switch control off. Windows showing a .env file are never shared.",
                         ).classes("spec")

                async def pick_window():
                    from .screen import ScreenShare, list_windows
                    if state.share:
                        stop_share()
                        return
                    wins = await run.io_bound(list_windows)
                    with share_card, ui.dialog() as dlg, ui.card().classes("alfred-card min-w-[520px]"):
                        ui.label("What should Alfred see?").classes("text-lg font-medium")
                        ui.label("Asked every time you share.").classes("spec")
                        choice = {"v": None}
                        with ui.column().classes("w-full gap-1 max-h-[60vh] overflow-y-auto"):
                            ui.button("Entire screen", icon="desktop_windows",
                                      on_click=lambda: (choice.update(v=(None, "Entire screen")),
                                                        dlg.submit(True))
                                      ).props("flat align=left").classes("w-full")
                            for w in wins:
                                if w.blocked or state.blocked_title(w.title):
                                    ui.button(f"🔒 {w.title}  (never shared)", icon="block"
                                              ).props("flat disable align=left").classes("w-full")
                                else:
                                    ui.button(w.title, icon="web_asset",
                                              on_click=lambda w=w: (choice.update(v=(w.hwnd, w.title)),
                                                                    dlg.submit(True))
                                              ).props("flat no-caps align=left").classes("w-full")
                        ui.button("Cancel", on_click=lambda: dlg.submit(False)).props("flat")
                    ok = await dlg
                    if not ok or not choice["v"]:
                        return
                    hwnd, title = choice["v"]
                    try:
                        state.share = ScreenShare(hwnd, title, extra_blocked=state.blocked_title)
                    except PermissionError as err:
                        ui.notify(str(err), type="negative")
                        return
                    from .screen import Controller
                    state.controller = Controller(state.share)
                    state.controller.on_action = lambda text: state.actions.append(text)
                    if state.live:
                        state.live.controller = state.controller
                        await state.live.note(f"You are now seeing {title!r} instead of the webcam.")
                    share_btn.set_text("Stop sharing")
                    share_btn.props("color=negative")
                    share_img.set_visibility(True)
                    control_sw.enable()
                share_btn.on_click(pick_window)

                def stop_share():
                    state.share = None
                    state.controller = None
                    if state.live:
                        state.live.controller = None
                    control_sw.value = False
                    control_sw.disable()
                    share_btn.set_text("Share with Alfred")
                    share_btn.props("color=primary")
                    share_img.set_visibility(False)
                    share_note.set_text("Not sharing. Alfred can't see your screen.")

                async def on_control(e):
                    if not state.controller:
                        return
                    if e.value and not state.controller.enabled:
                        with share_card, ui.dialog() as dlg, ui.card().classes("alfred-card"):
                            ui.label("Let Alfred move the mouse and type?").classes("text-lg")
                            ui.label("It will click and type in the shared "
                                     f"{'screen' if state.share.hwnd is None else 'window'} when "
                                     "you ask it to. Stop any time by switching this off or "
                                     "moving the mouse to the top-left corner.").classes("spec")
                            with ui.row():
                                ui.button("Allow", on_click=lambda: dlg.submit(True)).props("color=primary")
                                ui.button("Cancel", on_click=lambda: dlg.submit(False)).props("flat")
                        if not await dlg:
                            control_sw.value = False
                            return
                    state.controller.enabled = bool(e.value)
                control_sw.on_value_change(on_control)

                def refresh_share():
                    if not state.share:
                        if share_btn.text == "Stop sharing":     # the board closed: reset the card
                            stop_share()
                        return
                    if share_btn.text != "Stop sharing":       # the board opened: show it like any share
                        share_btn.set_text("Stop sharing")
                        share_btn.props("color=negative")
                        share_img.set_visibility(True)
                        control_sw.enable()
                    jpg = state.share.jpeg(max_side=640, quality=50)
                    if jpg:
                        share_img.set_source("data:image/jpeg;base64," + base64.b64encode(jpg).decode())
                        mode = "controls" if state.controller and state.controller.enabled else "sees"
                        share_note.set_text((f"sharing: {state.share.label}" if state.share.label else f"Alfred {mode}: {state.share.title}")
                                            + ("" if state.live else " (start Live voice to talk about it)"))
                    else:
                        share_note.set_text(state.share.hidden_reason or "nothing to show")
                        share_img.set_source("")
                ui.timer(1.0, refresh_share)

            # ---------------------------------------------------- files & programs
            from .files_panel import build_files_panel
            build_files_panel(state)

            # ---------------------------------------------------- laptop
            with ui.card().classes("alfred-card w-full"):
                ui.label("Laptop").classes("text-lg font-medium")
                s = state.specs
                g = s.get("gpu") or {}
                with ui.column().classes("gap-0"):
                    ui.label(f"CPU: {s['cpu']} ({s['cores']})").classes("spec")
                    ui.label(f"RAM: {s['ram_gb']:.1f} GB  ·  Disk free: {s['disk_free_gb']:.0f} GB"
                             ).classes("spec")
                    if g:
                        ui.label(f"GPU: {g['name']}, {g['vram_gb']:.1f} GB VRAM, driver {g['driver']}"
                                 ).classes("spec")
                    ui.label(s["os"]).classes("spec")
                metrics = {}
                with ui.grid(columns=4).classes("w-full gap-2 mt-2"):
                    for key, label in [("cpu", "CPU"), ("ram", "RAM"), ("gpu", "GPU"),
                                       ("vram", "VRAM"), ("alfred", "Alfred RAM"),
                                       ("ollama", "Ollama RAM"), ("temp", "GPU temp"),
                                       ("battery", "Battery")]:
                        with ui.column().classes("gap-0"):
                            ui.label(label).classes("metric-label")
                            metrics[key] = ui.label("–").classes("metric-value")
                chart = ui.echart({
                    "backgroundColor": "transparent",
                    "grid": {"left": 36, "right": 10, "top": 28, "bottom": 22},
                    "legend": {"textStyle": {"color": "#8b93a7"}, "top": 0},
                    "tooltip": {"trigger": "axis"},
                    "xAxis": {"type": "category", "data": [], "axisLabel": {"color": "#8b93a7"}},
                    "yAxis": {"type": "value", "min": 0, "max": 100,
                              "axisLabel": {"color": "#8b93a7", "formatter": "{value}%"},
                              "splitLine": {"lineStyle": {"color": "#262b36"}}},
                    "series": [{"name": n, "type": "line", "showSymbol": False, "smooth": True,
                                "data": []} for n in ("CPU", "RAM", "GPU", "VRAM")],
                }).classes("w-full h-48")

                async def refresh_sys():
                    smp = await run.io_bound(state.sysmon.sample)
                    gpu = smp.gpu or {}
                    ram_pct = smp.ram_used_gb / smp.ram_total_gb * 100
                    vram_pct = (gpu["vram_used_gb"] / gpu["vram_total_gb"] * 100) if gpu else 0
                    metrics["cpu"].set_text(f"{smp.cpu:.0f}%")
                    metrics["ram"].set_text(f"{smp.ram_used_gb:.1f}/{smp.ram_total_gb:.0f} GB")
                    metrics["gpu"].set_text(f"{gpu.get('util', 0)}%" if gpu else "n/a")
                    metrics["vram"].set_text(
                        f"{gpu['vram_used_gb']:.1f}/{gpu['vram_total_gb']:.0f} GB" if gpu else "n/a")
                    metrics["alfred"].set_text(f"{smp.alfred_ram_gb:.2f} GB")
                    metrics["ollama"].set_text(f"{smp.ollama_ram_gb:.2f} GB")
                    metrics["temp"].set_text(f"{gpu['temp_c']}°C" if gpu.get("temp_c") else "n/a")
                    metrics["battery"].set_text(
                        f"{smp.battery:.0f}%{' ⚡' if smp.plugged else ''}"
                        if smp.battery is not None else "n/a")
                    h = state.hist
                    h["t"].append(time.strftime("%H:%M:%S"))
                    h["cpu"].append(round(smp.cpu, 1))
                    h["ram"].append(round(ram_pct, 1))
                    h["gpu"].append(gpu.get("util", 0))
                    h["vram"].append(round(vram_pct, 1))
                    chart.options["xAxis"]["data"] = list(h["t"])
                    for i, k in enumerate(("cpu", "ram", "gpu", "vram")):
                        chart.options["series"][i]["data"] = list(h[k])
                    chart.update()
                ui.timer(1.0, refresh_sys)

            # ---------------------------------------------------- network
            with ui.card().classes("alfred-card w-full"):
                ui.label("Network & model latency").classes("text-lg font-medium")
                net = {}
                with ui.grid(columns=3).classes("w-full gap-2"):
                    for key, label in [("Gemini", "Gemini ping"), ("OpenAI", "OpenAI ping"),
                                       ("Ollama (local)", "Ollama ping"),
                                       ("voice", "Voice reply time"), ("chat", "Chat reply time"),
                                       ("speed", "Internet (down / up)")]:
                        with ui.column().classes("gap-0"):
                            ui.label(label).classes("metric-label")
                            net[key] = ui.label("–").classes("metric-value")
                ui.label("Voice reply time = from when you stop talking to Alfred's first sound."
                         ).classes("spec")

                async def refresh_ping():
                    for name, url in ENDPOINTS.items():
                        ms = await latency(url)
                        net[name].set_text(f"{ms:.0f} ms" if ms is not None else "offline")
                ui.timer(15.0, refresh_ping)

                async def do_speed():
                    speed_btn.disable()
                    net["speed"].set_text("testing...")
                    try:
                        r = await speed_test()
                        net["speed"].set_text(f"{r['down_mbps']:.0f} / {r['up_mbps']:.0f} Mbps")
                    except Exception as e:
                        net["speed"].set_text("failed")
                        ui.notify(f"Speed test failed: {e}", type="negative")
                    speed_btn.enable()
                speed_btn = ui.button("Run speed test (~30 MB)", icon="speed", on_click=do_speed
                                      ).props("outline")

        # ============================================================ right column
        with ui.column().classes("flex-1 min-w-0 gap-4"):
            with ui.card().classes("alfred-card w-full"):
                with ui.tabs().classes("w-full") as tabs:
                    t_talk = ui.tab("Talk", icon="forum")
                    t_models = ui.tab("Models", icon="tune")
                    t_usage = ui.tab("Usage & cost", icon="payments")
                with ui.tab_panels(tabs, value=t_talk).classes("w-full bg-transparent"):
                    # ------------------------------------------ talk
                    with ui.tab_panel(t_talk):
                        with ui.row().classes("w-full items-center gap-3"):
                            live_btn = ui.button("Start Live voice", icon="graphic_eq").props(
                                "color=primary")
                            mute = ui.switch("Mute mic", value=False)
                            phones = ui.switch("Headphones on (let me interrupt)",
                                               value=not bool(state.cfg.get("live.half_duplex", True)))
                            wake_sw = ui.switch("Wake word \"Alfred\"",
                                                value=bool(state.cfg.get("wake.enabled", True)))
                            login_sw = ui.switch("Start Alfred when I log in",
                                                 value=__import__("alfred.app.autostart", fromlist=["x"]).is_enabled())
                            status = ui.label("").classes("spec")
                        ui.label("Live voice uses Gemini: your voice (and camera, if allowed) go to "
                                 "Google. On laptop speakers Alfred ignores the mic while it talks; turn on "
                                 "'Headphones on' to be able to interrupt it."
                                 ).classes("spec")
                        log_area = ui.scroll_area().classes(
                            "w-full h-[52vh] rounded-lg bg-[#12151b] p-2")
                        with log_area:
                            log_col = ui.column().classes("w-full gap-1")

                        def add_msg(who: str, text: str):
                            with log_col:
                                if who == "tool":
                                    ui.label(f"🔧 {text}" if not text.startswith(("memory", "where", "what"))
                                             else f"🔎 searched memory: {text}").classes("spec italic")
                                elif who == "action":
                                    ui.label(f"🖱 {text}").classes("spec italic")
                                else:
                                    sent = who == "user"
                                    with ui.row().classes("w-full items-end gap-0 no-wrap "
                                                          + ("justify-end" if sent else "")):
                                        ui.chat_message(text, name="You" if sent else "Alfred",
                                                        sent=sent, stamp=time.strftime("%H:%M"))
                                        ui.button(icon="content_copy",
                                                  on_click=lambda t=text: (ui.clipboard.write(t),
                                                                           ui.notify("Copied", timeout=800))
                                                  ).props("flat round dense size=sm").classes("copy-btn")
                            log_area.scroll_to(percent=1.0)

                        def drain_actions():
                            while state.actions:
                                add_msg("action", state.actions.pop(0))
                        ui.timer(0.5, drain_actions)

                        with ui.row().classes("w-full items-center no-wrap"):
                            box = ui.input(placeholder="Type to Alfred (goes to Live if it's on, "
                                                       "otherwise to the chat brain)").classes(
                                "flex-1").props("outlined dense")

                            async def send():
                                text = (box.value or "").strip()
                                if not text:
                                    return
                                box.value = ""
                                if state.live and state.live.session:
                                    add_msg("user", text)
                                    try:
                                        await state.live.send_text(text)
                                    except Exception as e:
                                        ui.notify(str(e), type="negative")
                                    return
                                add_msg("user", text)
                                t0 = time.perf_counter()
                                if state.alfred.brains.active == "gemini":
                                    from ..tools.agent import ToolChat
                                    try:
                                        if state.toolchat is None:
                                            state.toolchat = ToolChat(
                                                state.alfred, state.workspace,
                                                on_tool=lambda s: add_msg("tool", s),
                                                media=state.media, display=state.display,
                                                facts=state.facts, board=state.board)
                                        reply = await state.toolchat.ask(text)
                                    except Exception as e:
                                        reply = f"(error: {e})"
                                    net["chat"].set_text(f"{time.perf_counter() - t0:.1f} s (gemini + tools)")
                                    add_msg("alfred", reply)
                                    return

                                def answer():
                                    turn = state.alfred.respond(text)
                                    return "".join(turn.reply)
                                try:
                                    reply = await run.io_bound(answer)
                                except BrainError as e:
                                    reply = f"(brain error: {e})"
                                state.chat_ms = (time.perf_counter() - t0) * 1000
                                net["chat"].set_text(f"{state.chat_ms / 1000:.1f} s "
                                                     f"({state.alfred.brains.active})")
                                brain_chip.set_text(f"Chat brain: {state.alfred.brains.active}")
                                add_msg("alfred", reply)
                            box.on("keydown.enter", send)
                            ui.button(icon="send", on_click=send).props("flat round")

                        def on_event(kind, data):
                            if kind == "action":
                                return  # shown from the controller's own log
                            if kind in ("user", "alfred", "tool"):
                                add_msg(kind, data)
                            elif kind == "latency":
                                state.latencies.append(data)
                                avg = sum(state.latencies) / len(state.latencies)
                                net["voice"].set_text(f"{data:.1f} s (avg {avg:.1f})")
                            elif kind == "status":
                                status.set_text(data)
                            elif kind == "camera":
                                cam_switch.value = bool(data)   # the Camera card's switch is the only camera control

                        async def toggle_live():
                            if state.live_task and not state.live_task.done():
                                state.live_task.cancel()
                                return
                            await start_live()

                        async def start_live(initial_text: str | None = None, idle_close_s: float | None = None):
                            if state.live_task and not state.live_task.done():
                                if initial_text and state.live and state.live.session:
                                    await state.live.send_text(initial_text)
                                return
                            from ..live.gemini import GeminiLive
                            if not state.camera.running:
                                cam_switch.value = True   # starts the webcam; Alfred sees it while Live runs
                            try:
                                state.live = GeminiLive(
                                    state.alfred, camera=True, out=lambda s: None,
                                    frame_source=state.visual_jpeg,
                                    on_event=on_event)
                            except Exception as e:
                                ui.notify(f"Can't start Live: {e}", type="negative", timeout=8000)
                                return
                            state.live.muted = mute.value
                            state.live.half_duplex = not phones.value
                            state.live.controller = state.controller
                            state.live.workspace = state.workspace
                            state.live.history = state.history
                            state.live.media = state.media
                            state.live.display = state.display
                            state.live.board = state.board
                            state.live.facts = state.facts
                            state.live.people = state.people
                            if state.cfg.get("analysis.faces", True):
                                state.live.face_fn = state.faces_in

                            def on_live_event(ev):
                                state.live_events.appendleft(ev)
                                state.new_events.append(ev)
                            state.live.event_sink = on_live_event
                            state.live.camera = True  # always stream: camera or shared screen
                            state.live.idle_close_s = idle_close_s
                            if state.wake:
                                state.wake.pause()       # Live has the mic now
                            live_btn.set_text("Stop Live voice")
                            live_btn.props("color=negative")
                            live_chip.set_text(f"Live: {state.live.model}")
                            live_chip.props("icon=mic color=positive")
                            status.set_text("connecting...")

                            async def runner():
                                try:
                                    await state.live.run()
                                except asyncio.CancelledError:
                                    pass
                                except Exception as e:
                                    _log_error("live", e)
                                    ui.notify(f"Live stopped: {e}", type="negative", timeout=10000)
                                finally:
                                    done_live = state.live
                                    if done_live is not None:   # one searchable line per conversation
                                        asyncio.create_task(run.io_bound(done_live.summarize_session))
                                    state.live = None
                                    live_btn.set_text("Start Live voice")
                                    live_btn.props("color=primary")
                                    live_chip.set_text("Live: off")
                                    live_chip.props("icon=mic_off color=grey")
                                    status.set_text("stopped")
                                    if state.wake and wake_sw.value:
                                        state.wake.resume()   # back to listening for "Alfred"

                            async def greet():
                                # say the request that came with the wake word, or just "yes?"
                                for _ in range(100):
                                    if state.live and state.live.session:
                                        break
                                    await asyncio.sleep(0.1)
                                if state.live and state.live.session:
                                    await state.live.send_text(
                                        initial_text if initial_text else
                                        "[system note] Yashwanth just said your name to wake you. Answer "
                                        "with a very short 'Yes, sir?' style reply.")
                            state.live_task = asyncio.create_task(runner())
                            if initial_text is not None:
                                asyncio.create_task(greet())
                        state.start_live = start_live
                        state.loop = asyncio.get_running_loop()
                        live_btn.on_click(toggle_live)

                        def on_wake(rest: str):
                            # called from the wake listener's thread
                            if state.loop and state.start_live:
                                state.loop.call_soon_threadsafe(
                                    lambda: asyncio.ensure_future(state.start_live(rest, 30.0)))

                        def apply_wake(on: bool):
                            from ..live.wake import WakeListener
                            if on:
                                if state.wake is None:
                                    state.wake = WakeListener(on_wake, device=state.cfg.get("voice.input_device") or None)
                                if not state.wake.running:
                                    state.wake.start()
                                if not state.live:
                                    state.wake.resume()
                            elif state.wake:
                                state.wake.stop()
                                state.wake = None

                        async def on_wake_sw(e):
                            await run.io_bound(save_settings, state.cfg.root, {"wake.enabled": bool(e.value)})
                            apply_wake(bool(e.value))
                        wake_sw.on_value_change(on_wake_sw)
                        if wake_sw.value and state.wake is None:
                            try:
                                apply_wake(True)
                            except Exception as e:
                                ui.notify(f"Wake word unavailable: {e}", type="warning")

                        def on_login_sw(e):
                            from . import autostart
                            msg = autostart.enable() if e.value else autostart.disable()
                            ui.notify(msg, type="positive")
                        login_sw.on_value_change(on_login_sw)

                        def sync_live():
                            on = state.live_task is not None and not state.live_task.done()
                            if not on:
                                listening = bool(state.wake and state.wake.running and not state.wake.paused.is_set())
                                want_chip = "Listening for \"Alfred\"" if listening else "Live: off"
                                if live_chip.text != want_chip:
                                    live_chip.set_text(want_chip)
                                    live_chip.props("icon=hearing color=primary" if listening else "icon=mic_off color=grey")
                            want = "Stop Live voice" if on else "Start Live voice"
                            if live_btn.text != want:
                                live_btn.set_text(want)
                                live_btn.props(f"color={'negative' if on else 'primary'}")
                                live_chip.set_text(f"Live: {state.live.model}" if on and state.live
                                                   else "Live: off")
                        ui.timer(0.5, sync_live)

                        def on_phones(e):
                            if state.live:
                                state.live.half_duplex = not e.value
                        phones.on_value_change(on_phones)

                        def on_mute(e):
                            if state.live:
                                state.live.muted = e.value
                        mute.on_value_change(on_mute)

                    # ------------------------------------------ models
                    with ui.tab_panel(t_models):
                        build_models_tab(state, brain_chip)

                    with ui.tab_panel(t_usage):
                        from .usage_tab import build_usage_tab
                        build_usage_tab(state)


def build_models_tab(state: AppState, brain_chip) -> None:
    cfg = state.cfg
    ollama = _ollama_models(cfg)
    fields: dict[str, ui.element] = {}

    def section(title, note=""):
        ui.label(title).classes("text-base font-medium mt-3")
        if note:
            ui.label(note).classes("spec")

    def model_options(brain):
        opts = BRAIN_MODELS.get(brain) or ollama
        cur = cfg.get(f"brain.{brain}.model")
        return sorted(set(opts + ([cur] if cur else [])))

    section("Chat (typed conversation, `alfred chat`)")
    with ui.row().classes("w-full gap-3"):
        brains = [b for b in state.alfred.brains.brains if b != "echo"]
        fields["brain.default"] = ui.select(brains, value=cfg.get("brain.default", "ollama"),
                                            label="Brain").classes("w-48")
        chat_model = ui.select(model_options(cfg.get("brain.default", "ollama")),
                               value=cfg.get(f"brain.{cfg.get('brain.default', 'ollama')}.model"),
                               label="Model", new_value_mode="add-unique").classes("w-72")

        def brain_changed(e):
            chat_model.options = model_options(e.value)
            chat_model.value = cfg.get(f"brain.{e.value}.model")
            chat_model.update()
        fields["brain.default"].on_value_change(brain_changed)

    section("Live voice and camera (`alfred live`, the Talk tab)",
            "Gemini listens, sees one frame a second and talks back in one stream.")
    with ui.row().classes("w-full gap-3"):
        fields["live.model"] = ui.select(sorted(set(LIVE_MODELS + [cfg.get("live.model", LIVE_MODELS[0])])),
                                         value=cfg.get("live.model", LIVE_MODELS[0]),
                                         label="Live model", new_value_mode="add-unique").classes("w-64")
        fields["live.voice"] = ui.select(sorted(set(LIVE_VOICES + [cfg.get("live.voice", "Charon")])),
                                         value=cfg.get("live.voice", "Charon"), label="Voice",
                                         new_value_mode="add-unique").classes("w-40")
        fields["live.language_code"] = ui.select(LANGS, value=cfg.get("live.language_code", ""),
                                                 label="Language").classes("w-72")
        fields["live.half_duplex"] = ui.switch("Ignore mic while Alfred talks (laptop speakers)",
                                               value=bool(cfg.get("live.half_duplex", True)))

    section("Local voice (`alfred voice`, runs on this laptop)")
    with ui.row().classes("w-full gap-3"):
        fields["voice.stt_model"] = ui.select(["large-v3-turbo", "medium", "small", "base"],
                                              value=cfg.get("voice.stt_model", "large-v3-turbo"),
                                              label="Speech to text (English)").classes("w-56")
        fields["voice.kannada_stt_model"] = ui.select(
            {"BuzzASR/kannada": "BuzzASR Kannada", "": "Off"},
            value=cfg.get("voice.kannada_stt_model", "BuzzASR/kannada"),
            label="Speech to text (Kannada)").classes("w-56")
        fields["tts.english"] = ui.select({"kokoro": "Kokoro (British male)", "none": "Off"},
                                          value=cfg.get("tts.english", "kokoro"),
                                          label="Voice (English)").classes("w-56")
        fields["tts.kannada"] = ui.select({"indic-parler": "Indic Parler", "none": "Off"},
                                          value=cfg.get("tts.kannada", "indic-parler"),
                                          label="Voice (Kannada)").classes("w-48")

    section("Camera memory (`alfred caption`)")
    vision_opts = sorted(set([m for m in ollama if "vl" in m or "vision" in m or "llava" in m]
                             + [cfg.get("vision.caption_model", "qwen3-vl:4b-instruct")]))
    fields["vision.caption_model"] = ui.select(vision_opts,
                                               value=cfg.get("vision.caption_model"),
                                               label="Caption model (Ollama)",
                                               new_value_mode="add-unique").classes("w-72")

    async def save():
        changes = {k: f.value for k, f in fields.items()}
        b = changes["brain.default"]
        if chat_model.value:
            changes[f"brain.{b}.model"] = chat_model.value
        new_cfg = await run.io_bound(save_settings, state.cfg.root, changes)
        state.reload(new_cfg)
        state.alfred.brains.switch(b)
        brain_chip.set_text(f"Chat brain: {state.alfred.brains.active}")
        ui.notify("Saved to config.toml. Live changes apply the next time you start Live; "
                  "local voice changes the next time you run `alfred voice`.", type="positive")
    ui.button("Save", icon="save", on_click=save).props("color=primary").classes("mt-4")


def main(native: bool = True, port: int = 8765, show: bool = True, minimized: bool = False) -> None:
    state = AppState()

    def safety_copy():   # memory.db is production data: one consistent snapshot a day
        from ..memory.backup import daily_snapshot
        try:
            dd = Path(state.cfg.data_dir)
            daily_snapshot(dd / "memory.db", dd / "backups", keep=int(state.cfg.get("backup.keep_days", 7)),
                           max_total_gb=float(state.cfg.get("backup.max_total_gb", 5)),
                           max_free_fraction=float(state.cfg.get("backup.max_free_fraction", 0.10)))
        except Exception as e:
            _log_error("daily snapshot", e)
    import threading
    threading.Thread(target=safety_copy, daemon=True, name="daily-snapshot").start()

    try:
        state.start_image_index()
    except Exception as e:
        _log_error("image index", e)

    def root():
        build(state)

    def shutdown():
        state.media.stop_all()   # finish any MP4 properly
        state.history.stop()
        if state.analyzer:
            state.analyzer.stop()
        if state.wake:
            state.wake.stop()
        state.camera.stop()
        state.display.close()
    app.on_shutdown(shutdown)
    if native and minimized:
        app.native.window_args["minimized"] = True
    ui.run(root, title="Alfred", native=native, window_size=(1500, 950) if native else None,
           reload=False, port=port, dark=True, show_welcome_message=False,
           show=show and not native, favicon="🎩")
