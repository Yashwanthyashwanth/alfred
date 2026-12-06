# What Alfred notices: objects, activities, people, picture search

Every second while the camera is on, Alfred notes objects, what you're doing and who is there, on the
local GPU, and writes to memory only when something appears or leaves.

| Action | Voice | App |
| --- | --- | --- |
| Turn analysis or faces off | — | What Alfred notices → switches |
| Name a person | "This is Ravi", "that's me" (Alfred asks when it sees someone new) | Type a name, save |
| Who is this? | "Who is this?" (camera or a photo held up) | — |
| Merge two groups | Name them the same | Same |
| Forget a person | — | 🗑 (deletes faces, crops, memories; scrubs captions) |
| Find a picture | "Show me my father's photo" | — |
| Label a picture | "204554.jpg is me and my father" | Facts card |

Models (about 0.4 GB VRAM together, ~120 ms per look): YOLO-World open-vocabulary objects (keys,
wallet, passport, cup, phone…), CLIP ViT-B/32 zero-shot activity tags, OpenCV YuNet + SFace faces. Debounce: seen in 2 of 3 looks = appeared; missing 5 looks = gone;
refreshed every 10 minutes while present.

People (`vision/analysis.py`, `People`): each face is compared with every stored sample of every
person (nearest sample counts). It is that person only when the similarity is ≥ 0.42 and at least
0.05 ahead of anyone else; 0.30–0.42 or a near tie is "someone I don't recognise" (never a guess). A
face below 0.30 to everyone, seen 3 times within a minute, becomes "unknown person N" until named, so
one blurry frame creates nobody. Blurred faces are skipped. Only clear matches (≥ 0.50) add samples;
near-duplicates (≥ 0.92) are skipped and, past 20, the most redundant sample goes, so a person keeps
varied angles. Live, the scene log and picture search share one copy of these people.

During Live, faces on the camera or a shared video call are checked every 3 s. Alfred is told who is
in view, asks who a new person is (it may be you), and for a face that matches nobody it may name a
famous public figure only if Gemini clearly recognises them, saying how sure it is; otherwise it says
it doesn't know them. Picture search never picks a private person (a friend or relative) by looks:
with no named face or label for them it says it doesn't know what they look like yet.

Picture search (`vision/image_index.py`, `picker.py`): every picture in Alfred's folders and shared
folders gets a CLIP embedding and face ids. A request narrows to ~24 candidates (labels and facts
first, then named faces, then CLIP similarity), laid out as one numbered contact sheet for a single
Gemini Flash-Lite call. Confident → one picture; unsure → the top 4 and "I'm guessing".
