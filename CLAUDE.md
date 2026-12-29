# CLAUDE.md — MARSBAR / BioSim

## What this repo is

A fork of `scottbell/biosim` (NASA JSC Advanced Life Support simulator, Java 21, REST on
`localhost:8009`) plus **MARSBAR**, Ambrosia Space's entry to NASA's Deep Space Food
Challenge "Mars to Table".

Two languages, one repo:

- **Java** (`src/`, `test/`, `configuration/`) — upstream BioSim. Owns the ECLSS mass
  ledger, crop growth, crew metabolism. **Treat as read-only** (see Non-goals).
- **Python** (`MARSBAR/`) — everything BioSim lacks: bioreactor stoichiometry,
  macro/micronutrient accounting, crew labor hours, nitrogen ledger, control logic,
  mass/carbon/N closure verification, reporting.

Deadline: **14 Aug 2026**. Team of 2 + AI. Maintainability over features.

## Authoritative documents — read before writing code

| Doc | Location | What it is |
|---|---|---|
| Build spec | `../PROMPT_build_marsbar_biosim.md` | **The spec.** Structure, standards, build order, per-component requirements. Follow it. |
| **Build status** | [`MARSBAR/docs/BUILD_STATUS.txt`](MARSBAR/docs/BUILD_STATUS.txt) | **Read this first, every session.** Step-by-step (1–7) status against the build spec's gates, verified against the repo, not commit-message claims. Update it as soon as a step's state changes. |
| Review + integration plan | `../BioSim_Review_and_Integration_Plan.md` | Why the spec says what it says. Read when a decision seems arbitrary. |
| Project plan | `../README.md` | Challenge deliverables, scoring, schedule. |
| BioSim config reference | `doc/` | Upstream's own configuration documentation. |

`[REFINE]` in the build spec means **unresolved — raise it with Mario, do not pick a
value.** Silently choosing a number for a `[REFINE]` item is the single worst failure
mode here, because it produces a plausible result that nobody knows is fabricated.

## Commands

```bash
# Java — build (no maven wrapper; needs Java 21 + Maven on PATH)
mvn clean package
mvn test

# Run the server (port 8009; BIOSIM_PORT / BIOSIM_HOST / BIOSIM_WRITE_TICKS)
bin/start-biosim-server

# Or with Open MCT visualisation on :9091
docker compose up

# Python (from MARSBAR/)
pytest                      # unit tests; integration marker excluded by default
pytest -m integration       # needs a live server on :8009
mypy --strict marsbar_biosim
ruff check . && black --check .
```

Validate any generated config against `etc/schema/BiosimInitSchema.xsd` **before**
POSTing it.

## Model routing

Main session on **Fable or Opus**. The split: **the main session decides what a number
is; a subagent types it in.** Judgment calls stay on the top tier because every guardrail
below fails silently.

**Stays in the main session:** any `[REFINE]`; whether a constant can be sourced at all;
reactor stoichiometry, the N ledger, macro/micro accounting, every closure check; unit
reconciliation; reading the Java tree to establish what BioSim does; config architecture
under Guardrails 5, 6 and 12; choosing a tolerance and writing its justification. In
short, anything where being wrong looks like being right.

**Delegate to `general-purpose` with `model: sonnet`:** mechanical code once the
interface is settled (typed wrappers, frozen dataclasses, annotations, refactors); tests
written *after* the tolerance is fixed upstream; `data/*.yaml` entries where value, units
**and** citation are all in the prompt; test/lint/type runs reporting only failures; grep
sweeps reporting locations, not conclusions.

### Spend rule

A spawn re-derives context from cold, so it only pays when it saves more context than it
costs. Delegate **verbose output** (full `pytest`/`mvn` runs, wide sweeps) and **bulk
mechanical edits**. Do small work inline — one grep, one file read, a two-line fix — even
though the lists above nominally cover it.

Batch it: one delegation for a whole file or a whole YAML block, not one per function.
Give the subagent the constants and file paths it needs so it doesn't re-explore. Don't
re-read a file already in context, and save the full `/check` gate for natural stopping
points rather than running it after each edit.

### Hard rule

A subagent that hits a `[REFINE]`, an unsourced constant, or a genuine ambiguity **stops
and returns the question** — no picked value, no "reasonable default." State this in
every delegation prompt. If a task can't be specified tightly enough for that rule to be
checkable, it was never a Sonnet task.

### Mechanics

- Explore and Plan **skip CLAUDE.md** (nothing else does), so restate the relevant
  guardrail in the prompt or use `general-purpose`.
