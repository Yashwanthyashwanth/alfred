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
