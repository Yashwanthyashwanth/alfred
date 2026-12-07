# Testing

Every change ships with tests that run without camera, mic, GPU, internet or real data. Real data is
never a fixture.

| Layer | How | Where | Rules |
| --- | --- | --- | --- |
| Unit | `pytest -q` | CI on every push, and locally | `tmp_path` stores, fake models/embedders; no network |
| Local models | scripts under `ALFRED_DATA_DIR` | Laptop | Point `ALFRED_DATA_DIR` at a copy, never `data\` |
| Cloud | scripts under `ALFRED_DATA_DIR` | Laptop, on demand | `gemini-4-live` / `gemini-3.5-flash-lite` only; ≤ 20 calls |
| Manual | checklist in each feature page | Laptop | Use a second app on port 8767 (`show=False`), never the running window |

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\ruff.exe check src tests
$env:ALFRED_DATA_DIR = "$env:TEMP\alfred-test-data"   # before any script that builds Alfred
```

Make a test copy of real data (read-only use): `alfred backup --tag test-copy`, then copy that
snapshot to `$env:TEMP\alfred-test-data\memory.db`.

Bugs get a failing test first. Safety rules (secrets, approvals, local-only features) keep explicit
tests: `test_workspace.py`, `test_screen_rules.py`, `test_backup.py`.

**Startup check.** `tests/test_app_state.py` builds the real `AppState` (what `alfred` does first), so a wrong argument
in one constructor call fails in CI, not on the laptop. Before pushing a change to `app/main.py` or to anything it
constructs, also start a throwaway copy: a temp folder as the working directory holding a `config.toml` with
`[wake] enabled = false` and a `models` junction, `ALFRED_DATA_DIR` pointing inside it, then
`main(native=False, port=8767, show=False)` from a small script, request `http://127.0.0.1:8767/` (that builds the whole
UI), check stderr and the browser console are empty, then stop only that process and delete the folder.

**Browser check of the board page.** The branded page (`alfred-stage.html`) can be tested without your webcam: start
barehands from a scratch folder (`Board.install`, `write_config`, `write_page`, `_start_server` on port 8795), launch Chrome
with `--headless=new --use-fake-device-for-media-stream --use-fake-ui-for-media-stream --remote-debugging-port=9333` and a
throwaway profile, drive it over the DevTools websocket (`websockets.sync.client`), post cards with `/cmd`, read positions
with `getBoundingClientRect`, click with `Input.dispatchMouseEvent`, and read `/state`. Stop only that Chrome and delete
the folder afterwards. Don't use the app's Browser pane for the board page: it would ask for your real webcam.

**Replaying a real conversation.** When a log shows Alfred going wrong, replay its tool calls (`call_interface_tool`)
against the real board page in that headless Chrome, with a prop already on the board, and print each answer: this is how
"every new search deletes your prop", "the list stays after a pick" and "the status line is one step behind" were found.

**Fresh-clone check after a push.** `ruff` skips anything `.gitignore` ignores, and so does `git add -A`, so a folder that
is ignored by mistake passes every local check while GitHub never gets it (this happened to `src/alfred/interface/`: the
rule `interface/` also matched it; ignore rules for downloaded folders must start with `/`, and a `.gitignore` pattern
line can't carry a trailing comment). After adding a package or an ignore rule: `git add -n -A` to see what would be added,
`ruff check --no-respect-gitignore src tests scripts`, and after pushing, clone the repository into a scratch folder, put
its `src` first on `PYTHONPATH`, and run `pytest` there.
