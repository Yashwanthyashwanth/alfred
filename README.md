# Alfred

A local-first personal butler: it listens (Kannada and English), talks back, watches through
the webcam, remembers what it saw and heard, and thinks with a brain you can switch at runtime
between a local model (Ollama), OpenAI, and Claude.

This is the **proof of concept**. It follows the architecture doc, but each layer is the
simplest version that works end to end, so it can be run, measured and then upgraded piece
by piece. See [What's in the POC](#whats-in-the-poc) for exactly what is and isn't built yet.

## Quick start (Windows 11)

Tested target: RTX 5050 Laptop (8 GB), Ryzen 9, 16 GB RAM. Use native Windows, not WSL
(webcam and mic access from WSL is painful).

### 1. Prerequisites

1. **Python 3.12** (64-bit) from [python.org](https://www.python.org/downloads/windows/).
   Tick "Add python.exe to PATH". 3.11 and 3.13 also work.
2. **Git** from [git-scm.com](https://git-scm.com/download/win).
3. **Ollama for Windows** from [ollama.com/download](https://ollama.com/download). After it
   installs, it runs in the tray and serves `http://localhost:11434`. Then, in a terminal:

   ```powershell
   ollama pull qwen3:4b                 # the local brain (~2.5 GB)
   ollama pull qwen3-vl:4b-instruct     # vision captioner for camera frames (~3.3 GB)
   ```
4. A recent **NVIDIA driver** (Game Ready or Studio, 570 or newer for RTX 50-series).

### 2. Install Alfred

```powershell
git clone https://github.com/Yashwanthyashwanth/alfred.git
cd alfred
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
python -m pip install --upgrade pip
pip install -e ".[voice,vision]"
copy config.example.toml config.toml
copy .env.example .env
```

### 3. Try the text loop first (no mic, no GPU)

```powershell
alfred brains        # shows which brains are ready; * marks the active one
alfred chat          # talk to Alfred by typing; the default brain is local Ollama
```

In chat, try:

```
you> Alfred, remember that my passport is in the blue drawer.
you> where is my passport?
you> use openai          # switch brain (needs OPENAI_API_KEY in .env)
you> use the local brain # back to Ollama
you> /recall passport    # see what memory retrieval found, without calling a brain
```

### 4. Voice

Download the Kokoro English voice files (about 340 MB) into `models\`:

```powershell
mkdir models
curl.exe -L -o models\kokoro-v1.0.onnx https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
curl.exe -L -o models\voices-v1.0.bin  https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
```

Then:

```powershell
alfred devices       # optional: find your mic/speaker if the default is wrong
alfred voice         # say "Alfred, what time is it?"
alfred voice --camera   # same, plus webcam keyframes into memory
```

The first run downloads Whisper large-v3-turbo (~1.6 GB). In `wake` mode (the default),
Alfred answers only when you say "Alfred" (or ಆಲ್ಫ್ರೆಡ್), but everything you say is stored in
memory. Set `voice.mode = "always"` to answer everything. **Use headphones** for now: the POC
mutes the mic while Alfred speaks, but there is no echo cancellation or barge-in yet.

**GPU for speech to text.** faster-whisper tries CUDA first and falls back to CPU on its own
(the startup line says `STT on cuda` or `STT on cpu`). For CUDA on Windows it needs cuBLAS
and cuDNN 9 for CUDA 12: the simplest route is to download the
[Purfview whisper-standalone-win CUDA 12 libraries](https://github.com/Purfview/whisper-standalone-win/releases/tag/libs)
and put the DLLs in a folder on your `PATH` (or next to `python.exe` in `.venv\Scripts`).
CTranslate2 support for RTX 50-series (sm_120) is new; if CUDA fails, CPU int8 on the
Ryzen 9 is usable for short utterances, or set `voice.stt_model = "small"` for speed.

### 5. Kannada voice (optional, heavier)

English replies use Kokoro on the CPU. Kannada replies use
[Indic Parler-TTS](https://huggingface.co/ai4bharat/indic-parler-tts), which needs PyTorch.
RTX 50-series GPUs need a PyTorch build for **CUDA 12.8 or newer**:

```powershell
pip install torch --index-url https://download.pytorch.org/whl/cu128
pip install -e ".[kannada]"
huggingface-cli login     # if the model page asks you to accept its terms, do that first
```

Without it, Kannada replies are printed but not spoken. Speech recognition handles Kannada
either way (Whisper).

### 6. Camera memory

```powershell
alfred capture       # webcam only: keeps a frame when the scene changes, at least every 30 s
alfred caption       # describes stored frames with qwen3-vl in Ollama; run when the GPU is free
alfred recall what was I wearing today
alfred ask what was I wearing this morning?
```

If the camera won't open, check Windows Settings > Privacy & security > Camera > "Let desktop
apps access your camera".

## Brains

| Name | What it is | Needs | Data leaves the laptop? |
|---|---|---|---|
| `ollama` (default) | Qwen3 4B in Ollama | Ollama running | No |
| `openai` | OpenAI API, `gpt-6-luna` | `OPENAI_API_KEY` in `.env`, a few dollars of credit | Yes: the turn's text and retrieved memory snippets |
| `claude` | Anthropic API, `claude-haiku-5-5` | `brain.claude.enabled = true` and `ANTHROPIC_API_KEY`; `pip install -e ".[claude]"` | Yes |
| `groq` | Groq free tier | `GROQ_API_KEY` | Yes |
| `chatgpt-plan` | Experimental: the Codex CLI signed in with a ChatGPT plan | `npm i -g @openai/codex`, `codex login` | Yes; slow (seconds per turn), no streaming |
| `echo` | Offline stub for testing the wiring | nothing | No |

Switch at runtime by saying or typing "use openai", "switch to claude", "use the local
brain", or in chat `/brain openai`. Start with a different brain: `alfred chat --brain openai`.
Change the default in `config.toml` (`brain.default`). `brain.fallback = ["openai"]` makes
Alfred try OpenAI if Ollama errors; it is empty by default so nothing leaves the laptop unless
you choose it. Camera images are never sent to a cloud brain; only text from the local
captioner is.

ChatGPT Go and Claude Pro subscriptions do not include API keys. The OpenAI API is billed
separately (a $5 prepaid credit lasts a long time at `gpt-6-luna` prices).

## Privacy controls

- "Alfred, pause recording" / "resume recording": stops storing new speech and frames.
- "Alfred, forget the last 10 minutes": hard-deletes rows and audio/image files from that window.
- Everything is stored under `data\` on your disk (`memory.db`, `frames\`, `audio\`), which is
  git-ignored. Turn on BitLocker or Device Encryption for the drive.

## What's in the POC

| Layer | Built now | Planned (from the architecture doc) |
|---|---|---|
| Brain | Provider interface; `ollama`, `openai`, `groq` (one OpenAI-compatible adapter), `claude`, `chatgpt-plan`, `echo`; runtime switch by voice/text; fallback chain; Kannada policy | Tool calling (memory_search, look_at_frames), images to cloud brains opt-in |
| Speech to text | faster-whisper large-v3-turbo, language restricted to kn/en, auto CUDA→CPU | IndicConformer (Kannada) + Parakeet (English) router after a bake-off on your voice; diarization |
| Text to speech | Kokoro `bm_george` (English, CPU), Indic Parler `Suresh` (Kannada, GPU), sentence streaming | Barge-in, custom voice |
| Audio capture | WASAPI mic, WebRTC VAD segmentation, Opus clips, half-duplex mute | openWakeWord, WebRTC echo cancellation |
| Vision | OpenCV (Media Foundation) at 2 fps, pixel-difference keyframe gate, face presence, AVIF frames | SigLIP 2 keyframe gate, face ID of you vs visitors, NVENC clip buffer |
| Captions | Qwen3-VL 4B in Ollama, fixed JSON slots → `observation` rows, batch job | GPU slot scheduler, visual re-check at answer time |
| Memory | SQLite event log (episode, utterance, frame, observation, embedding), FTS5 BM25, int8 embeddings, forget/pause | LanceDB, SigLIP image search, semantic graph, nightly consolidation, SQLCipher |
| Retrieval | Rule-based planner (English + Kannada time phrases, slot hints), BM25 + slots + optional dense, temporal join ±2 min, RRF, recency | LLM planner, reranker, eval set of your own questions |

Optional dense search: `pip install -e ".[embeddings]"` and set `memory.embeddings = true`
(multilingual-e5-small, covers Kannada). New items get embedded as they are stored.

## Layout

```
src/alfred/
  cli.py            alfred <command>
  assistant.py      orchestrator: commands, retrieval, brain call, logging
  config.py
  brain/            provider interface + adapters + switch
  memory/           store.py (SQLite event log), planner.py, retrieval.py
  speech/           mic.py (capture + VAD), stt.py (Whisper), tts.py (Kokoro, Indic Parler)
  vision/           camera.py (keyframe gate), caption.py (Qwen3-VL slots)
tests/              pytest, no GPU/mic/network needed
```

## Development

```powershell
pip install -e ".[dev]"
pytest
```
