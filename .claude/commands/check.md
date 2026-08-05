---
description: Run the full MARSBAR Python quality gate (lint, format, types, tests)
allowed-tools: Bash(ruff:*), Bash(black:*), Bash(mypy:*), Bash(pytest:*), Read, Edit, Grep, Glob
---

Run the full quality gate from `marsbar/`, in this order, and stop at the first failure:

1. `ruff check .`
2. `black --check .`
3. `mypy --strict marsbar_biosim`
4. `pytest` (unit only — the `integration` marker is excluded by default)

Then run these project-specific checks:

5. **No stray time constants.** Grep the package for a bare `24` or `24.66` outside
   `clock.py`. Any hit is a bug: `MissionClock` owns every time conversion.
6. **No unsourced constants.** Every entry in `data/*.yaml` must carry `value`, `units`,
   and `source`. A `source` of `ASSUMPTION` must be followed by a rationale. Report any
   entry missing one.

Report results as a short pass/fail table. For each failure, name the file and line and
say what needs to change — do not fix anything without asking first.
