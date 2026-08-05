# Guardrails — evidence and derivation

Every guardrail in `CLAUDE.md` is stated there as a rule. This file is the evidence
behind each one: what was read in the Java tree, what was confirmed against a live
server, and why the rule is phrased the way it is.

Read the entry here when you need to know **why**, when a rule seems to block something
reasonable, or when you're about to argue with one. The rules in `CLAUDE.md` are enough
to write correct code; this file is for the case where correct isn't obvious.

All findings verified against **this fork**. Upstream is still active — if a file below
has moved or changed, re-verify before trusting the finding.

---

## 1. `tickLength` must stay 1

`Plant.java` (`src/com/traclabs/biosim/server/simulation/food/Plant.java`) never calls
`getTickLength()` — not once. It divides by a hardcoded `24f` in **14** places. There are
20 `24f` literals total; the remaining 6 are canopy-closure multiplications and a
diurnal-cycle constant, not time conversions.

`CrewPerson.java` does honour `getTickLength()`, in 8 places.

So crops are hardcoded to a 24-hour day while crew scale with `tickLength`. Changing
`tickLength` desyncs the two with no error, no warning, and a plausible-looking result.

**How sol-time is handled instead:** rate scaling, never tick scaling.
`dayLength="24.66"` on every `SimEnvironment`; 12,330 ticks = 500 sols; per-sol
quantities divided by 24.66 before they reach BioSim.

## 2. `MissionClock` owns every time conversion

Consequence of #1. No module other than `MissionClock` may contain a literal `24` or
`24.66`. This is grep-enforceable and should stay that way — the moment a second module
carries a time constant, #1 becomes unauditable.

## 3. BioSim nutrition is calories only

`FoodStore.calculateCaloriesSingular()` (`FoodStore.java:40`) is a switch on `PlantType`
returning kcal/kg. `UNKNOWN_PLANT` is hardcoded to **1000 kcal/kg** at line 60.

There is no protein, fat, carbohydrate, or micronutrient anywhere in the Java.

The trap: reactor output (yeast SCP, spirulina, cultured meat) is not a `PlantType`, so
it lands on `UNKNOWN_PLANT` and silently becomes 1000 kcal/kg — a number with no
relationship to what the reactors actually produce. All macro and micronutrient
accounting is Python-side for this reason.

## 4. Bioreactors are Injectors, never new Java classes

`ResourceMover.java:28` implements all 23 producer/consumer interfaces, and `Injector`
extends it (`Injector.java:13`). Flow rates are writable over REST at runtime.

This is the escape hatch that makes "no Java changes" possible: all three MARSBAR
reactors are Injectors driven by Python stoichiometry. If a reactor seems to need a new
Java class, the answer is almost certainly an Injector plus Python.

## 5. No API to add a module after `/start`

XML is accepted only at start. **Every Injector you might ever need must be declared in
the initial XML at zero flow.** Omitting one means restarting the entire run — there is
no incremental path back.

## 6. Resource contention is winner-take-all in effectively random order

Two consequences, both structural:

- The grow bay and photobioreactor need their **own `SimEnvironment`**, with CO₂ fed by
  a controlled Injector. Retrofitting this means rebuilding the config from scratch.
- Tests assert tolerances, never equality. Every tolerance gets a written justification.

## 7. `Store.add()` silently discards overflow

It accumulates an `overflow` counter and drops the excess mass. Nothing throws.

Monitor every store every tick. Nonzero overflow in a nominal run means something is
oversized **and** the mass ledger is lying — the discarded mass left the accounting
without appearing anywhere as a loss.

## 8. Nitrogen is unmodelable in BioSim

N₂ is inventoried but nothing fixes it, and urine is lumped into an undifferentiated
`DirtyWaterStore`. There is no path to a nitrogen balance inside the Java.

The Python-side N ledger runs alongside as the only N accounting that exists. The ConOps
must say so explicitly — reviewers will ask where the nitrogen went.

## 9. Crew O₂ demand is cubic in activity intensity

```
V_O2 = 0.223804 + 5.64e-7 · (30·I + 15)³ · 60    [L/h]
```

Sleep is 0.5 g O₂/h. EVA at I=4 is 119 g O₂/h — a factor of ~240 across the intensity
range, from a cubic term that punishes casual intensity assignment.

At our EVA cadence, naive intensity assignment overstates the O₂ loop by roughly **4×**.

Intensities come from `data/crew_calibration.yaml` with BVAD citations, plus a test that
fails on excess residual. Never a hardcoded constant.

## 10. `IATCS` is a stub; `FoodProcessor` consumes no crew time

`IATCS` (thermal) is a stub. `FoodProcessor` consumes no crew time despite the manual
saying it should.

Heat is out of scope and handled by hand for the submission. Crew time is tracked in
`labor.py`. Both gaps get flagged in the writeup — don't fake either.

## 11. The driver free-runs unless `startPaused="true"`

`BioDriver.runSimulation()` ticks in a loop, sleeping `driverStutterLength` ms between
ticks, whenever `simulationIsPaused` is false. `default.biosim` ships with
`startPaused="false"`.

There is **no REST pause/resume endpoint** — verified against every route in
`SimulationController.java`. `POST .../tick` calls `advanceOneTick()`, whose own
doc-comment says "not pausing the simulation before using this method can be very risky.
Don't do it."

