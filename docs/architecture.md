# Architecture

Alfred is one Python process (the desktop app) plus a few helper processes, all on the laptop. Cloud
services are used for live voice and some vision/text calls; everything stored stays in `data\`.

```
                 ┌────────────────────────── Alfred app (NiceGUI, native window) ──────────────────────────┐
 mic ──► wake word (VAD + Whisper tiny, CPU) ──► Live session (Gemini Live: voice in/out, tools) ◄──► display window
 webcam ─► CameraFeed ─► frame history (AVIF) │                     │            (pywebview process)
                     ├─► scene analyzer (YOLO-World, CLIP, faces, GPU)│
                     └─► event diary (Live tool or standalone judge)  ├─► tools: memory_search, files & programs,
 shared screen ─► ScreenShare (mss) ─► Live frames + mouse/keyboard   │   photos/video, display, facts, people
                 └──────────────────────────────┬────────────────────┴───────────────────────────────────────┘
                                                ▼
                         data\memory.db (SQLite, WAL) + data\history, events, faces, thumbs, backups
                         ▲ semantic indexer (Gemini Embedding 2 + local e5) · image index (CLIP) · daily snapshot
```

## Components

| Component | Code | What it does |
| --- | --- | --- |
| Launcher | `%USERPROFILE%\.alfred\alfred.ps1` (+ `bin\alfred.cmd` on PATH) | `git` fast-forward from `main`, `uv pip install` when `pyproject.toml` changes, starts Ollama, runs `python -m alfred` from the repo |
| App | `app/main.py` + panels (`*_panel.py`, `usage_tab.py`) | The window: camera, diary, people, screen, files, laptop, network, Talk/Models/Usage tabs. `AppState` holds the shared services |
| Live | `live/gemini.py` | Gemini Live session: mic (16 kHz) and frames up, 24 kHz voice down, tool calls, usage logging, event checks, idle close |
| Wake word | `live/wake.py` | Always-on VAD; short phrases checked by Whisper tiny (CPU) for "Alfred" |
| Memory | `memory/store.py`, `retrieval.py`, `semantic.py`, `facts.py`, `backup.py` | Event log (utterances, frames, observations, actions), BM25 + model-tagged vectors + RRF search, facts, snapshots |
| Vision | `vision/history.py`, `analysis.py`, `events.py`, `image_index.py`, `picker.py`, `media.py`, `control.py` | Frame history, objects/activity/faces, event diary, picture search, photos and video |
| Display | `display/window.py`, `client.py`, `system.py` | Separate window for photos, news, web, YouTube; volume and brightness |
| Interface | `interface/board.py` | Downloads and runs barehands (hand-tracked 3D board) as a separate program; opens it full screen, shares its window with Live, drives it by voice |
| Tools | `tools/workspace.py`, `agent.py`, `app/screen.py` | Files & programs in shared folders, typed chat with tools, screen sharing and control |
| Brains | `brain/` | Text chat providers (Ollama, Gemini, OpenAI, Groq, Claude) with fallback |
| Local voice | `speech/` | `alfred voice`: Whisper + Kokoro/Indic Parler, fully local |
| Usage | `usage.py` | Every model call: tokens, latency, estimated cost, plan |

## Threads in the app

Camera feed (15–30 fps) · frame history (1/s) · scene analyzer (1/s) · wake listener (VAD + ASR) ·
memory indexer (every 15 s) · image indexer (every 2 min) · daily snapshot (once at start) ·
Live tasks on the asyncio loop. The local vision models are one shared, locked instance (`AppState.models()`).

## Data

See [data.md](data.md). The repo root is the working directory, so relative paths in `config.toml`
resolve against it; `ALFRED_DATA_DIR` overrides the data folder (used for tests).
