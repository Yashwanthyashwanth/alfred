## What

## Why

## How tested
- [ ] `pytest -q` and `ruff check src tests` pass
- [ ] Anything touching real data or models was run with `ALFRED_DATA_DIR` (never `data\`)
- [ ] Manual checks (from the feature's doc page):

## Docs updated
<!-- list files, or "none needed, because ..." -->

## Privacy and cost impact
<!-- new data sent to a cloud service? new model calls? quota impact? -->

## Data safety
- [ ] No destructive change to `memory.db`; any migration is additive and preceded by `alfred backup`