**Observed:** a freshly-started `default.biosim` run advanced ~230 ticks entirely on its
own, in a few seconds of nothing but GETs.

Every MARSBAR config (`config/xml_builder.py`) must therefore set `startPaused="true"`,
or the Python control loop races an autonomous driver.

**Confirmed live:** with `startPaused="true"`, `ticksGoneBy` stays at 0 indefinitely
until an explicit `POST .../tick`, and each call advances exactly one tick.

### `initialFlowRates` is not a t=0 baseline

Also confirmed live. `initialFlowRates` appears in every consumer/producer's flow-rate
payload and looks like the value at simulation start. It isn't.

`setInitialDesiredFlowRates()` — called by every generated REST setter — overwrites the
reset-baseline and the live `desiredFlowRates` **together**. Once Python is writing
setpoints every tick, `initial == desired` holds by construction. Reading
`initialFlowRates` as "what it was at t=0" gives you the current setpoint wearing a
misleading name.

## 12. `moduleName` uniqueness and element ordering

### Names are globally unique

`etc/schema/BiosimInitSchema.xsd` declares an `xsd:unique` constraint (`nameIsKey`) over
every `@moduleName` in the document — not per module-type, not per category, per
**document**. A config builder needs one name registry, not several.

### Children are order-sensitive

Inside `Injector` / `Accumulator` / `CrewGroup` / `BiomassPS` / etc., the
consumer/producer children are declared as `xsd:sequence` — **not** `xsd:choice` or
`xsd:all`. Fixed order:

```
power → potableWater → greyWater → dirtyWater → air → H2 →
nitrogen → O2 → CO2 → light → biomass → food → dryWaste
```

with consumer-then-producer within each. Emitting them out of order fails schema
validation with no hint about why.

This is why the config builder is programmatic (`xml.etree.ElementTree` with a hardcoded
per-module-type ordering table) rather than Jinja2 templates. A template gives no
structural reason for anyone to discover that this constraint exists.

### `xmllint` is not available

Not installed on Mario's machine, despite being pre-approved in `.claude/settings.json`.
Use `lxml.etree.XMLSchema` instead — confirmed `cp314-win_amd64` wheel on PyPI, no build
toolchain needed, and it validates `xsi:type="EVAActivityType"` substitution correctly.

## 13. BioSim silently accepts invalid config and ignores XML it doesn't understand

Five findings from building `config/` (build step 3), all verified against the Java and
confirmed live. Together they mean: **the server will not tell you your config is
wrong.**

### The server's own schema validation reports nothing

`BiosimInitializer.java:59-74` configures a validating parser with the real XSD — and
then installs `myDocumentBuilder.setErrorHandler(new DefaultHandler())`.
`DefaultHandler.error()` is an empty method, so only `fatalError()` (malformed XML) ever
propagates. A schema-violating config is accepted and runs as whatever partial
configuration survived parsing.

Therefore `validate_against_schema()` before `POST /start` is **the only schema check in
the pipeline that reports anything.** It is not redundant with server-side validation,
because there is no effective server-side validation.

### Unrecognised child elements are dropped silently

`configureSimBioModule()`'s switch has no `default` case
(`SimulationInitializer.java:277-582`). Any child element it doesn't recognise is dropped
without a word.

Combined with the schema's inconsistent casing, this is a live trap: `InjectorType`
declares `LightConsumer` (capital L) while the Java switch matches only `"lightConsumer"`
(the spelling `PowerPSType` uses). An Injector's `LightConsumer` validates against the
schema and is then discarded at configure time.

Element names live per-module-kind in `xml_builder._ELEMENT_ORDER` for exactly this
reason. Never type one by hand.

### `getInputs()` and `getOutputs()` fail differently

`getInputs()` throws `IllegalArgumentException` on an unknown module name.

`getOutputs()` (`SimulationInitializer.java:605-617`) does **no** null check. A typo'd
`outputs=` yields a null output that surfaces much later as an NPE, or as a flow that is
quietly missing.

The XSD's `nameIsKey` enforces uniqueness but **not** that references resolve. So
`xml_builder` resolves every connection and every `evaCrewGroup` against its name
registry before returning.

### OGS and VCCR are power-driven

Power is the throttle, not the resource setpoint.

`OGS.gatherWater()` computes `waterToConsume = (power/75) * 0.04167 * tickLength`, and
only then runs 2H₂O → 2H₂ + O₂.

`VCCRLinear.gatherCO2()` computes
`molesAirNeeded = (power/25.625) * 1.2125 * 100 * tickLength` and strips **all** CO₂ from
that air.

This is the knob `control.py` turns for "biology offsets X% of OGS power."

### Gases don't move on their own, and crew air flow rates aren't respiration

Two separate traps in one area.

**Stores don't feed the atmosphere.** OGS pushes O₂ into `O2_Store` and nothing carries
it to the air unless an `Injector` does — as `minihab.biosim`'s
`Maintenance_Oxygen_Injector` does. Omitting it gives you a habitat with no line from the
oxygen tank.

**A `CrewGroup`'s air flow rate is not respiration.** `CrewPerson.java:496-529` reads
`getAirConsumerDefinition().getEnvironments()[0]` and then operates directly on that
`SimEnvironment`'s O₂/CO₂ stores. A crew group's `airConsumer`/`airProducer` elements
only **name** the atmosphere breathed. Their flow rates are correctly `0` (as in every
`minihab.biosim` crew group), and raising them changes nothing.
