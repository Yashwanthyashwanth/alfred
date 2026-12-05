# Working on Alfred

Alfred is Yashwanth's personal assistant: a Windows desktop app (NiceGUI) with Gemini Live voice,
local GPU vision, and a long-term memory in SQLite. It runs on one laptop (RTX 5050 8 GB, 16 GB RAM)
and updates itself from `main` every time `alfred` starts. Read `docs/architecture.md` first.

## Non-negotiable rules

1. **The real data is production.** `data\` (memory.db + media) exists only on Yashwanth's laptop and
   is irreplaceable. Never write test data into it. Never run DELETE/UPDATE/DROP on it outside the
   app's normal behaviour without his explicit yes in chat. Before any schema or data migration, run
   `alfred backup --tag before-<change>`. Migrations are additive (`CREATE ... IF NOT EXISTS`, new
   columns with defaults); never rewrite or drop existing tables.
2. **Tests and experiments never touch real data.** Unit tests use `tmp_path`. Any script that builds
   `Alfred`, `AppState` or `MemoryStore` runs with `ALFRED_DATA_DIR` pointing at a test copy. Never
   click in or restart Yashwanth's running app; use a second instance on port 8767 with `show=False`.
3. **Docs ship with the code.** A change is not done until every doc it affects is updated in the same
   commit (see the table in `docs/README.md`). Every new config key goes in `docs/configuration.md`.
   Every new cloud call goes in `docs/privacy.md` and `docs/models-and-costs.md`. Add a line to
   `CHANGELOG.md` for anything user-visible. If no doc needs changing, say why in the commit body.
4. **Mind the free quotas.** Live tests: `gemini-4-live` only. Text/vision tests: `gemini-3.5-flash-lite`.
   Never `gemini-3.8-flash` (20 requests/day). Cap any cloud test run at about 20 calls.
5. **Secrets stay secret.** API keys live only in `.env`. Alfred never reads, shows, types or sends
   `.env` files or other secret stores; keep the blocklists and their tests intact.
6. **Keep prompts lean.** Tool descriptions are one short sentence; system prompt additions must earn
   their tokens. Retrieve facts and memories instead of pasting them in.

## How to work

- Changes currently go straight to `main` (Yashwanth tests live), but only with `pytest` and `ruff`
  green. Commit format: `type(scope): summary` (`feat`, `fix`, `docs`, `chore`, `test`, `refactor`),
  body = why + `Docs: <files>` (or `Docs: none needed, because ...`).
- Run `pytest -q` and `ruff check src tests` before committing. Bugs get a failing test first.
- PyTorch must stay the CUDA 12.8 build (`2.11.0+cu128`). Install new packages with a `--dry-run`
  first and refuse any plan that swaps torch for a CPU build or upgrades `transformers` past 4.46
  (Indic Parler-TTS and BuzzASR need it).
- Windows details: the launcher is `%USERPROFILE%\.alfred\alfred.ps1`; Python is the repo-local
  `.python\` (uv's AppData copy is invisible outside the Claude app sandbox); write files as UTF-8,
  LF line endings.
- Talk to Yashwanth in plain words: outcome first, what was tested, what wasn't.

## Map

| Area | Code | Doc |
| --- | --- | --- |
| Desktop app | `src/alfred/app/` | `docs/features/app.md` |
| Live voice, wake word | `src/alfred/live/` | `docs/features/live-voice.md`, `docs/features/wake-word.md` |
| Memory, facts, search | `src/alfred/memory/` | `docs/features/memory.md`, `docs/data.md` |
| Camera, history, analysis, photos | `src/alfred/vision/` | `docs/features/camera.md`, `docs/features/people-and-objects.md` |
| Display window, volume | `src/alfred/display/` | `docs/features/display-window.md` |
| Files & programs, screen control | `src/alfred/tools/`, `src/alfred/app/screen.py` | `docs/features/files-and-screen.md` |
| Local voice pipeline | `src/alfred/speech/` | `docs/features/local-voice.md` |
| Usage and costs | `src/alfred/usage.py` | `docs/models-and-costs.md` |
