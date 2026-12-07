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
| Show the earlier options again / hide them | "Show me the list again" / "hide the list" | **None of these** card hides them (they are still remembered) |
| Take one thing off | "Delete this" / "remove the Lamborghini" (the one you are holding, the one named, or the only one) | Clap clears everything |
| Find a prop online | "Look online for a ferrari" (after it asks), then "download number two" | — |
| Make a prop | "Make me a toy robot" | — |
| Make a prop from a picture | "Make a 3D model from mug.jpg" / "from the camera" | — |

Gestures (done by barehands, on your laptop at about 30 frames a second): quick pinch opens or closes,
pinch-drag moves, hold still while carrying to rotate in 3D, two hands scale, flick to throw. The
board's own **Getting Started → The Gestures** note teaches the rest.

How it works: `interface/board.py` downloads barehands into `interface\` on first use (about 2 s,
git-ignored, pinned to `interface.ref`), writes its config (name Alfred, port, your props folder),
starts its small local server and opens a copy of `stage.html` with Alfred's name instead of barehands' on the loading
screen (the original and its licence stay untouched), in its own Chrome window (a separate profile, full
screen). The first time, Chrome asks to use the camera: click Allow once, and it remembers (there is no auto-accept
flag any more, because Chrome puts a warning bar on screen for it). Alfred's webcam capture is stopped
first, since Chrome needs the camera for hand tracking; it comes back when you close the board. The
board window is shared with Live automatically (the Screen handover card shows **sharing: board**), so
Alfred sees your camera with the props on top at 1 frame a second. Seeing is not controlling: mouse
and keyboard control stays off unless you switch it on. The ring on the board shows Alfred's state
(idle, listening, thinking, speaking), driven from Live.

Props: put `.glb` / `.gltf` models and pictures in `Pictures\alfred-props` (or `interface.props_dir`).
Models in a `holo` subfolder render as a blue hologram wireframe. Export from Blender as glTF. An empty props\nfolder gets three generated samples the first time you open the board (no download, no licence):\n`sample_engine` (14 parts, to try `explode`), `sample_rocket` and, as a hologram, `sample_tower`. They are\nnever written into a folder that already has models or pictures.

**How Alfred decides what to do.** There is no fixed script for the board. Alfred gets two things and chooses for itself.
*State it can read:* `board look` (and the end of every board tool's answer) says in one line what is on the board and which
search options are remembered and whether they are showing, e.g. "On the board: sample engine (model). Search options for
'Earth', not on the board (show_options puts them back): 1. Kokeshi earth; ...". That line waits until the page has settled
(a thing that is still fading in or out is not counted), so it never describes the step before. *Small tools it can combine:*
`search_models` (results are remembered; `show` false = just hear them), `show_options` (put the remembered results back with
previews, or hide them, without searching again), `download_model` (`keep_options` to leave the list up; 0 = none of these,
which hides the cards but keeps the results), `board remove` (one item) and `board clear` (everything, described as that),
`make_model`, `photo_to_model`. The prompt states principles instead of steps: read the board before acting on "this", "it" or
"the list"; remove just the thing meant; use `show_options`, not a new search or a text card, to see earlier results; ask
before searching online unless you already asked it to (the one rule that is kept, because your search words leave the
laptop). This came from a real conversation where "show me the list again" had no tool, so Alfred read the list aloud and then
improvised a `clear` (which wiped the Earth you had just downloaded) and a plain text card (no pictures).
**Online props.** If a prop isn't in your folder, Alfred asks "shall I look online?". On a yes it searches
**Sketchfab** (huge; search is open, downloads need your free API token as `SKETCHFAB_TOKEN` in `.env`, which you
add yourself, never in chat) and **Poly Haven** (CC0, no account), and says the top 4 aloud and, if the board is open,
puts them on it as cards: a small preview picture, name, faces, size, licence, author. The cards stand in a clean column on
the right (never on top of each other, and shrunk to fit the screen) with a **None of these** card at the end. The previews
are the sites' own thumbnails (the smallest one at least 200 px wide, saved in a hidden `.options` folder in your props). Pick one by **pinching it (a quick tap)**, **clicking it**
or **saying its number** ("download two"); say "none", tap **None of these**, or just carry on to dismiss them. The
other cards go away when you pick, the chosen one lights up while it downloads, and Alfred is told what you picked; when the
model arrives every option card is cleared and your own props are left alone (a bug once removed your prop whenever a search
started: the board treats a title it can't find as "the last item", so Alfred now only names cards that are on the board, and
the page refuses that fallback for option cards).
(Tested with a real Chrome: layout, mouse click and dismissal; the pinch-tap uses the board's own tap code, patched in
the same way, and is not tested with a real hand.) Alfred always asks "shall I look online?" first; it can't search
until you say yes. Only the picked model is downloaded, into `Pictures\alfred-props\downloads\<site>\<model>\`
(a `.glb`, or a `.gltf` with its files), and it opens on the board at once. Next time it is just a prop you have
("show the ferrari"). Models over `interface.max_faces` (150,000) or `interface.max_download_mb` (120) are skipped.
Every download gets a `credit.json` beside it and a line in `props\CREDITS.md` (title, author, licence, link), since
most licences, CC-BY included, ask for credit; some are non-commercial, and the card says which. Downloads are checked
(HTTPS only, Poly Haven's checksums, no files that aren't model files, nothing outside the folder). Not built:
Poly Pizza (needs its own key and I couldn't verify its API).

**Old-style materials.** Some Sketchfab models use the older "specular-glossiness" material, which the board's three.js
(r160) doesn't read: the texture is in the file but the model is drawn as a plain white ball (a Sketchfab Earth did exactly
that). Alfred rewrites such materials as ordinary metallic-roughness ones when it downloads a model, and once more over
your earlier downloads each time the board opens (only the material description changes; roughness = 1 - glossiness, the
specular part is dropped).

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
Blender (the Store app, a normal install or PATH; `interface.blender_path` if it is elsewhere). If Gemini is busy (503)
Alfred retries, then tries `gemini-3.5-flash`, and only then says so.

**Photo to 3D (TripoSR).** "Make a 3D model from this picture" (a file you name, e.g. `mug.jpg`, or "from the camera" for a
snapshot when the camera is on) turns one picture into one solid, vertex-coloured `.glb` on your GPU with
[TripoSR](https://github.com/VAST-AI-Research/TripoSR) (MIT; Stability AI and Tripo AI), saved in
`Pictures\alfred-props\generated\<name>\` with the picture beside it and a credit line, and shown on the board. Measured on
your RTX 5050: about 15 s, 2.5 GB of GPU memory at the peak (10 s of it loading the model). A picture with a background
gets cut out first (a small 43 MB model, fetched on first use), floating leftovers are dropped, and the result is scaled to
1 m and stood on the ground. Tried for real on a barrel and a vase (clean cut-outs) and on a barrel photographed on a desk:
all three came out recognisable and in colour, and they stand a few degrees off vertical because TripoSR guesses the camera
angle. It is one solid piece, so "explode" doesn't apply (the Blender models come apart). The camera snapshot isn't
available while the board is open, because Chrome has the webcam; give it a picture name then.
Setup: it runs in its own process (`triposr_run.py`) and pauses Alfred's face and object tracking meanwhile. Its code (small)
and weights (1.6 GB, from Hugging Face) are downloaded once into `interface\` (git-ignored) and the first request starts
that download in the background and tells you when it is ready. The packages (`omegaconf`, `trimesh`, `rembg`,
`scikit-image`) are in the `app` extra and leave torch 2.11 and transformers 4.46 alone (checked with a dry run). A stand-in
for `torchmcubes` (no Windows wheel) is built on scikit-image; it must return the axes the way torchmcubes does (z, y, x), or
every model comes out mirrored and on its side: that was the first bug, found with a blob at a known place.
Settings: `[interface]` in [configuration](../configuration.md). Limits: needs Google Chrome, an
internet connection the first time (the hand-tracking and 3D code load from public CDNs), and a webcam
only one program can use at a time, so Alfred's own camera is off while the board is open. Alfred
sees the board at 1 frame a second, so fast flicks blur even though your hands are tracked at full
speed. Privacy: [privacy](../privacy.md). Why separate: [decision 0006](../decisions/0006-board-runs-separately.md).

Manual check: say "open interface" (click Allow if Chrome asks for the camera), pinch the sample note
orb, say "show the engine model", ask "what do you see?", then "close interface" and check the Camera
card is back on.
