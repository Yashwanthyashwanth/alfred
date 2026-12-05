# Alfred

Alfred is a personal butler for Yashwanth's Windows laptop: you talk to it (English or Kannada), it
talks back, sees through the webcam or a shared screen, remembers everything it saw, heard and did,
and can show things, open files, run programs and control the laptop when allowed.

It runs as a desktop app. Voice uses Gemini Live; vision, faces, wake word and memory search run
locally on the GPU/CPU; everything is stored on this laptop in `data\`.

## Everyday use

| You want to | Do this |
| --- | --- |
| Open Alfred | `alfred` in PowerShell (updates itself from GitHub first) |
| Talk to it | Say **"Alfred"**, or press **Start Live voice** in the app |
| Type to it | The box in the Talk tab (Gemini chat brain has tools) |
| Make it go quiet | "That's all" / "go to sleep", or press Stop |
| Back up its memory now | `alfred backup` (a snapshot is also taken automatically once a day) |
| See memory/search status | `alfred memory` |
| See usage and cost | The **Usage & cost** tab, or `alfred usage` |

Other commands: `alfred chat` (text only, no app), `alfred live --camera` (voice in the terminal),
`alfred voice` (fully local voice), `alfred devices`, `alfred stats`, `alfred brains`.

## Install (Windows 11)

The laptop is already set up. To set up a new machine:

1. Install Git, [uv](https://docs.astral.sh/uv/), an NVIDIA driver (570+ for RTX 50-series) and
   [Ollama](https://ollama.com/download) (optional, for local chat).
2. `git clone https://github.com/Yashwanthyashwanth/alfred.git` and `cd alfred`.
3. Python 3.12 env with the CUDA build of PyTorch **first**, then Alfred:
   ```powershell
   uv venv --python 3.12 .venv
   uv pip install --python .venv\Scripts\python.exe "torch==2.11.0+cu128" torchvision --index-url https://download.pytorch.org/whl/cu128
   uv pip install --python .venv\Scripts\python.exe -e ".[voice,vision,dev,kannada,gemini,app,analysis]" tzdata
   copy config.example.toml config.toml
   copy .env.example .env      # add GEMINI_API_KEY (from aistudio.google.com/apikey)
   ```
4. Install the launcher so `alfred` works from anywhere (see `docs/architecture.md`, "Launcher").

Model files (YOLO-World, face models, CLIP, Whisper, embeddings) download on first use.

## Documentation

- [Architecture](docs/architecture.md): how the pieces fit, threads, where data lives
- [Features](docs/features/): one page per feature
- [Configuration](docs/configuration.md): every `config.toml` key
- [Data](docs/data.md): database tables, folders, backups, deleting things
- [Models and costs](docs/models-and-costs.md) · [Privacy](docs/privacy.md) · [Testing](docs/testing.md)
- [Decisions](docs/decisions/) · [Changelog](CHANGELOG.md) · Rules for Claude sessions: [CLAUDE.md](CLAUDE.md)
