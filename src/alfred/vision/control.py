"""One place that ties the camera, its history, photos and recordings together, so Live voice,
typed chat and the app buttons all do the same thing."""

from __future__ import annotations

import threading
import time

from .media import VideoRecorder, photos_dir, screen_frame_source, take_photo, videos_dir

MEDIA_TOOLS = [
    ("take_photo", "Take a photo with the webcam right now (full quality). Use when asked to take "
     "a photo or picture.", {"note": ("STRING", "what the photo is of, if known")}, []),
    ("take_screenshot", "Save a picture of the screen (the board, when it is open) as a file.",
     {"note": ("STRING", "what it shows, if known")}, []),
    ("start_recording", "Start recording a video from the webcam with sound.", {}, []),
    ("stop_recording", "Stop the video recording (camera or screen) and save it.", {}, []),
    ("start_screen_recording", "Start recording the screen, with sound (your voice and what the laptop plays) unless sound is false.",
     {"sound": ("BOOLEAN", "false for a silent recording")}, []),
]
MEDIA_TOOL_NAMES = {n for n, *_ in MEDIA_TOOLS}
MEDIA_PROMPT = ""


class MediaControl:
    def __init__(self, cfg, store, camera, history=None, on_action=lambda text: None):
        self.cfg = cfg
        self.store = store
        self.camera = camera
        self.history = history
        self.on_action = on_action
        self.recorder: VideoRecorder | None = None
        self.screen_recorder: VideoRecorder | None = None
        self.blocked = lambda title: False        # windows never recorded (.env and the user's blocked titles)
        self.board_open = lambda: False           # set by the app: the board holds the webcam while it is open
        self.board_frame = lambda: None           # the board's own view (camera + props), while it is open
        self._screen_timer: threading.Timer | None = None

    def _ensure_camera(self) -> None:
        if not self.camera.running and not self.board_open():        # the board's Chrome has the webcam while it is open
            self.camera.start()

    def _frame(self, wait_s: float = 4.0):
        import time
        self._ensure_camera()
        t = time.time()
        while time.time() - t < wait_s:
            f = self.camera.frame()
            if f is not None:
                return f
            time.sleep(0.05)
        return None

    def take_photo(self, note: str = "") -> str:
        if self.board_open():                                         # Chrome has the webcam: save the board's view instead
            f = self.board_frame()
            note = (note + " (the board's view)").strip()
        else:
            f = self._frame()
        if f is None:
            return "The camera isn't giving a picture (is it in use by another app?)."
        path = take_photo(f, photos_dir(self.cfg), self.store, self.history, note)
        self.on_action(f"photo saved: {path}")
        return f"Photo saved to {path}"

    def take_screenshot(self, note: str = "") -> str:
        """A picture of the whole main screen (the board when it is open), .env windows blacked out."""
        import cv2
        img = screen_frame_source(self.blocked, max_side=3840)()
        if img is None:
            return "I couldn't capture the screen right now."
        out = photos_dir(self.cfg)
        out.mkdir(parents=True, exist_ok=True)
        path = out / time.strftime("alfred-screenshot_%Y-%m-%d_%H-%M-%S.jpg")
        path.write_bytes(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes())
        self.store.add_observation("photo", f"{note + '. ' if note else ''}screenshot saved to {path}")
        self.on_action(f"screenshot saved: {path}")
        return f"Screenshot saved to {path}"
    def start_recording(self) -> str:
        if self.recorder and self.recorder.recording:
            return f"Already recording ({self.recorder.seconds:.0f} s) to {self.recorder.path}"
        self._ensure_camera()
        self.camera.fps = 30
        self.recorder = VideoRecorder(self.camera.frame, videos_dir(self.cfg), fps=30,
                                      mic_device=self.cfg.get("voice.input_device") or None)
        path = self.recorder.start()
        self.store.add_observation("video", f"started recording {path}")
        self.on_action(f"recording started: {path}")
        return f"Recording started; it will be saved to {path}"

    def stop_recording(self) -> str:
        """Stops whatever is recording: the camera, the screen, or both."""
        done = []
        if self.recorder and self.recorder.recording:
            secs = self.recorder.seconds
            path = self.recorder.stop()
            self.camera.fps = 15
            self.store.add_observation("video", f"recorded {secs:.0f} s video: {path}")
            self.on_action(f"recording saved: {path} ({secs:.0f} s)")
            done.append(f"Saved a {secs:.0f}-second video to {path}")
        if self.screen_recorder and self.screen_recorder.recording:
            done.append(self._stop_screen())
        return " ".join(done) or "Nothing is being recorded."

    # ---- the screen ----------------------------------------------------------------------------

    def start_screen_recording(self, sound: bool | None = None) -> str:
        if self.screen_recorder and self.screen_recorder.recording:
            return f"Already recording the screen ({self.screen_recorder.seconds:.0f} s) to {self.screen_recorder.path}"
        audio = bool(self.cfg.get("media.screen_audio", True)) if sound is None else bool(sound)
        system = audio and bool(self.cfg.get("media.screen_system_audio", True))
        self.screen_recorder = VideoRecorder(
            screen_frame_source(self.blocked), videos_dir(self.cfg), fps=float(self.cfg.get("media.screen_fps", 15)),
            mic_device=self.cfg.get("voice.input_device") or None, with_audio=audio, prefix="alfred-screen",
            system_audio=system)
        path = self.screen_recorder.start()
        limit = float(self.cfg.get("media.screen_max_minutes", 60))
        self._screen_timer = threading.Timer(limit * 60, self._auto_stop_screen)
        self._screen_timer.daemon = True
        self._screen_timer.start()
        self.store.add_observation("video", f"started screen recording {path}")
        self.on_action(f"screen recording started: {path}")
        cap = getattr(self.screen_recorder, "audio", None)
        sound_note = f"with {cap.mode}" if cap is not None and (cap.has_mic or cap.has_system) else "without sound"
        if audio and cap is not None and system and not cap.has_system:
            sound_note += " (I couldn't capture the laptop's own sound)"
        return (f"Recording the screen to {path}, {sound_note}. It stops by itself after "
                f"{limit:.0f} minutes; say stop the recording to finish.")

    def _auto_stop_screen(self) -> None:
        if self.screen_recorder and self.screen_recorder.recording:
            self.on_action(self._stop_screen() + " (time limit reached)")

    def _stop_screen(self) -> str:
        if self._screen_timer is not None:
            self._screen_timer.cancel()
            self._screen_timer = None
        rec = self.screen_recorder
        secs = rec.seconds
        path = rec.stop()
        self.store.add_observation("video", f"recorded {secs:.0f} s screen recording: {path}")
        self.on_action(f"screen recording saved: {path} ({secs:.0f} s)")
        return f"Saved a {secs:.0f}-second screen recording to {path}"

    def stop_all(self) -> None:
        """Finish any recording properly (app shutdown), so the MP4 is playable."""
        self.stop_recording()
