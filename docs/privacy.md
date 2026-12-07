# Privacy: what leaves the laptop

Everything Alfred stores stays in `data\` on this laptop. These are the only things sent out, and
how to stop each.

| What | Sent to | When | Turn it off |
| --- | --- | --- | --- |
| Mic audio, camera or shared-screen frames (1/s), typed messages, tool results | Google (Gemini Live) | Only during a Live session | Don't start Live; camera off by voice or switch |
| Text of new memories (for meaning search) | Google (Gemini Embedding 2) | Background, as memories are created | `memory.use_gemini_embeddings = false` |
| A contact sheet of up to 24 candidate pictures | Google (Flash-Lite) | When you ask to find a picture | Don't ask; or label pictures (labelled matches skip the call) |
| Conversation text for a one-line summary | Google (Flash-Lite) | When a Live session ends | — (planned switch) |
| Camera frames for the standalone diary judge | Google (Flash-Lite) | Only if that watcher runs with the Gemini judge | Choose the Qwen3-VL judge |
| Typed chat with the Gemini brain | Google | When you type with that brain selected | Pick `ollama` in Models |
| The description of a model you ask Alfred to make ("a wooden stool"), and nothing else (the script runs here) | Google (Flash-Lite) | When you say "make me a ..." | Don't ask for one |
| What you ask for when searching for a model ("ferrari"), the preview pictures and the model files you pick (your browser also loads the preview pictures from the same sites) | Sketchfab, Poly Haven | Only after you say yes to "look online" | Say no; no token = no Sketchfab downloads |
| Photo-to-3D setup, one time: TripoSR code (GitHub), its 1.6 GB weights (Hugging Face) and a 43 MB cut-out model; your pictures are not uploaded | GitHub, Hugging Face (download only) | First photo-to-3D, once | Don't use it |
| Board code, one time (`git clone` of barehands) | GitHub | First `open interface` | Don't open the interface |
| Hand-tracking and 3D code (MediaPipe, three.js) | Public CDNs (Google, jsDelivr/unpkg) download only; your video is not uploaded | Each time the board page loads | Don't open the interface |
| Frames of the shared board window (1/s) | Google (Gemini Live) | While the board is open and Live runs | Close the board, or stop Live |
| News feed, web pages, YouTube | Google News RSS, sites you open | When you ask | — |

Never sent: screen recordings (they stay in your videos folder), `.env` files or other secrets (blocked in code), face embeddings, the database itself.
The wake word, scene analysis, faces, camera history and local voice are fully local.

On Gemini's free tier, Google may use what Alfred sends to improve its products (Yashwanth accepted
this on 2026-12-05). Moving to the paid tier stops that.
