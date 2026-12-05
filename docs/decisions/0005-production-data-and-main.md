# 0005: Real data is production; changes go straight to main with checks

Date: 2026-12-06 · Status: accepted

Context: Yashwanth tests Alfred live every day and the data it collects is the long-term asset for
improving it. It exists only on one laptop; test runs once leaked rows into it.

Decision: treat `data\` as production. Tests use `ALFRED_DATA_DIR`; real-data deletions need his
explicit yes; migrations are additive and preceded by `alfred backup`; a consistent snapshot is taken
daily (7 days, capped at 5 GB / 10% of free disk). For now, changes go straight to `main` (the
launcher auto-updates) once `pytest` and `ruff` pass in CI.

Consequences: fast iteration with guard rails. Open: an off-laptop backup for the media folders,
which may reach 100–200 GB; moving to PRs once more than one person works on Alfred.
