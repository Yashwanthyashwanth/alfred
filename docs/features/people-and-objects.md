# What Alfred notices: objects, activities, people, picture search

Every second while the camera is on, Alfred notes objects, what you're doing and who is there, on the
local GPU, and writes to memory only when something appears or leaves.

| Action | Voice | App |
| --- | --- | --- |
| Turn analysis or faces off | — | What Alfred notices → switches |
| Name a person | "This is Ravi" (Alfred asks when it sees someone new) | Type a name, save |
| Merge two groups | Name them the same | Same |
| Forget a person | — | 🗑 (deletes faces, crops, memories; scrubs captions) |
| Find a picture | "Show me my father's photo" | — |
| Label a picture | "204554.jpg is me and my father" | Facts card |

Models (about 0.4 GB VRAM together, ~120 ms per look): YOLO-World open-vocabulary objects (keys,
wallet, passport, cup, phone…), CLIP ViT-B/32 zero-shot activity tags, OpenCV YuNet + SFace faces
(cosine ≥ 0.363 = same person). Debounce: seen in 2 of 3 looks = appeared; missing 5 looks = gone;
refreshed every 10 minutes while present.

People: new faces become "unknown person N" until named. During Live, faces on the camera or a shared
video call are recognised; Alfred is told who is in view and asks for an introduction for strangers.

Picture search (`vision/image_index.py`, `picker.py`): every picture in Alfred's folders and shared
folders gets a CLIP embedding and face ids. A request narrows to ~24 candidates (labels and facts
first, then named faces, then CLIP similarity), laid out as one numbered contact sheet for a single
Gemini Flash-Lite call. Confident → one picture; unsure → the top 4 and "I'm guessing".
