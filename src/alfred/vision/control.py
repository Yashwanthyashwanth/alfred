"""One place that ties the camera, its history, photos and recordings together, so Live voice,
typed chat and the app buttons all do the same thing."""

from __future__ import annotations

from .media import VideoRecorder, photos_dir, take_photo, videos_dir

MEDIA_TOOLS = [
    ("take_photo", "Take a photo with the webcam right now (full quality). Use when asked to take "
     "a photo or picture.", {"note": ("STRING", "what the photo is of, if known")}, []),
    ("start_recording", "Start recording a video from the webcam with sound.", {}, []),
    ("stop_recording", "Stop the video recording and save it.", {}, []),
]
MEDIA_TOOL_NAMES = {n for n, *_ in MEDIA_TOOLS}
MEDIA_PROMPT = """

You can take photos (take_photo) and record videos (start_recording / stop_recording) with the \
webcam when {user} asks. Photos go to {user}'s Pictures\\alfred-photos folder and your memory; \
videos go to Videos\\alfred-video-recording. Confirm briefly where it was saved."""


class MediaControl:
    def __init__(self, cfg, store, camera, history=None, on_action=lambda text: None):
        self.cfg = cfg
        self.store = store
        self.camera = camera
        self.history = history
        self.on_action = on_action
        self.recorder: VideoRecorder | None = None

    def _ensure_camera(self) -> None:
        if not self.camera.running:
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
        f = self._frame()
        if f is None:
            return "The camera isn't giving a picture (is it in use by another app?)."
        path = take_photo(f, photos_dir(self.cfg), self.store, self.history, note)
        self.on_action(f"photo saved: {path}")
        return f"Photo saved to {path}"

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
        if not self.recorder or not self.recorder.recording:
            return "Nothing is being recorded."
        secs = self.recorder.seconds
        path = self.recorder.stop()
        self.camera.fps = 15
        self.store.add_observation("video", f"recorded {secs:.0f} s video: {path}")
        self.on_action(f"recording saved: {path} ({secs:.0f} s)")
        return f"Saved a {secs:.0f}-second video to {path}"
