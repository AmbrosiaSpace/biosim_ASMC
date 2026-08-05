---
description: Check which build-order gate we're at and whether it actually passes
allowed-tools: Bash(pytest:*), Bash(ls:*), Bash(grep:*), Bash(rg:*), Bash(find:*), Read, Grep, Glob
---

The MARSBAR build order and its gates are defined in `../PROMPT_build_marsbar_biosim.md`
§8. Read it first.

Then, against the current state of `marsbar/`:

1. Identify the highest build step whose deliverable actually exists.
2. Evaluate that step's gate criteria honestly against the code and tests — not against
   what the commit messages claim.
3. State plainly: **PASS** or **FAIL**, and if FAIL, exactly what is missing.

Be strict about these in particular:

- **Step 1** — property tests pass and no bare `24` exists outside `clock.py`.
- **Step 4 is the real gate.** 12,330 ticks, reactors off, every Injector declared at
  zero flow, ECLSS ledger closes, crew starves predictably, **zero store overflow**.
  A known imbalance here is a stop, not a warning.

Do not mark a gate as passed on partial evidence. If you cannot verify a criterion
without running a live simulation, say so and name the command that would verify it.

$ARGUMENTS
