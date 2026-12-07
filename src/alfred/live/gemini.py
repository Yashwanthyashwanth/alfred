"""`alfred live`: talk to Alfred through the Gemini Live API.

One WebSocket carries everything: mic audio (16 kHz PCM) and, with --camera, one webcam
JPEG per second go up; Gemini's own voice (24 kHz PCM) and transcripts of both sides come
back. Gemini handles turn-taking and barge-in. Alfred's part is the persona, a
`memory_search` tool backed by the local SQLite memory, and logging both sides of the
conversation into that memory so `alfred recall` / `alfred ask` keep working.

Audio and camera frames leave the laptop (to Google). Needs GEMINI_API_KEY in .env and the
`gemini` extra (`google-genai`).
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from pathlib import Path

import numpy as np  # noqa: F401  (also used for event frames)

from ..assistant import PERSONA, Alfred
from ..brain import is_kannada
from ..memory import format_evidence
from ..tools.workspace import TOOL_PROMPT as WS_PROMPT
from ..tools.workspace import TOOLS as WS_TOOLS
from ..tools.workspace import call_tool

WS_TOOL_NAMES = {name for name, *_ in WS_TOOLS}
NOTED_RE = re.compile(r"\b(noted|i(?:'ll| will| shall) (?:always )?remember|made a note|i shall note|duly noted|"
                      r"i(?:'ve| have)? (?:successfully )?saved|i(?:'ll| will| shall) (?:not|never) forget|"
                      r"i(?:'ll| will| shall) keep\b.{0,40}\bin mind)", re.IGNORECASE)

from ..display.client import DISPLAY_PROMPT, DISPLAY_TOOL_NAMES, DISPLAY_TOOLS, call_display_tool  # noqa: E402
from ..interface.board import INTERFACE_PROMPT, INTERFACE_TOOL_NAMES, INTERFACE_TOOLS, call_interface_tool  # noqa: E402
from ..memory.facts import FACT_TOOL_NAMES, FACT_TOOLS  # noqa: E402
from ..vision.control import MEDIA_PROMPT, MEDIA_TOOL_NAMES, MEDIA_TOOLS  # noqa: E402

MIC_RATE = 16000
OUT_RATE = 24000
CHUNK_MS = 50

LIVE_EXTRA = """

You are speaking live{camera}. For anything about the past, call memory_search first. \
When corrected, call remember_fact, then act on it. If unsure which file, photo or person \
{user} means, show the likely options and say you're assuming. Keep replies short."""

CAMERA_NOTE = ", and you can see {user} through the laptop webcam (one frame per second)"

SCREEN_EXTRA = """

When {user} shares the screen, frames show it instead of the webcam. click/type_text/\
press_keys/scroll use 0-1000 coordinates on the latest frame; act step by step. Never touch .env \
files."""

EVENT_PROMPT = """

Silently call record_event for noteworthy moments (calls, visitors, new activities, important \
things on screen); not for small movements or repeats. Never reply aloud to [visual check] or \
[system note] messages."""

SESSION_TOOLS = [
    ("end_conversation", "End this live conversation (go quiet / go to sleep). Use when Yashwanth says "
     "stop, that's all, go to sleep, bye, or 'stop yourself'.", {}, []),
    ("camera_control", "Turn the webcam off (voice only) or back on, only when the user asks.",
     {"on": ("BOOLEAN", "true = camera on, false = camera off")}, ["on"]),
    ("label_photo", "Note who/what is in a picture so it's found instantly next time.",
     {"name": ("STRING", "file name or path"), "note": ("STRING", "who/what is in it")}, ["name", "note"]),
    ("name_person", "Save the name of a person in view (an introduction, or 'this is me').",
     {"name": ("STRING", "their name"),
      "who": ("STRING", "e.g. 'unknown person 5'; empty = the unknown person in view")}, ["name"]),
]
SESSION_TOOL_NAMES = {n for n, *_ in SESSION_TOOLS}

EVENT_TOOL = ("record_event", "Save a moment to the visual diary with a photo of what you see now.", {
    "title": ("STRING", "short title, e.g. 'WhatsApp video call with a friend started'"),
    "details": ("STRING", "one or two sentences: who, what, anything worth remembering"),
    "people": ("STRING", "who was involved, if known"),
}, ["title"])

