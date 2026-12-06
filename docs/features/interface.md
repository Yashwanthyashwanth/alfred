# Interface: the hand-controlled 3D board

"Alfred, open interface" minimises Alfred and opens a full-screen board where your webcam shows you
with 3D props and glass cards floating over it. You move them with your bare hands; Alfred puts
things on the board and sees it. It is [barehands](https://github.com/jaredrhod/barehands)
(Jared Rhodenizer, AGPL-3.0) run as a separate program next to Alfred.

| Action | Voice | App |
| --- | --- | --- |
| Open the board | "Open interface" | Typed chat works too |
| Close it, bring Alfred back | "Close interface" | Typed chat works too (closing the Chrome window by hand leaves Alfred minimised and the share on) |
| Put a prop up | "Show the engine model" (case, spaces and `_` don't matter) | — |
| List props | "What props do I have?" | — |
| Add a card | "Put a card up: title PLAN, step one…" | — |
| Part a model / put it back | "Explode it" / "assemble it" | Drag two fingers on an empty pinch |
| Clear / re-centre | "Clear the board" / "reset" | Clap (palms together) |
| What is on it | "What's on the board?" | — |
| Find a prop online | "Look online for a ferrari" (after it asks), then "download number two" | — |
| Make a prop | "Make me a toy robot" | — |

Gestures (done by barehands, on your laptop at about 30 frames a second): quick pinch opens or closes,
pinch-drag moves, hold still while carrying to rotate in 3D, two hands scale, flick to throw. The
board's own **Getting Started → The Gestures** note teaches the rest.

How it works: `interface/board.py` downloads barehands into `interface\` on first use (about 2 s,
git-ignored, pinned to `interface.ref`), writes its config (name Alfred, port, your props folder),
starts its small local server and opens a copy of `stage.html` with Alfred's name instead of barehands' on the loading
screen (the original and its licence stay untouched), in its own Chrome window (a separate profile, full
screen, camera allowed automatically because it is our own page). Alfred's webcam capture is stopped
first, since Chrome needs the camera for hand tracking; it comes back when you close the board. The
board window is shared with Live automatically (the Screen handover card shows **sharing: board**), so
Alfred sees your camera with the props on top at 1 frame a second. Seeing is not controlling: mouse
and keyboard control stays off unless you switch it on. The ring on the board shows Alfred's state
(idle, listening, thinking, speaking), driven from Live.

Props: put `.glb` / `.gltf` models and pictures in `Pictures\alfred-props` (or `interface.props_dir`).
Models in a `holo` subfolder render as a blue hologram wireframe. Export from Blender as glTF. An empty props\nfolder gets three generated samples the first time you open the board (no download, no licence):\n`sample_engine` (14 parts, to try `explode`), `sample_rocket` and, as a hologram, `sample_tower`. They are\nnever written into a folder that already has models or pictures.

**Online props.** If a prop isn't in your folder, Alfred asks "shall I look online?". On a yes it searches
**Sketchfab** (huge; search is open, downloads need your free API token as `SKETCHFAB_TOKEN` in `.env`, which you
add yourself, never in chat) and **Poly Haven** (CC0, no account), and says the top 4 aloud and, if the board is open,
puts them on it as cards: name, faces, size, licence, author. You pick by saying the number ("download two"); pinching
a card doesn't choose yet. Only that one is downloaded, into `Pictures\alfred-props\downloads\<site>\<model>\`
(a `.glb`, or a `.gltf` with its files), and it opens on the board at once. Next time it is just a prop you have
("show the ferrari"). Models over `interface.max_faces` (150,000) or `interface.max_download_mb` (120) are skipped.
Every download gets a `credit.json` beside it and a line in `props\CREDITS.md` (title, author, licence, link), since
most licences, CC-BY included, ask for credit; some are non-commercial, and the card says which. Downloads are checked
(HTTPS only, Poly Haven's checksums, no files that aren't model files, nothing outside the folder). Not built yet:
Poly Pizza (needs its own key and I couldn't verify its API) and making models on your GPU.
**Making models.** If nothing online fits, Alfred offers to make one: "make me a toy robot", "a wooden stool with a
drawer". Gemini Flash-Lite writes a Blender Python script from your description (one call, a second only if the first
script fails), Alfred checks the script, and Blender runs it headless (no window, about 3 s) and exports a `.glb` to
`Pictures\alfred-props\generated\<name>\` beside the script (`model.py`) and a `credit.json`. It is rescaled to about 1 m,
centred and put on the ground, made of separate named parts (so "explode it" has parts to part), and opens on the board
at once. Tried for real with "a toy robot", "a small wooden table with a drawer" and "a rocket ship with fins": each
took 6-7 s and worked first time. It is toy-like: simple shapes, flat colours; good for furniture, vehicles, robots and
tools, not for organic or detailed things. The script is model-written code, so before it runs it must pass a check
(only `bpy`, `bmesh`, `mathutils`, `math`, `random`; nothing that opens files, the network, processes or Blender's
settings) and it runs in a separate Blender process with a 120 s limit in a temporary folder. The check is a filter, not a
sandbox; it is aimed at mistakes and the obvious tricks, which suits a script written for your own request. Needs
Blender (the Store app, a normal install or PATH; `interface.blender_path` if it is elsewhere). Picture-to-3D on the GPU
(TripoSR) is not built; this needs no big download.
Settings: `[interface]` in [configuration](../configuration.md). Limits: needs Google Chrome, an
internet connection the first time (the hand-tracking and 3D code load from public CDNs), and a webcam
only one program can use at a time, so Alfred's own camera is off while the board is open. Alfred
sees the board at 1 frame a second, so fast flicks blur even though your hands are tracked at full
speed. Privacy: [privacy](../privacy.md). Why separate: [decision 0006](../decisions/0006-board-runs-separately.md).

Manual check: say "open interface", allow nothing (the camera is auto-allowed), pinch the sample note
orb, say "show the engine model", ask "what do you see?", then "close interface" and check the Camera
card is back on.
