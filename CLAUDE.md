# CLAUDE.md — MARSBAR / BioSim

> **INACTIVE since December 2026 (Mario).** The 14 Aug 2026 deadline has passed. Do not start or
> continue build steps, and do not update the status file, unless Mario restarts the project.
> Questions about the code or the results are fine. The rest of this file is kept as it was.
> If the project restarts: guardrail 20 replaces 18 and the related part of 4.

## What this repo is

A fork of `scottbell/biosim` (NASA JSC Advanced Life Support simulator, Java 21, REST on
`localhost:8009`) plus **MARSBAR**, Ambrosia Space's entry to NASA's Deep Space Food
Challenge "Mars to Table".

Two languages, one repo:

- **Java** (`src/`, `test/`, `configuration/`) — upstream BioSim. Owns the ECLSS mass
  ledger, crop growth, crew metabolism. **Treat as read-only** (see Non-goals).
- **Python** (`marsbar/`) — everything BioSim lacks: bioreactor stoichiometry,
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

# Python (from marsbar/)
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

All MARSBAR code lives under **one top-level `marsbar/` directory**. Nothing goes into
`src/`, `test/`, or existing `configuration/` subdirectories.

```
biosim_ASMC/
  src/  test/  configuration/  etc/  doc/   <- upstream Java, do not touch
  marsbar/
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

1. **`tickLength` stays 1.** One tick = one Earth hour. `Plant.java` hardcodes `24f`;
   `CrewPerson.java` honours `getTickLength()`. Changing it desyncs crops from crew with
   no error. Sol-time is rate scaling: `dayLength="24.66"`, 12,330 ticks = 500 sols,
   per-sol quantities divided by 24.66 before they reach BioSim.
2. **`MissionClock` owns every time conversion.** No other module contains a literal `24`
   or `24.66`. Grep-enforceable; keep it that way.
3. **Nutrition is calories only.** No protein/fat/carb/micronutrient anywhere in the
   Java, and unrecognised food silently becomes 1000 kcal/kg — watch for that hitting
   reactor output. All macro/micro accounting is Python-side.
4. **Bioreactors are Injectors, never new Java classes.** `Injector` extends a
   `ResourceMover` implementing all 23 producer/consumer interfaces; flow rates are
   writable over REST at runtime. This is what makes "no Java changes" possible.
5. **No API to add a module after `/start`.** Every Injector you might ever need must be
   declared in the initial XML at zero flow. Omitting one means restarting the run.
6. **Resource contention is winner-take-all in random order.** Grow bay and
   photobioreactor need their **own `SimEnvironment`** with CO₂ from a controlled
   Injector — retrofitting means rebuilding the config. Tests assert tolerances, never
   equality; every tolerance gets a justification.
7. **`Store.add()` silently discards overflow.** Monitor every store every tick; nonzero
   overflow in a nominal run means something is oversized and the mass ledger is lying.
   **Exception, Mario's call 2026-08-06:** power stores are not gated by this. Power
   generation is nuclear and deliberately sized with headroom in this project, so power
   overflow isn't evidence of a mass-ledger bug the way O₂/CO₂/water/food overflow would
   be. Every other resource is still fully covered by this guardrail — this is a narrow,
   named carve-out, not a precedent.
8. **Nitrogen is unmodelable in BioSim.** Nothing fixes N₂; urine is lumped into
   `DirtyWaterStore`. The Python N ledger runs alongside and the ConOps must say so.
9. **Crew O₂ demand is cubic in activity intensity.** Naive intensity assignment
   overstates the O₂ loop by ~4× at our EVA cadence. Intensities come from
   `data/crew_calibration.yaml` with BVAD citations — never a hardcoded constant.
10. **`IATCS` and `Pyrolizer` are stubs; `FoodProcessor` consumes no crew time.**
    `Pyrolizer.tick()` is `super.tick()` and nothing else — it can never run, so methane
    cracking does not exist and **declare neither stub** (guardrail 5 assumes the module
    works; a stub reads as modelled behaviour that isn't). Heat is out of scope, by hand
    for the submission; crew time is tracked in `labor.py`. Flag all three in the
    writeup; fake none.
11. **Every MARSBAR config must set `startPaused="true"`.** Otherwise the driver
    free-runs on a background thread and Python races it — a default run advanced ~230
    ticks on its own during nothing but GETs. There is no REST pause/resume endpoint.
    Also: `initialFlowRates` is **not** a t=0 baseline; every REST setter overwrites it
    along with `desiredFlowRates`.
12. **`moduleName` is unique per document, and child elements are order-sensitive.** One
    name registry, not several. Consumer/producer children are `xsd:sequence` (power →
    potableWater → greyWater → dirtyWater → air → H2 → nitrogen → O2 → CO2 → light →
    biomass → food → dryWaste, consumer-then-producer within each) — wrong order fails
    validation with no hint why. Hence a programmatic builder, not templates. Use
    `lxml.etree.XMLSchema` to validate; **`xmllint` is not installed on this machine**
    despite being pre-approved in `.claude/settings.json`.
13. **BioSim silently accepts an invalid config and ignores XML it doesn't understand.**
    The server's own schema validation reports nothing, so `validate_against_schema()`
    before `POST /start` is the only check in the pipeline that does. Unrecognised child
    elements are dropped without a word (`InjectorType`'s `LightConsumer` is a live case
    — never type an element name by hand, use `xml_builder._ELEMENT_ORDER`). A typo'd
    `outputs=` yields a null that surfaces much later as an NPE, so `xml_builder`
    resolves every reference against its registry. OGS and VCCR are **power**-driven —
    power is the throttle `control.py` turns, not the resource setpoint. And gases do not
    move from a store to an atmosphere without an Injector; a `CrewGroup`'s air flow
    rates only name the atmosphere breathed and are correctly `0`.
14. **`CRS` is power-driven and is a one-way carbon sink.** It draws `0.0278 mol CO₂ per
    watt per tick` (and 4× that in H₂) — power is the knob, the CO₂ flow rate is only a
    cap, and a plausible 1,000 W setpoint demands twice the habitat's entire 13.73
    mol/tick carbon flux. Its methane never returns, because `Pyrolizer` is a stub. But
    CRS is also the **only** H₂ sink, so turning it off overflows `H2_Store` by ~tick
    2,950. Sized at 305 W to consume exactly OGS's H₂, which costs **62% of mission
    carbon** — so **the fix is shrinking OGS, not tuning CRS**: every watt biology
    displaces saves carbon as well as power. And pyrolytic carbon would not be yeast
    feedstock even if it existed — yeast needs fermentable organic carbon, not soot,
    though BioSim's undifferentiated `dryWaste` kg would let that "close" perfectly.

15. **EVA crew used to vanish permanently — the first sanctioned Java change.**
    `CrewGroup.attachCrewPerson()` had **no callers**: `startEVA()` detached a crew member
    from their habitat roster and repointed their group pointer without adding them to the
    EVA roster, and `CrewGroup.tick()` only ticks its own roster — so anyone who started an
    EVA was never simulated again. A 15-crew mission ran silently as 11 crew, understating
    O₂, CO₂, water, food and labour by 27% while every store trend still looked plausible.
    Patched in `BaseCrewPerson` (attach on both transitions; resolve the destination group
    before detaching). **A future merge from `scottbell/biosim` will revert this — re-verify
    after every merge**, and report it upstream. There is no batch-consumable path that
    compensates; EVA loads are only charged by ticking the person inside the EVA group.

16. **`H2_Store` fails in the opposite direction from `Methane_Store` once crew starve.**
    Crew starving (the step 4 gate's own "starves predictably" criterion) stops crew CO₂
    production — measured live, it goes flat to zero around tick 9,000. That starves VCCR
    of habitat CO₂ to extract, which empties `CO2_Store`, which stops
    `CRS.gatherH2andCO2()`'s reaction (it needs **both** CO₂ and H₂ positive to react) — so
    CRS keeps "running" but stops sinking H₂ entirely. `OGS.pushGasses()` doesn't care: it
    keeps producing H₂ from power and water alone, unopposed, for the rest of the mission.
    Methane is self-limiting when this happens (the reaction that makes it stops too); H₂
    is the opposite — it accumulates fastest exactly when the reaction stops. `H2_Store`
    therefore has to be sized for the full-mission, zero-CRS-help analytical worst case
    (`h2_store_capacity`), not a measured steady-state rate the way `methane_store_capacity`
    is. Also: `CRS`'s `H2Consumer.actualFlowRates` is a **misleading diagnostic** in the
    common (well-matched, CO₂-available) case — confirmed via raw JSON, it reads ~0 even
    while ~33.9 mol/tick is really flowing through, because `pushWaterAndMethane()` pushes
    the *unreacted excess* back onto the same store and that overwrites the recorded
    "actual" figure with the leftover, not the gross draw. Read the `Methane` producer's
    `actualFlowRates` instead for what CRS is really doing.

17. **`Injector` could not carry H2 — the second sanctioned Java change.**
    `ResourceMover` implemented the entire H2 path — `myH2ConsumerDefinition` and
    `myH2ProducerDefinition`, their construction, malfunction and reset handling,
    public getters, and real transport in `tick()` (`ResourceMover.java:218-220`) —
    while omitting `H2Consumer` and `H2Producer` from its `implements` clause.
    `SimulationInitializer.java:331` then did an unguarded `(H2Consumer) pModule`,
    so **declaring an H2 flow on any Injector failed at `POST /start`** with
    `ClassCastException`, not at runtime and not with a schema error. Only `CRS`
    implemented `H2Consumer`; only `OGS` and the stub `Pyrolizer` implemented
    `H2Producer`. A one-line omission, not a missing feature.
    Fixed by adding both interface names to the `implements` clause (Mario's call,
    2026-08-10). Verified live: with the methanol plant's H2 consumer set to
    20 mol/tick, `H2_Store` accumulation went from +33.925 to +13.925 mol/tick —
    exactly −20.000. Without it Rev E's whole architecture is unrepresentable,
    because the hydrogen redirect from Sabatier to methanol synthesis is what
    eliminates the habitat's carbon vent.
    **A future merge from `scottbell/biosim` will revert this — re-verify after
    every merge**, and report it upstream. `marsbar_spec.py`'s methanol-plant H2
    consumer is what fails first if it regresses.

18. **An `Injector` moves a resource; it cannot create one — so every reactor
    *return* is unrepresentable.** `ResourceMover.getAndPushResources()` is strictly
    per-resource pass-through: for each of the 23 resources it does
    `X_producer.push(X_consumer.gather())`. A consumer with no matching producer
    correctly destroys what it gathered (that is consumption), but **a producer with
    no matching consumer pushes `0.0` forever, silently**. Found by running
    `scenario.py`: fermenter CO2, in-situ food, product water and mineral residue —
    11 flows — all read `actual = 0`. **Guardrail 4 is therefore only half right:**
    "bioreactors are Injectors" holds for draws and fails for products, because a
    product is chemistry and chemistry is what an Injector cannot do. Two
    consequences: the Python ledger owns every return, and where a module both
    consumes and produces the same resource the *net* can be encoded (the methanol
    plant returns the fermenter's CO2 on its own producer — right mass, wrong
    location, documented at the flow). Representing returns properly would need a
    purpose-built Java module like `BiomassPS`/`OGS`/`CRS` — a non-goal, and far
    larger than the two one-line fixes so far.

19. **REST cannot set a flow whose endpoint is a `SimEnvironment`.**
    `updateDefinition()` reads existing connections back with
    `stores[i].getModuleName()`, which for an environment's gas sub-store returns
    `"PBR_Environment.CO2"` — a name `findModule()` cannot resolve, since it only
    scans `bioDriver.getModules()`. Omitting `connections` fails `HTTP 400:
    Connection module 'PBR_Environment.CO2' not found`; supplying
    `"PBR_Environment"` fails `HTTP 500: array element type mismatch`
    (`ArrayStoreException` — the setter's array component type is the gas store, not
    the environment). 22 of MARSBAR's 24 setpoints write fine; the two spirulina
    flows on `PBR_Environment` are set in the XML at build time instead, via
    `build_marsbar_spec()`'s parameters. Also **do not send `connections` at all**
    for the rest — the config already resolved them and re-sending is what triggers
    both failures.

20. **`Injector` could not create a resource — the third sanctioned Java change,
    and the first that is NEW FUNCTIONALITY rather than a missed wiring-up.**
    `ResourceMover.getAndPushResources()` was strictly per-resource pass-through:
    `producer.push(consumer.gather())`. Correct for plumbing, and it makes a
    chemical reactor inexpressible — a product is by definition not any of its
    inputs, so a producer with no matching consumer pushed `0.0` forever,
    silently. Eleven MARSBAR flows were dead: fermenter CO₂, in-situ food,
    product water, mineral residue.
    Fixed by an **opt-in** `synthesizesOutputs` attribute (Mario's call,
    2026-08-11, raised as new functionality first and approved). Default false,
    so all six transport Injectors stay bit-identical; the five production units
    set it. Touches three files — `ResourceMover.java`,
    `SimulationInitializer.java` and **`etc/schema/simulation/Framework.xsd`**.
    Verified live: all eleven flows now deliver their configured rate exactly.
    **A merge from `scottbell/biosim` will not merely revert this — it will make
    the config fail schema validation.** Re-verify after every merge.
    **It decouples outputs from inputs, which is a hazard, not a feature.** A
    CO₂-starved photobioreactor will happily keep making biomass from no carbon;
    the first 500-sol run did exactly that. `scenario.py`'s `throttle_outputs()`
    is what re-couples them, scaling each module's outputs by the worst-case
    fraction of its inputs actually received. Never enable the flag without that
    feedback in the loop.

21. **The habitat carbon loop only closes if mineralization CO₂ is counted.**
    Rev E §7.3's wet-air oxidation loop was modelled for N/P/K/S recovery and its
    carbon was dropped — though §7.2 states the intent outright: *"dry waste is a
    mineral and CO₂ recovery stream, not a feedstock."* Without it the ledger
    consumed 29.2 kg CO₂/sol against 27.7 produced: a 1.44 kg/sol hole reported
    as a healthy-sounding "sink margin +1.44". **It is not margin unless a carbon
    source exists**, and none was declared. In BioSim it surfaced exactly as it
    should — methanol plant at 73% of demand, photobioreactor starved outright.
    Counting it closes the loop to 0.16%.
    Two measurements worth not repeating. **VCCR is not power-limited at this
    operating point**: 2,000 W → 12.120 mol/tick, 2,500 W → 12.318, so +25% power
    bought +1.6% throughput — it is limited by cabin CO₂ concentration, not
    watts. And **a loop closing to 0.16% still starves its smallest consumer
    every tick** when `CO2_Store` holds zero inventory, because contention is
    winner-take-all (guardrail 6). Hence a ~3-sol CO₂ buffer and a Martian CO₂
    intake opened at 1.5 mol/tick, rather than relying on exact closure. The
    intake's acquisition hardware and compression power are **not** modelled.

## Standards

Full list in build spec §5. The ones most often violated:

- **No magic numbers.** Every physical constant lives in `marsbar/data/*.yaml` with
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