CONTROL_TOOLS = [
    ("click", "Click on the shared screen.", {
        "x": ("NUMBER", "0-1000 from the left edge of the frame"),
        "y": ("NUMBER", "0-1000 from the top edge of the frame"),
        "button": ("STRING", "left or right (default left)"),
        "double": ("BOOLEAN", "double-click"),
    }, ["x", "y"]),
    ("type_text", "Type text into whatever has keyboard focus.", {
        "text": ("STRING", "the text"),
        "enter": ("BOOLEAN", "press Enter afterwards"),
    }, ["text"]),
    ("press_keys", "Press a key or shortcut, e.g. 'enter', 'ctrl+l', 'alt+tab', 'win'.", {
        "keys": ("STRING", "keys joined with +"),
    }, ["keys"]),
    ("scroll", "Scroll the shared screen.", {
        "direction": ("STRING", "up or down"),
        "amount": ("INTEGER", "how far, 1-10"),
        "x": ("NUMBER", "optional 0-1000 position to scroll at"),
        "y": ("NUMBER", "optional 0-1000 position to scroll at"),
    }, ["direction"]),
]


class _Player:
    """Plays 24 kHz PCM from a byte buffer; `clear()` drops queued audio on barge-in."""

    def __init__(self, device=None):
        import sounddevice as sd
        self._buf = bytearray()
        self._lock = threading.Lock()
        self.playing_until = 0.0
        self._stream = sd.RawOutputStream(samplerate=OUT_RATE, channels=1, dtype="int16",
                                          device=device, callback=self._callback,
                                          blocksize=int(OUT_RATE * CHUNK_MS / 1000))
        self._stream.start()

    def _callback(self, outdata, frames, time_info, status):
        n = frames * 2
        with self._lock:
            chunk = bytes(self._buf[:n])
            del self._buf[:n]
        outdata[:len(chunk)] = chunk
        if len(chunk) < n:
            outdata[len(chunk):] = b"\x00" * (n - len(chunk))

    def add(self, pcm: bytes) -> None:
        with self._lock:
            self._buf.extend(pcm)
            queued = len(self._buf) / 2 / OUT_RATE
        self.playing_until = time.time() + queued

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()
        self.playing_until = 0.0

    def close(self) -> None:
        self._stream.stop()
        self._stream.close()


