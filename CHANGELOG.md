# Changelog

Newest first. Every user-visible change gets a line here in the same commit.

## 2026-12-06

| Change | Area |
| --- | --- |
| Screenshots, screen recordings and screen sharing no longer get a black band when a `.env` (or blocked-title) window is open but hidden behind others; only the part of such a window that really shows is blacked out | Screen, camera |
| Board: Alfred decides for itself. It can read what is on the board and which search options it remembers (the end of every board answer), bring earlier options back with previews without searching (`show_options`), remove ONE item (`board remove`) instead of clearing everything, and "none of these" keeps the results; forced steps became options; the prompt states principles | Interface |
| Sketchfab models with old-style materials (a plain white Earth) are converted so their textures show, including earlier downloads | Interface |
| Fixes from the logs: no more phantom camera on/off (30 unprompted pairs in two days); no Chrome warning bar; a photo while the board is open saves the board's view; `take_screenshot`; Gemini busy is retried, falls back to a second model and no longer blames Blender; Alfred asks before searching online; it no longer invents gestures | Live, interface |
| Board option cards: laid out in a clean column, pick by pinch-tap, mouse click or number, "None of these" dismisses | Interface |
| Photo to 3D with TripoSR: "make a 3D model from this picture" on your GPU (about 15 s, 2.5 GB); tried on a barrel, a vase and a photo with a background | Interface |
| Option cards: a preview picture on each; all cleared after a pick; a new search no longer deletes your own prop | Interface |
| "Open interface": the hand-tracked 3D board (barehands) opens full screen, Alfred minimises, sees it and puts props and cards on it by voice; ring shows Alfred's state | Interface |
| Make 3D models on request: Gemini writes a Blender script, Blender builds it headless (about 6 s), the .glb opens on the board; checked scripts only | Interface |
| Free 3D props online: Alfred asks, searches Sketchfab and Poly Haven, shows 4 options with licence on the board, downloads your pick (credits recorded) | Interface |
| The board shows "Alfred" instead of "barehands by jaredrhod" on its loading screen and window title (licence notices stay in the source) | Interface |
| Screen recording by voice: "record the screen" / "stop the recording" saves an MP4 in the videos folder and says where; it records your mic and the laptop's own sound (Alfred's voice, YouTube) unless you say "without sound" | Camera, media |
| Sample props for the board (engine, rocket, hologram tower), generated into an empty props folder | Interface |
| One camera switch: the Camera card's On switch is the only control (the separate "Let Alfred see" toggle is gone); "turn the camera on" by voice now really starts the webcam | App, Live |
| Standing instructions: always followed, conflicts asked about, budget meter with a warning at 75%; Alfred decides itself what to save (no trigger phrases); relevant facts are sent per turn instead of the newest 20; false "I saved it" claims caught | Memory, Live |
| People recognition: confident only when a face clearly matches someone known, otherwise "I don't recognise them"; famous people named only when Gemini is sure; no junk "unknown person" entries; picture search won't guess a friend by looks; answers after a slow memory search no longer muted | Vision, Live |
| Fixes from the 1:03 session: different picture on "show the other one", file numbers open the file, no replies to music/noise, "noted" claims actually saved, display window closable without screen sharing, every tool call logged (`tool_log`) | Live, display |
| Dev process: `CLAUDE.md`, full docs set, CI (tests, lint, docs and config checks, secret scan), pre-commit, PR template, LF line endings | Process |
| Daily consistent snapshot of `memory.db` (7 days, capped at 5 GB / 10% free disk) and `alfred backup` | Data safety |
| `ALFRED_DATA_DIR` points Alfred at a separate data folder for tests | Data safety |
| Meaning search with vectors tagged by model (Gemini Embedding 2 + local e5), actions remembered, session summaries, facts by meaning, `alfred memory` | Memory |

## 2026-12-05

| Change | Area |
| --- | --- |
| Corrections saved as facts; look-and-reason picture search (contact sheet + Flash-Lite); misheard file names matched; people in Live recognised and introduced | Memory, vision |
| Wake word "Alfred", start at login, end conversation / camera off by voice, label photos | Live |
| Display window fixes: specific files, bring to front, scroll, click links, half-screen sizes | Display |
| Scene analysis: objects, activities and faces on the GPU; People card with name, merge and forget | Vision |
| Presentation window: photos, news, web, YouTube; volume and brightness | Display |
| Folder permissions picked up by Live immediately; Alfred can read its own photos | Files |
| Default Gemini text model switched to 3.5 Flash-Lite | Models |
| Camera history (AVIF), photos to Pictures\alfred-photos, video recording with sound | Camera |
| Event diary fixes (no overlapping watchers, local judge unloaded); Live keeps the diary itself | Camera |
| Files & programs with approvals and `.env` protection; screen handover with optional control | Tools |
| Usage & cost tracking per model call | Usage |
| Desktop app; Gemini Live voice with camera; reconnects and half-duplex | App, Live |
| Kannada speech routed to a Kannada-trained Whisper | Local voice |
| One-command install with an auto-updating `alfred` launcher | Setup |
| Proof of concept: switchable brain, event-log memory, voice loop, camera keyframes | Core |
