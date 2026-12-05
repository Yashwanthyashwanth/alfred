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
| News feed, web pages, YouTube | Google News RSS, sites you open | When you ask | — |

Never sent: `.env` files or other secrets (blocked in code), face embeddings, the database itself.
The wake word, scene analysis, faces, camera history and local voice are fully local.

On Gemini's free tier, Google may use what Alfred sends to improve its products (Yashwanth accepted
this on 2026-12-05). Moving to the paid tier stops that.