class GeminiLive:
    """`frame_source` (optional) returns the latest webcam JPEG; `on_event(kind, data)` gets
    "user", "alfred", "tool", "status" and "latency" (seconds) events for a UI."""

    def __init__(self, alfred: Alfred, camera: bool = False, out=print,
                 frame_source=None, on_event=None):
        from google import genai
        self.alfred = alfred
        self.cfg = alfred.cfg
        self.camera = camera
        self.out = out
        self.frame_source = frame_source
        self.controller = None   # app.screen.Controller when the screen is shared
        self.workspace = None    # tools.workspace.Workspace when folders are shared
        self.record_events = bool(self.cfg.get("live.record_events", True))
        self.event_sink = None   # callable(Event) for the UI; events are stored either way
        self.history = None      # vision.history.FrameHistory (full-quality event frames)
        self.media = None        # vision.control.MediaControl (photos, recordings)
        self.display = None      # display.client.DisplayClient (presentation window)
        self.board = None        # interface.board.Board (hand-tracked 3D board)
        self.idle_close_s: float | None = None   # end the session after this much quiet (wake word)
        self.facts = None        # memory.facts.Facts
        self.face_fn = None      # jpeg -> [(person_id, display name, named?)]
        self._in_view: dict[int, float] = {}
        self._unprompted = False
        self._tool_turn = False
        self._fact_saved = False
        self._facts_shared: set[int] = set()   # facts already given to the model this session
        self.session_lines: list[str] = []
        self.session_actions: list[str] = []
        self._session_start = time.time()
        self._told: set[int] = set()
        self._face_t = 0.0
        self.video_on = True
        self._closing = False
        self._last_activity = time.time()
        self.events: list = []
        self._last_jpeg: bytes | None = None
        self._source = "camera"
        self._silent_turn = False
        self._gate = None
        self.on_event = on_event or (lambda kind, data: None)
        self.muted = False
        self.session = None
        self.last_latency: float | None = None
        self._last_heard = 0.0       # last time a piece of the user's speech was transcribed
        self._awaiting_audio = False
        live = self.cfg.section("live")
        self.model = live.get("model", "gemini-4-live")
        self.voice = live.get("voice", "Charon")
        self.language_code = live.get("language_code", "") or None
        self.half_duplex = bool(live.get("half_duplex", True))
        self.mic_device = self.cfg.get("voice.input_device") or None
        self.out_device = self.cfg.get("voice.output_device") or None
        key = os.environ.get(live.get("api_key_env", "GEMINI_API_KEY"))
        if not key:
            raise RuntimeError("set GEMINI_API_KEY in .env (create one at aistudio.google.com/apikey)")
        self.client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
        self.resume_handle: str | None = None
        self._user_text: list[str] = []
        self._model_text: list[str] = []
        self._user_t0: float | None = None

    # ---- config -------------------------------------------------------------------

    def _config(self):
        from google.genai import types
        user = self.cfg.get("general.user_name", "sir")
        now = time.strftime("%A %d %B %Y, %H:%M")
        system = PERSONA.format(user=user, now=now) + LIVE_EXTRA.format(
            user=user, camera=CAMERA_NOTE.format(user=user) if self.camera else "") \
            + SCREEN_EXTRA.format(user=user) + WS_PROMPT.format(user=user) \
            + (self.facts.prompt_block(user) if self.facts else "") \
            + (EVENT_PROMPT.format(user=user) if self.record_events else "") \
            + MEDIA_PROMPT.format(user=user) + DISPLAY_PROMPT.format(user=user) + INTERFACE_PROMPT.format(user=user) \
            + ("\n\nCURRENT FILE PERMISSIONS: " + (self.workspace.describe() if self.workspace
               else "file and program tools are switched off right now; they may be switched on later."))
        speech = types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.voice)),
            language_code=self.language_code)
        memory_tool = types.Tool(function_declarations=[types.FunctionDeclaration(
            name="memory_search",
            description=("Search Alfred's long-term memory of past conversations and camera "
                         "observations. Use for any question about the past."),
            parameters=types.Schema(type="OBJECT", properties={
                "query": types.Schema(type="STRING",
                                      description="the question, e.g. 'where did I keep my passport'"),
            }, required=["query"]))] + [
            types.FunctionDeclaration(
                name=name, description=desc,
                parameters=types.Schema(type="OBJECT", properties={
                    k: types.Schema(type=typ, description=d) for k, (typ, d) in props.items()},
                    required=req))
            for name, desc, props, req in CONTROL_TOOLS + WS_TOOLS
            + ([EVENT_TOOL] if self.record_events else []) + MEDIA_TOOLS + DISPLAY_TOOLS + INTERFACE_TOOLS
            + SESSION_TOOLS + FACT_TOOLS])
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=system,
            speech_config=speech,
            tools=[memory_tool],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow()),
            session_resumption=types.SessionResumptionConfig(handle=self.resume_handle),
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_MEDIUM if self.camera else None,
        )

    # ---- tasks --------------------------------------------------------------------

    async def _send_mic(self, session, q: asyncio.Queue):
        from google.genai import types
        while True:
            pcm = await q.get()
            if self.muted:
                continue
            if self.half_duplex and time.time() < self.player.playing_until + 0.4:
                continue  # speakers without headphones: don't let Gemini hear itself
            await session.send_realtime_input(
                audio=types.Blob(data=pcm, mime_type=f"audio/pcm;rate={MIC_RATE}"))

    async def _send_camera(self, session):
        import cv2
        from google.genai import types
        if self.frame_source is not None:
            while True:
                jpg = await asyncio.to_thread(self.frame_source) if self.video_on or self.controller else None
                if jpg:
                    self._last_jpeg = jpg
                    self._source = "screen" if self.controller is not None else "camera"
                    await session.send_realtime_input(
                        video=types.Blob(data=jpg, mime_type="image/jpeg"))
                    if self.record_events:
                        await self._maybe_visual_check(session, jpg)
                    if self.face_fn and time.time() - self._face_t > 3:
                        self._face_t = time.time()
                        await self._people_in_view(jpg)
                await asyncio.sleep(1.0)
        cap = cv2.VideoCapture(int(self.cfg.get("vision.camera_index", 0)), cv2.CAP_MSMF)
        if not cap.isOpened():
            self.out("camera would not open; continuing with voice only")
            return
        try:
            while True:
                ok, frame = await asyncio.to_thread(cap.read)
                if ok:
                    h, w = frame.shape[:2]
                    s = 768 / max(h, w)
                    if s < 1:
                        frame = cv2.resize(frame, (int(w * s), int(h * s)))
                    ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                    if ok:
                        await session.send_realtime_input(
                            video=types.Blob(data=jpg.tobytes(), mime_type="image/jpeg"))
                await asyncio.sleep(1.0)
        finally:
            cap.release()

    async def _maybe_visual_check(self, session, jpg: bytes) -> None:
        """Cheap local gate on the frames Gemini already sees; on a settled new scene, ask the
        same Live model (silently) whether it is worth a diary entry."""
        import cv2

        from ..vision.events import SceneGate, _tiny
        if self._gate is None:
            self._gate = SceneGate(threshold=0.06, settle_frames=3, settle_max=0.04, cooldown_s=20)
            self._gate_started = time.time()
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return
        tiny = _tiny(img)
        fired = self._gate.update(tiny, time.time())
        if fired:
            self._gate.accept(tiny)
        # skip the very first frame, and never interrupt a conversation in progress
        if (not fired or time.time() - self._gate_started < 5 or self._user_text
                or self._model_text or time.time() < self.player.playing_until):
            return
        from google.genai import types
        self._silent_turn = True
        await session.send_client_content(turns=types.Content(role="user", parts=[types.Part(
            text=f"[visual check] The {self._source} view just changed. If this is a noteworthy "
                 "moment, call record_event; otherwise do nothing. Do not speak.")]),
            turn_complete=True)

    def _record_event(self, args: dict) -> str:
        from ..vision.events import save_event
        title = str(args.get("title", "")).strip() or "event"
        ev = save_event(self.alfred.store, self.cfg.data_dir, self._last_jpeg, title,
                        str(args.get("details", "")).strip(), self._source,
                        str(args.get("people", "")).strip(), history=self.history)
        self.events.append(ev)
        if self.event_sink:
            try:
                self.event_sink(ev)
            except Exception:
                pass
        return f"recorded: {title}" + ("" if ev.image else " (no photo available)")

    async def _people_in_view(self, jpg: bytes) -> None:
        """Tell the model (quietly) who has come into view; ask for introductions of strangers."""
        try:
            seen = await asyncio.to_thread(self.face_fn, jpg)
        except Exception:
            return
        now = time.time()
        notes = []
        user = self.cfg.get("general.user_name", "sir")
        for pid, disp, named in seen:
            key = "?" if pid is None else pid
            first_time = key not in self._in_view or now - self._in_view[key] > 120
            self._in_view[key] = now
            if not first_time or key in self._told:
                continue
            self._told.add(key)
            if named:
                notes.append(f"{disp} is in view (face recognised).")
            elif pid is None:
                notes.append("A face that isn't anyone you know is in view. If asked who: name a famous public figure "
                             "only if you clearly recognise them (say how sure you are); otherwise say you don't know them.")
            else:
                notes.append(f"Someone you don't know ({disp}) is in view; when it fits, ask {user} who it is "
                             f"(it may be {user}), then call name_person.")
        if notes:
            await self.note(" ".join(notes))

    def _memory_search(self, query: str) -> str:
        evs = self.alfred.retriever.search(query, top_k=int(self.cfg.get("memory.top_k", 8)))
        facts = self.facts.matching(query, 5) if self.facts else []
        head = ("FACTS: " + " ".join(f["text"] for f in facts) + "\n") if facts else ""
        return head + (format_evidence(evs) or "No matching memories.")

    def _flush_turn(self) -> None:
        said = "".join(self._user_text).strip()
        if said.startswith("[system note]"):
            said = ""          # Alfred's own prompts aren't something Yashwanth said
        reply = "".join(self._model_text).strip()
        if said:
            self.alfred.log(said, "me", self._user_t0, time.time(),
                            lang="kn" if is_kannada(said) else "en")
            self.session_lines.append(f"Yashwanth: {said}")
        if reply:
            self.alfred.log(reply, "alfred", lang="kn" if is_kannada(reply) else "en")
            self.session_lines.append(f"Alfred: {reply}")
        self._user_text.clear()
        self._model_text.clear()
        self._user_t0 = None

    async def _receive(self, session):
        # session.receive() ends after each turn_complete, so keep re-entering it
        while True:
            got_any = False
            async for msg in session.receive():
                got_any = True
                if not await self._handle(session, msg):
                    return  # go_away: outer loop reconnects with the resumption handle
            if not got_any:
                return  # socket closed

    async def _handle(self, session, msg) -> bool:
        from google.genai import types
        if msg.usage_metadata is not None and getattr(self.alfred, "usage", None):
            from ..usage import tokens_from_gemini
            try:
                self.alfred.usage.record(
                    "gemini", self.model,
                    "live_event_check" if self._silent_turn else
                    ("live_screen" if self.controller is not None else
                     ("live_camera" if self.camera else "live_voice")),
                    tokens_from_gemini(msg.usage_metadata),
                    latency_ms=(self.last_latency or 0) * 1000 or None,
                    request="".join(self._user_text), response="".join(self._model_text),
                    meta={"voice": self.voice})
            except Exception:
                pass
        if True:
            if msg.session_resumption_update and msg.session_resumption_update.new_handle:
                self.resume_handle = msg.session_resumption_update.new_handle
            if msg.go_away is not None:
                self.out("(reconnecting...)")
                return False
            if msg.tool_call:
                responses = []
                for fc in msg.tool_call.function_calls:
                    args = dict(fc.args or {})
                    if fc.name == "memory_search":
                        q = args.get("query", "")
                        self.out(f"  [memory_search: {q}]")
                        self.on_event("tool", q)
                        result = await asyncio.to_thread(self._memory_search, q)
                    elif fc.name in DISPLAY_TOOL_NAMES:
                        result = await asyncio.to_thread(call_display_tool, self.display, fc.name, args)
                        self.on_event("tool", f"🖥 {result[:120]}")
                    elif fc.name in INTERFACE_TOOL_NAMES:
                        result = await asyncio.to_thread(call_interface_tool, self.board, fc.name, args)
                        self.on_event("tool", f"board: {result[:120]}")
                    elif fc.name in MEDIA_TOOL_NAMES:
                        if self.media is None:
                            result = "The camera isn't available in this session."
                        else:
                            result = await asyncio.to_thread(getattr(self.media, fc.name), **args)
                        self.on_event("tool", f"📷 {result}")
                    elif fc.name in FACT_TOOL_NAMES:
                        result = self._fact_tool(fc.name, args)
                        self.on_event("tool", f"📝 {result}")
                    elif fc.name in SESSION_TOOL_NAMES:
                        result = await asyncio.to_thread(self._session_tool, fc.name, args)
                        self.on_event("tool", f"⚙ {result}")
                    elif fc.name == "record_event":
                        result = await asyncio.to_thread(self._record_event, args)
                        self.on_event("tool", f"📸 diary: {args.get('title', '')}")
                    elif fc.name in WS_TOOL_NAMES:
                        self.on_event("tool", f"{fc.name} {args.get('path') or args.get('command') or ''}")
                        result = await call_tool(self.workspace, fc.name, args)
                    elif fc.name in ("click", "type_text", "press_keys", "scroll"):
                        if self.controller is None:
                            result = "No screen is shared. Ask to share a window or the screen first."
                        else:
                            try:
                                result = await asyncio.to_thread(getattr(self.controller, fc.name),
                                                                 **args)
                            except Exception as e:  # includes pyautogui's corner fail-safe
                                result = f"action failed: {e}"
                        self.on_event("action", f"{fc.name}: {result}")
                    else:
                        result = f"unknown tool {fc.name}"
                    self._remember_action(fc.name, args, result)
                    self._log_tool(fc.name, args, result)
                    self._tool_turn = True
                    if fc.name == "remember_fact":
                        self._fact_saved = True
                    responses.append(types.FunctionResponse(id=fc.id, name=fc.name,
                                                            response={"result": result}))
                await session.send_tool_response(function_responses=responses)
            sc = msg.server_content
            if sc is None:
                return True
            if sc.input_transcription and sc.input_transcription.text:
                if self._user_t0 is None:
                    self._user_t0 = time.time()
                self._user_text.append(sc.input_transcription.text)
                self._last_heard = time.time()
                self._last_activity = time.time()
                self._awaiting_audio = True
            if sc.output_transcription and sc.output_transcription.text and not self._silent_turn:
                self._model_text.append(sc.output_transcription.text)
            if sc.model_turn:
                for part in sc.model_turn.parts or []:
                    if part.inline_data and part.inline_data.data:
                        if self._silent_turn:
                            continue  # a background visual check: never speak for it
                        if not self._prompted():
                            self._unprompted = True
                            continue  # nobody spoke to Alfred (music, TV, noise): stay quiet
                        if self._awaiting_audio and self._last_heard:
                            self.last_latency = time.time() - self._last_heard
                            self.on_event("latency", self.last_latency)
                        self._awaiting_audio = False
                        self.player.add(part.inline_data.data)
                        self._last_activity = self.player.playing_until
            if sc.interrupted:
                self.player.clear()
            if (sc.turn_complete or sc.interrupted) and self._unprompted and not self._user_text:
                self._unprompted = False
                self._tool_turn = False
                self._model_text.clear()
                self._log_tool("(suppressed)", "", "reply with nobody speaking to Alfred was not played")
                return True
            if (sc.turn_complete or sc.interrupted) and self._silent_turn:
                self._silent_turn = False
                if not self._user_text:
                    self._model_text.clear()
                    return True
            if sc.turn_complete or sc.interrupted:
                said = "".join(self._user_text).strip()
                reply = "".join(self._model_text).strip()
                if said and said != getattr(self, "_typed", None) and not said.startswith("[system note]"):
                    self.out(f"you> {said}")
                    self.on_event("user", said)
                self._typed = None
                if reply:
                    self.out(f"alfred> {reply}{' (interrupted)' if sc.interrupted else ''}")
                    self.on_event("alfred", reply + (" (interrupted)" if sc.interrupted else ""))
                if reply and NOTED_RE.search(reply) and not self._fact_saved and self.facts is not None:
                    asyncio.ensure_future(self._make_it_stick(said, reply))   # it claimed a save it didn't do
                if said and self.facts is not None:
                    asyncio.ensure_future(self._share_facts(said))
                self._fact_saved = False
                if reply:   # a turn that only ran a tool: its answer comes in the next turn
                    self._tool_turn = False
                self._unprompted = False
                self._flush_turn()
        return True

    def _prompted(self) -> bool:
        """Was Alfred spoken to (or did a tool/typed message start this turn)?"""
        return bool(self._user_text) or self._tool_turn or time.time() - self._last_heard < 15

    async def _make_it_stick(self, said: str, reply: str) -> None:
        """Alfred said it noted/will remember something but saved nothing: have it save now."""
        from google.genai import types
        if self.session is None:
            return
        self._silent_turn = True
        await self.session.send_client_content(turns=types.Content(role="user", parts=[types.Part(
            text=f"[system note] You said you saved or would remember something, but remember_fact wasn't called. "
                 f"Call it now for what {self.cfg.get('general.user_name', 'sir')} said: \"{said[-300:]}\" "
                 "(kind instruction if it's about how you should behave). Do not speak.")]),
            turn_complete=True)

    async def _share_facts(self, said: str) -> None:
        """Quietly give the model the saved facts relevant to what was just said (not the newest N)."""
        try:
            hits = await asyncio.to_thread(self.facts.matching, said, 3)
        except Exception:
            return
        new = [f for f in hits if f["kind"] != "instruction" and f["id"] not in self._facts_shared]
        if new:
            self._facts_shared.update(f["id"] for f in new)
            await self.note("Saved facts that may be relevant: " + " ".join(f["text"] for f in new))
    def _log_tool(self, name: str, args, result) -> None:
        try:
            self.alfred.store.log_tool(name, str(args), str(result))
        except Exception:
            pass

    async def note(self, text: str) -> None:
        """Tell the model something without it being a user turn (e.g. 'now seeing the screen')."""
        from google.genai import types
        if self.session is not None:
            await self.session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=f"[system note] {text}")]),
                turn_complete=False)

    QUIET_TOOLS = {"memory_search", "record_event", "display_scroll", "media_control",
                   "list_folder", "read_file", "search_files", "scroll", "click", "press_keys"}

    def _remember_action(self, name: str, args: dict, result) -> None:
        """What Alfred did becomes a memory ('showed 204554.jpg for "my father"')."""
        if name in self.QUIET_TOOLS:
            return
        try:
            asked = "".join(self._user_text).strip()[-160:]
            brief = ", ".join(f"{k}={str(v)[:60]}" for k, v in args.items())
            self.alfred.store.add_action(
                name, f"{name}({brief}) -> {str(result)[:240]}" + (f" | asked: {asked}" if asked else ""))
            self.session_actions.append(f"{name}: {str(result)[:100]}")
        except Exception:
            pass

    def summarize_session(self) -> str | None:
        """One short searchable line for the whole conversation (Flash-Lite, ~1 call)."""
        lines = self.session_lines[-80:]
        if len(lines) < 2:
            return None
        try:
            from google.genai import types
            text = "\n".join(lines) + ("\nActions: " + "; ".join(self.session_actions[-20:]) if self.session_actions else "")
            r = self.client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=["Summarise this conversation between Yashwanth and his assistant Alfred in one or "
                          "two plain sentences for a memory index: topics, requests, what Alfred showed or "
                          "did, names, decisions. No preamble.\n\n" + text],
                config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=120))
            s = (r.text or "").strip()
            if s:
                when = time.strftime("%d %b %Y %H:%M", time.localtime(self._session_start))
                self.alfred.store.add_action("session_summary", f"Conversation on {when}: {s}",
                                             ts=self._session_start)
                return s
        except Exception:
            return None
        return None

    def _fact_tool(self, name: str, args: dict) -> str:
        if self.facts is None:
            return "Facts memory isn't available."
        if name == "remember_fact":
            text, kind = str(args.get("fact", "")).strip(), str(args.get("kind", "fact")).strip().lower() or "fact"
            if kind == "instruction":
                return self.facts.add_instruction(text, self.cfg.get("general.user_name", "Yashwanth"))
            self.facts.add(text, kind)
            return f"Saved: {text}"
        n = self.facts.forget(str(args.get("contains", "")))
        return f"Forgot {n} fact(s)." if n else "No saved fact matched."

    def _camera_control(self, want: bool) -> str:
        """Turn the camera on or off, but only when the user just asked. The live model sometimes fires an on/off
        pair by itself (greetings, "open interface": 30 times in two days), which flipped the camera for no reason."""
        now = time.time()
        if now - self._last_heard > 30:
            return "Ignored: nobody asked for the camera to change just now."
        last = getattr(self, "_cam_call", None)                     # (when, wanted, state before that call)
        if last and now - last[0] < 6 and last[1] != want:
            self._cam_call = None
            self.video_on = last[2]                                  # conflicting pair: put it back as it was
            self.on_event("camera", self.video_on)
            return "Ignored: I got camera on and off together, so I left the camera as it was. Ask which one is wanted."
        self._cam_call = (now, want, self.video_on)
        self.video_on = want
        self.on_event("camera", self.video_on)
        return "Camera on." if self.video_on else "Camera off; voice only now."

    def _session_tool(self, name: str, args: dict) -> str:
        if name == "end_conversation":
            self._closing = True
            return "Ending the conversation after this reply."
        if name == "camera_control":
            return self._camera_control(bool(args.get("on", True)))
        if name == "label_photo":
            return self._label_photo(str(args.get("name", "")), str(args.get("note", "")))
        if name == "name_person":
            return self._name_person(str(args.get("name", "")), str(args.get("who", "")))
        return f"unknown tool {name}"

    def _name_person(self, name: str, who: str) -> str:
        people = getattr(self, "people", None)
        if people is None or not name.strip():
            return "I can't save names right now."
        pid = None
        m = re.search(r"(\d+)", who or "")
        if m:
            pid = int(m.group(1))
        else:   # the most recently seen unnamed person, or a face seen too briefly to have an entry yet
            unnamed = {p["id"] for p in people.list() if not p["name"]}
            recent = sorted((t, i) for i, t in self._in_view.items() if i in unnamed)
            pid = recent[-1][1] if recent else None
            if pid is None and hasattr(people, "adopt_stranger"):
                pid = people.adopt_stranger()
        if pid is None:
            return "I don't see anyone new to name."
        keep = people.rename(pid, name.strip())
        self._told.discard(pid)
        return f"Nice to meet you, {name.strip()}. I'll recognise them next time (person {keep})."

    def _label_photo(self, name: str, note: str) -> str:
        if not note:
            return "What should I note about it?"
        f = self.display.find_file(name) if self.display else None
        if f is None:
            return f"I couldn't find a picture matching {name!r}."
        store = self.alfred.store
        rel = None
        try:
            rel = f.resolve().relative_to(Path(self.cfg.data_dir).resolve()).as_posix()
        except ValueError:
            pass
        fid = None
        if rel:
            row = store.conn.execute("SELECT id FROM frame WHERE image_ref = ?", (rel,)).fetchone()
            fid = row[0] if row else store.add_frame(rel, ts=f.stat().st_mtime, caption=f"photo: {note}")
            if row:
                with store._lock, store.conn:
                    store.conn.execute("UPDATE frame SET caption = COALESCE(caption, '') || ' | ' || ? WHERE id = ?",
                                       (note, fid))
        store.add_observation("photo_note", f"{note} (file: {f})", ts=f.stat().st_mtime, frame_id=fid)
        return f"Noted: {f.name} shows {note}."

    async def _idle_watch(self) -> None:
        """End the session after `idle_close_s` of quiet (no speech either way), or on request."""
        while True:
            await asyncio.sleep(1.0)
            now = time.time()
            if self._closing and now > self.player.playing_until + 0.5:
                return
            if (self.idle_close_s and now - max(self._last_activity, self.player.playing_until)
                    > self.idle_close_s and not self._user_text):
                self._closing = True
                return

    async def send_text(self, text: str) -> None:
        """Type to Alfred during a live session; it answers out loud."""
        from google.genai import types
        self._last_activity = time.time()
        if self.session is None:
            raise RuntimeError("live session is not connected")
        self._user_text.append(text)
        self._typed = text
        self._last_heard = time.time()
        self._awaiting_audio = True
        await self.session.send_client_content(
            turns=types.Content(role="user", parts=[types.Part(text=text)]), turn_complete=True)

    # ---- main ---------------------------------------------------------------------

    async def run(self):
        import sounddevice as sd
        loop = asyncio.get_running_loop()
        mic_q: asyncio.Queue = asyncio.Queue(maxsize=200)

        def on_mic(indata, frames, time_info, status):
            data = bytes(indata)
            loop.call_soon_threadsafe(lambda: mic_q.full() or mic_q.put_nowait(data))

        self.player = _Player(self.out_device)
        mic = sd.RawInputStream(samplerate=MIC_RATE, channels=1, dtype="int16",
                                device=self.mic_device, callback=on_mic,
                                blocksize=int(MIC_RATE * CHUNK_MS / 1000))
        mic.start()
        self.out(f"Live with {self.model} (voice {self.voice}){' + camera' if self.camera else ''}. "
                 "Just talk. Ctrl+C to stop.")
        failures = 0
        try:
            while True:
                started = time.time()
                tasks: list[asyncio.Task] = []
                try:
                    async with self.client.aio.live.connect(model=self.model,
                                                            config=self._config()) as session:
                        self.session = session
                        self.on_event("status", "connected")
                        tasks = [asyncio.create_task(self._send_mic(session, mic_q)),
                                 asyncio.create_task(self._receive(session)),
                                 asyncio.create_task(self._idle_watch())]
                        if self.camera:
                            tasks.append(asyncio.create_task(self._send_camera(session)))
                        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                        for t in done:
                            if t.exception():
                                raise t.exception()
                except (asyncio.CancelledError, KeyboardInterrupt):
                    raise
                except Exception as e:
                    # dropped sockets happen (network blips, server restarts); reconnect, and
                    # give up only after repeated quick failures
                    failures = 0 if time.time() - started > 30 else failures + 1
                    if failures >= 5:
                        raise RuntimeError(f"Gemini Live keeps disconnecting: {e}") from e
                    self.out(f"(connection dropped: {e}; reconnecting)")
                    self.on_event("status", "reconnecting...")
                    await asyncio.sleep(min(1 + failures, 5))
                finally:
                    self.session = None
                    for t in tasks:
                        t.cancel()
                    if tasks:
                        await asyncio.gather(*tasks, return_exceptions=True)
                self._flush_turn()
                if self._closing:
                    self.on_event("status", "went to sleep")
                    break
        finally:
            self.session = None
            self.on_event("status", "stopped")
            self._flush_turn()
            mic.stop()
            mic.close()
            self.player.close()
