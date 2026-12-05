# Camera: history, event diary, photos and video

While the camera is on, Alfred keeps a compact visual history, records meaningful moments, and takes
photos and videos when asked.

| Action | Voice | App |
| --- | --- | --- |
| Camera on/off | "Turn off the camera" | Camera card → **On** |
| Take a photo | "Alfred, take a photo" | **Take photo** |
| Record video | "Start recording" / "stop recording" | **Record video** |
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

Settings: `[history]`, `[media]`, `[events]`, `[vision]`.
