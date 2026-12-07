# Camera: history, event diary, photos and video

While the camera is on, Alfred keeps a compact visual history, records meaningful moments, and takes
photos and videos when asked.

| Action | Voice | App |
| --- | --- | --- |
| Camera on/off | "Turn off the camera" | Camera card → **On** |
| Take a photo | "Alfred, take a photo" (while the interface board is open: a picture of the board, since Chrome has the webcam) | **Take photo** |
| Screenshot | "Take a screenshot" (saved with the photos as `alfred-screenshot_*.jpg`; `.env` windows blacked out) | - |
| Record video | "Start recording" / "stop recording" | **Record video** |
| Record the screen | "Record the screen" / "stop the recording"; "record the screen without sound" | - (voice only) |
| Show photos | "Show me my father's photo" | — (see [display window](display-window.md)) |

**Camera history** (`vision/history.py`): one frame a second is compared on a 64×36 copy with the last
kept frame. Repeats are dropped in memory (never written). Kept: a new settled scene, one per 30 s of
ongoing activity, one per 10 minutes when still, and any frame an event or photo asks for. Stored at
full resolution as AVIF quality 85 (~30–50 KB, PSNR ~47 dB) in `data\history\<date>\`.

**Event diary**: during Live, Gemini records noteworthy moments itself (`record_event`), and a local
scene gate asks it silently when the view changes. With Live off, a standalone watcher can judge
changes with Gemini Flash-Lite or local Qwen3-VL. Each event links to a full-quality history frame
plus a 320 px preview in `data\thumbs\`.

**Photos**: full-resolution JPEG q95 in `Pictures\alfred-photos` (OneDrive-synced on this laptop) plus
an AVIF copy and a note in memory. **Videos**: H.264 MP4 with mic audio (bundled ffmpeg) in
`Videos\alfred-video-recording`; only a one-line note goes to memory.

**Screen recording**: "record the screen" records the whole main screen (not the webcam, so it works while the
interface board is open) at 15 frames a second as H.264 MP4 in the same videos folder, named
`alfred-screen_<date>_<time>.mp4`. "Stop the recording" finishes and saves it, and Alfred says where the file is
(it stops whatever is recording, camera or screen, or both). It has sound by default: your microphone plus
whatever the laptop plays (Alfred's own voice, YouTube...), taken from the default output with WASAPI loopback
(`pyaudiowpatch`), placed by the clock so silent stretches stay silent. Say "without sound" for a silent one, or
set `media.screen_audio` / `media.screen_system_audio`. If the laptop's sound can't be captured, Alfred says so and
records the mic only. With laptop speakers your mic also hears Alfred, so its voice can sound slightly doubled; headphones
avoid that. It stops by itself after `media.screen_max_minutes` (60), and is finished properly if Alfred is closed. A window
showing a .env file or one of your blocked titles is blacked out in the recording, the same rule as screen
sharing. Roughly 1-5 Mbit/s (about 0.5-2 GB an hour), depending on how much moves. Nothing is sent anywhere.

Settings: `[history]`, `[media]`, `[events]`, `[vision]`.