- Leave `CLAUDE_CODE_SUBAGENT_MODEL` unset or the routing above is a silent no-op.
- Subagents run in the background by default; ask for foreground when the result blocks
  the next step.
- Non-goals apply inside a subagent too: the Java tree stays read-only.

## Layout rule

All MARSBAR code lives under **one top-level `MARSBAR/` directory**. Nothing goes into
`src/`, `test/`, or existing `configuration/` subdirectories.

```
biosim_ASMC/
  src/  test/  configuration/  etc/  doc/   <- upstream Java, do not touch
  MARSBAR/
    pyproject.toml
    marsbar_biosim/        <- the package (structure per build spec §4)
    data/                  <- YAML constants, every one with a source
    tests/
    docs/
```

Two reasons this matters:

1. The Java tests already live in `test/`. A Python `tests/` at repo root would be
   permanently confusing.
2. Upstream is still active. Confining MARSBAR to one directory means a future merge
   from `scottbell/biosim` can only ever conflict on `.gitignore` and `README.md`.

## Guardrails — things that fail silently

Verified against the code in this fork. They do not announce themselves; they produce
numbers that look fine and are wrong. **Evidence, line numbers, and live-server
confirmations: [`MARSBAR/docs/guardrails.md`](MARSBAR/docs/guardrails.md).** Read the
entry there before overriding a rule or when one seems to block something reasonable.

1. **`tickLength` stays 1.**
2. **`MissionClock` owns every time conversion.**
3. **Nutrition is calories only.**
4. **Bioreactors are Injectors, never new Java classes.**
5. **No API to add a module after `/start`.**
6. **Resource contention is winner-take-all in random order.**
7. **`Store.add()` silently discards overflow.**
8. **Nitrogen is unmodelable in BioSim.**
9. **Crew O₂ demand is cubic in activity intensity.**
10. **`IATCS` and `Pyrolizer` are stubs; `FoodProcessor` consumes no crew time.**
11. **Every MARSBAR config must set `startPaused="true"`.**
12. **`moduleName` is unique per document, and child elements are order-sensitive.**
13. **BioSim silently accepts an invalid config and ignores XML it doesn't understand.**
14. **`CRS` is power-driven and is a one-way carbon sink.**
15. **EVA crew used to vanish permanently — the first sanctioned Java change.**
16. **`H2_Store` fails in the opposite direction from `Methane_Store` once crew starve.**
17. **`Injector` could not carry H2 — the second sanctioned Java change.**
18. **An `Injector` moves a resource; it cannot create one — so every reactor *return* is unrepresentable.**
19. **REST cannot set a flow whose endpoint is a `SimEnvironment`.**
20. **`Injector` could not create a resource — the third sanctioned Java change, and the first that is NEW FUNCTIONALITY rather than a missed wiring-up.**
21. **The habitat carbon loop only closes if mineralization CO₂ is counted.**

## Standards

Full list in build spec §5. The ones most often violated:

- **No magic numbers.** Every physical constant lives in `MARSBAR/data/*.yaml` with
  `value`, `units`, and `source`. `source` is a real citation (BVAD table, DOI,
  datasheet) or the literal string `ASSUMPTION` plus a rationale. A constant without a
  source fails CI.
- **Units are typed, not commented.** BioSim mixes mol, L, kg and W freely; unit errors
  are the top failure risk.
- `mypy --strict` passes. Frozen dataclasses over dicts. Raw JSON stops at `client.py`.
- **No slack terms to close a balance.** If it doesn't close, say so and stop.

## Build order

Per spec §8. **Step 4 is the real gate**: MARSBAR config running 12,330 ticks with
reactors off and Injectors declared at zero, ECLSS ledger closing, crew starving
predictably, zero store overflow. Do not proceed past a known imbalance.

## Non-goals

- **No Java changes.** If something appears to require one, stop and raise it. **Three**
  exceptions have been authorised — the EVA roster fix in `BaseCrewPerson`
  (guardrail 15), the `ResourceMover` H2 interface fix (guardrail 17), and the
  opt-in `synthesizesOutputs` attribute (guardrail 20). All were raised first and
  approved before being made, and none is a precedent. The first two were one-line
  omissions in code whose behaviour was already written; **the third is genuinely
  new functionality**, was flagged as such before it was built, and is the only one
  that also changes the XSD.
- No GUI (Open MCT already exists on :9091).
- No thermal modeling.
- No optimisation until a full run is demonstrably too slow.

## Working style

- Plan before multi-file changes. Say which files and why.
- When a physical assumption enters the code, state the source in the same breath.
- If a number can't be sourced, flag it rather than filling it in — see `[REFINE]` above.
- The Java tree is upstream. Read it freely, change nothing.
