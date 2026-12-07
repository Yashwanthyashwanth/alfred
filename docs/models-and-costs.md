# Models and costs

Prices from Google AI Studio's pricing page, December 2026; all Gemini use is currently on the free
tier ($0 billed; free-tier data may be used to improve Google's products). The Usage & cost tab and
`alfred usage` show real calls from the `model_call` table.

| Job | Model | Where | Free-tier limit | Paid price | Fallback |
| --- | --- | --- | --- | --- | --- |
| Live voice, camera, screen, board, tools | `gemini-4-live` | Cloud | 65K tokens/min, no daily cap | $3/$12 per 1M audio in/out | Reconnect; none |
| Typed chat with tools, picture picking, summaries, diary judge, writing Blender scripts for "make me a ..." (1-2 calls per model) | `gemini-3.5-flash-lite` | Cloud | 15 req/min, 500/day | $0.30 in / $2.50 out per 1M | `gemini-3.5-flash` |
| (avoid) | `gemini-3.8-flash` | Cloud | 5 req/min, 20/day | $0.75 / $3.75 per 1M | — |
| Memory meaning search | `gemini-embedding-2` (768) | Cloud | Not published; rate-limited | $0.20 per 1M text tokens | `e5-small` local |
| Memory meaning search | `intfloat/multilingual-e5-small` | GPU | — | free | — |
| Objects | YOLO-World `yolov8s-worldv2` | GPU | — | free | — |
| Activity tags, picture index | CLIP ViT-B/32 | GPU | — | free | — |
| Faces | OpenCV YuNet + SFace | CPU | — | free | — |
| Photo to 3D model (built, off until tested) | TripoSR + `rembg` silueta | GPU (about 6 GB), own process | - | free | - |
| Wake word | faster-whisper `tiny` | CPU | — | free | — |
| Local speech to text | faster-whisper `large-v3-turbo`, `BuzzASR/kannada` | GPU | — | free | CPU |
| Local voice | Kokoro, Indic Parler-TTS | CPU / GPU | — | free | — |
| Local chat, captions | Ollama `qwen3:4b`, `qwen3-vl:4b-instruct` | GPU | — | free | — |

Rules: tests use only `gemini-4-live` and `gemini-3.5-flash-lite`. Every cloud call goes through the
usage log, has a timeout and a fallback, and names its model in config.
