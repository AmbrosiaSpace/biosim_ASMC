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

## 10. `IATCS` and `Pyrolizer` are stubs; `FoodProcessor` consumes no crew time

`IATCS` (thermal) is a stub. `FoodProcessor` consumes no crew time despite the manual
saying it should.

**`Pyrolizer` is a stub too, and this one has teeth.** It declares all four flow
definitions in its constructor and its `reset()` clears them, but its entire tick is:

```java
public void tick() {
    super.tick();
}
```

(`Pyrolizer.java:56-58`.) It never gathers methane, never produces H₂, never produces dry
waste. It cannot be switched on by any setpoint.

This matters because `Pyrolizer` is the only module that could crack CH₄ back to H₂ and
solid carbon, which makes it the only path that returns carbon `CRS` has converted to
methane. With it stubbed, **`CRS` is a one-way carbon sink** — see guardrail 14.

Guardrail 5 says declare every module you might need at zero flow, but that reasoning
assumes the module works. A stub in the config reads to a reviewer as modelled behaviour
that does not exist, so MARSBAR declares neither, and
`test_no_stub_module_is_declared` keeps it that way.

Heat is out of scope and handled by hand for the submission. Crew time is tracked in
`labor.py`. All of these gaps get flagged in the writeup — don't fake any of them.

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

## 14. `CRS` is power-driven, and it is a one-way carbon sink

Two findings that only matter together.

### It is power-driven, like OGS and VCCR

`CRS.gatherPower()` takes power via `getMostResourceFromStores()`, then
`CRS.gatherH2andCO2()` derives everything from it:

```java
float CO2Needed = currentPowerConsumed * LINEAR_MULTIPLICATIVE_FACTOR * getTickLength();
float H2Needed = CO2Needed * 4f;
```

with `LINEAR_MULTIPLICATIVE_FACTOR = 0.02777777777777778f` (`CRS.java:13,77-83`). So CRS
draws **0.0278 mol CO₂ per watt per tick**, and hydrogen at four times that. The CO₂
consumer's flow rate is only a cap; **power is the knob**.

This is easy to get badly wrong. A "reasonable-looking" 1,000 W setpoint demands 27.8 mol
CO₂/tick against a habitat that produces 13.73 — it would strip `CO2_Store` bare every
tick and the grow-bay and PBR CO₂ injectors would win or lose the draw at random
(guardrail 6).

### The carbon it takes never comes back

Sabatier is CO₂ + 4H₂ → CH₄ + 2H₂O. The methane goes to `Methane_Store` and stays there,
because `Pyrolizer` is a stub (guardrail 10). **Every mole CRS processes is carbon
permanently removed from the food loop.**

On ISS that is correct — carbon is waste there. For MARSBAR carbon *is* the food
feedstock, so CRS competes directly with the crops and the photobioreactor.

### The bind, and where the real fix is

CRS is also the **only** sink for the H₂ that OGS produces as a byproduct, so it cannot
simply be turned off:

| CRS setpoint | Consequence |
|---|---|
| Off | OGS's 33.93 mol H₂/tick fills the 100,000 mol `H2_Store` by ~tick 2,950 of 12,330, then `Store.add()` discards ~34 mol/tick silently (guardrail 7) |
| 305 W | Consumes exactly OGS's H₂ output — and costs 8.48 of the 13.73 mol CO₂/tick the crew respire, i.e. **62% of the mission's carbon flux** |

Both numbers scale with OGS output, which is the point: **the fix is to shrink OGS, not to
tune CRS.** Every watt of OGS that biological O₂ displaces removes four units of H₂
disposal and one unit of carbon loss. That makes "biology offsets X% of OGS power" (build
spec §6) worth considerably more than a power saving — it is also a carbon saving, and
carbon is what the food system is made of.

Sized in `data/placeholder_habitat_sizing.yaml` as `crs_power_setpoint`, guarded by
`test_crs_cannot_out_demand_the_habitat_carbon_supply`. Revisit at build spec step 5 once
the reactors produce O₂.

### Pyrolytic carbon would not be yeast feedstock anyway

Worth stating because the mass ledger would happily allow it: `Pyrolizer`'s output is a
`dryWasteProducer`, and `Dry_Waste_Store` is exactly where yeast SCP draws its feedstock.
BioSim's dry waste is undifferentiated kilograms, so routing cracked carbon to the yeast
reactor would "close" perfectly.

It would also be fiction. Pyrolytic carbon is elemental — soot or graphite — and yeast
metabolises **fermentable organic carbon**, not elemental carbon. This is the same trap
the build spec already flags as `[REFINE]` for the yeast feedstock proxy ("no sugar
resource in BioSim; proxy fermentable carbon with `dryWaste` kg + cited conversion
factor") and for the lignocellulosic fraction yeast cannot use (7.7). A closure that
depends on yeast eating soot is precisely the plausible-and-fabricated result this
document exists to prevent.

## 15. EVA crew vanished permanently — the one sanctioned Java change

**This is the only modification MARSBAR makes to the upstream Java tree.** It is a bug
fix, it is authorised, and a future merge from `scottbell/biosim` will silently revert it
if nobody is watching. Re-verify after every upstream merge.

### The bug

`CrewGroup` exposes a matched pair, `detachCrewPerson()` and `attachCrewPerson()`. Only
one of them was ever called: **`attachCrewPerson()` had no callers anywhere in `src/` or
`test/`.**

`BaseCrewPerson.startEVA()` detached the crew member from their habitat group and
repointed the person's own `myCurrentCrewGroup` at the EVA group — but never added them
to that group's roster. `endEVA()` did the same in reverse.

That is fatal because `CrewGroup.tick()` iterates **only its own roster**:

```java
for (CrewPerson currentPerson : crewPeople.values())
    currentPerson.tick();
```

A detached person belongs to no roster, so nobody ticks them, so
`checkForMeaningfulActivity()` never runs again, so `endEVA()` can never fire. **Any crew
member who started an EVA left the simulation permanently at their first EVA.** They were
not dead and not reported missing — simply never simulated again.

### What it cost

Measured on the MARSBAR config before the fix: the 4 EVA specialists disappeared at tick
13 of sol 0 and never returned across 130 ticks (5.3 sols). They appeared in the EVA
group's roster at **no tick whatsoever**. A 15-crew mission silently ran as an 11-crew
mission — understating O₂, CO₂, water, food and labour by 27%, while every store trend
still looked entirely plausible.

There is **no batch-consumable path** that compensates: `startEVA()`/`endEVA()` move no
O₂, CO₂, food or water. Their only resource effect is
`removeAirlockPercentage(0.05f)` — which leaks 5% × (`airlockVolume`/`currentVolume`)
of the environment, twice per EVA. (Note this *does* mean BioSim has a per-EVA airlock
loss model, contrary to an earlier reading of build spec 7.11; it is just parameterised
by `airlockVolume`.) EVA consumables were always meant to be charged by ticking the crew
member inside the EVA group, which is exactly the path that was broken.

### The fix

`BaseCrewPerson.startEVA()` and `endEVA()` now call
`myCurrentCrewGroup.attachCrewPerson((CrewPerson) this)` after repointing. Both also now
resolve the destination group **before** detaching, so a failed lookup can no longer
strand the person in no group at all — the original `startEVA()` detached first and then
`return`ed on a missing group, which orphaned them with only an error log.

`CrewPerson` is the sole subclass of `BaseCrewPerson`, so the cast is safe.

### Verified after the fix

Rosters now cycle correctly every sol — 15 → 11 habitat + 4 EVA → 15 — and all 5 Java
tests still pass, including `MassConservationE2ETest`. EVA respiration lands where it
should: during the EVA window `EVA_Environment` loses **14.91 mol O₂/tick** across 4 crew
(3.73 mol/crew/h = 119 g/h, matching guardrail 9's intensity-4 figure exactly) and gains
CO₂ at 12.82 mol/tick, an RQ of 0.86 — BioSim's fixed value.

### Two residual quirks, both accepted

- **A one-tick roster gap.** For exactly one tick at the end of each EVA the person is in
  neither roster, because attach and detach are both deferred to the end of a group's own
  `tick()` and the two groups tick in a fixed order. Costs ~1% of crew-ticks
  (4 crew × 1 tick / 15 crew × 25 ticks). Making attach immediate would risk a
  `ConcurrentModificationException` — the deferral is why those queues exist — so this is
  documented rather than fixed.
- **The activity cycle is 25 ticks, not 24**, so crew schedules drift one tick per sol
  against `dayLength`. Build spec §2 already accepts a 0.66 h/sol drift for a different
  reason; this compounds it. Worth quantifying before the report step.

## 16. `H2_Store` fails in the opposite direction from `Methane_Store` once crew starve

Traced live against a freshly built jar while chasing the last step-4 blocker: `H2_Store`
overflowing from ~tick 11,810. Not a CRS/OGS sizing bug the way the guardrail 14 fixes
were — it's a structural consequence of running the mission open-loop through the point
where crew starve, which is the step 4 gate's **own** "starves predictably" criterion, not
something to prevent.

### The chain, each link confirmed live

1. `Food_Store` empties — predictable starvation, working as intended.
2. Crew respiration collapses with it. Measured: summed `CO2Produced` across all 15 crew
   goes from a noisy 0.14–64 mol/tick down to a flat **0.0** around tick 9,000, while O₂
   supply and crew headcount (15, confirmed alive) stay completely fine over the same
   window. This is not an O₂ shortage — starved crew simply stop producing CO₂.
3. `VCCRLinear.gatherCO2()` pulls a fixed ~9,463 mol of habitat air per tick (derived from
   its power setpoint) and strips whatever CO₂ fraction is present:
   ```java
   float molesAirNeeded = (currentPowerConsumed / 25.625f) * 1.2125f * 100 * getTickLength();
   Air airConsumed = myAirConsumerDefinition.getAirFromEnvironment(molesAirNeeded, 0);
   gatheredCO2 = airConsumed.co2Moles;
   ```
   With crew no longer replenishing it, habitat `co2Moles` crashes from its steady
   ~100–290 mol band to **0.0148 at tick 9,000, then 0.0** and stays there (measured).
4. `CO2_Store` empties once VCCR stops feeding it.
5. `CRS.gatherH2andCO2()` draws CO₂ and H₂ **independently** — two separate
   `getResourceFromStores()` calls, one per resource, neither gated on the other:
   ```java
   currentCO2Consumed = myCO2ConsumerDefinition.getResourceFromStores(CO2Needed);
   currentH2Consumed = myH2ConsumerDefinition.getResourceFromStores(H2Needed);
   ```
   But `pushWaterAndMethane()` only lets the Sabatier reaction (CO₂ + 4H₂ → CH₄ + 2H₂O)
   happen when **both** draws are positive:
   ```java
   if ((currentH2Consumed <= 0) || (currentCO2Consumed <= 0)) {
       currentH2OProduced = 0f;
       currentCH4Produced = 0f;
       myH2ConsumerDefinition.pushResourceToStores(currentH2Consumed);
       myCO2ConsumerDefinition.pushResourceToStores(currentCO2Consumed);
   }
   ```
   With `CO2_Store` empty, `currentCO2Consumed <= 0`, so whatever H₂ was drawn gets pushed
   straight back to `H2_Store` unreacted. Net effect on `H2_Store`: zero. CRS is still
   nominally "running" every tick, but it has stopped being an H₂ sink.
6. `OGS.pushGasses()` doesn't care about any of this — H₂ is derived from power and potable
   water alone, independent of CO₂/CRS state, and keeps producing at a constant, verified
   **33.925 mol/tick** for the entire mission regardless of what CRS is doing.
7. So from ~tick 9,000 on, `H2_Store` receives OGS's full output with nothing sinking it:
   measured filling from ~52,600 mol to the (then-shared) 100,000 mol `gas_store_capacity`
   by ~tick 11,500, then overflowing for the rest of the run — ~31,600 mol of overflow by
   tick 12,330 in the run measured.

Exact crash tick shifts a little run-to-run (guardrail 6 — winner-take-all contention
ordering), so the fix has to cover the analytical worst case, not just match one observed
run.

### Why this needed a different sizing basis than `Methane_Store`

`methane_store_capacity` (guardrail 14) is sized off CRS's *measured steady-state* rate
times the full mission length, and that is safe — arguably conservative, now that this is
understood — because methane production is **self-limiting**: it requires the same
reaction that stops the moment CO₂ fails. H₂ does the opposite. It accumulates **fastest**
exactly when the reaction stops, because OGS never throttles in response to CRS. Sizing
`h2_store_capacity` off a measured partial-mission rate would therefore under-count the
worst case; it has to be the full-mission, zero-CRS-help ceiling:

```
H2 produced/tick = (ogs_power_setpoint / 75) * 0.04167 * 1000 / 18.01524   (OGS.pushGasses(),
                                                     H2 = molesOfWater since myProductionRate=1)
                  = ~33.925 mol/tick, constant, verified live
Worst case = 33.925 * 12,330 ticks = ~418,295 mol
```

Set to 500,000 mol (~20% margin). Guarded by
`test_h2_store_capacity_covers_ogs_output_with_crs_fully_offline`. Same conclusion as
guardrail 14: shrinking OGS once biological O₂ exists (build spec step 5) is the real fix,
not indefinitely bigger stores — this is another number in that column.

### `CRS`'s `H2Consumer.actualFlowRates` is a misleading diagnostic

Found while tracing this, and worth flagging on its own: in the common case — CO₂
available, reaction running near-perfectly matched, which it does by design since CRS is
sized to consume ~exactly OGS's H₂ output — `H2Consumer.actualFlowRates` reads **~0**, not
the ~33.9 mol/tick actually flowing through. Confirmed via raw JSON from
`/api/simulation/{id}/modules/CRS`, bypassing `marsbar_biosim.client` entirely, so this
isn't a client-side parsing artifact.

The cause is in the same `pushWaterAndMethane()` method:

```java
float limitingReactant = Math.min(currentH2Consumed / 4f, currentCO2Consumed);
if (limitingReactant == currentH2Consumed)
    myCO2ConsumerDefinition.pushResourceToStores(currentCO2Consumed - limitingReactant);
else
    myH2ConsumerDefinition.pushResourceToStores(currentH2Consumed - 4f * limitingReactant);
```

When CO₂ is the limiting reactant (the normal case here), the `else` branch pushes the
*unreacted excess* H₂ back onto `H2_Store` — and that push overwrites the recorded
"actual" figure with the leftover amount, not the gross amount drawn. Since CRS is sized
to need almost exactly what it draws, the leftover is almost exactly zero, so the REST API
reports ~0 even though the reaction is working correctly. (Separately, the
`limitingReactant == currentH2Consumed` comparison looks like an upstream off-by-a-factor-
of-4 bug — it compares a quarter-scaled quantity against the full one — but it doesn't
change the observed behavior here since that branch is only reachable when
`currentH2Consumed` is already 0.)

**Read the `Methane` producer's `actualFlowRates` instead** for what CRS is really doing —
it correctly reflects the reacted quantity. Don't conclude "CRS isn't consuming H₂" from
`H2Consumer.actualFlowRates` alone.

## 17. `Injector` could not carry H2 — the second sanctioned Java change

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

## 18. An `Injector` moves a resource; it cannot create one — so every reactor *return* is unrepresentable

`ResourceMover.getAndPushResources()` is strictly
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

## 19. REST cannot set a flow whose endpoint is a `SimEnvironment`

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

## 20. `Injector` could not create a resource — the third sanctioned Java change, and the first that is NEW FUNCTIONALITY rather than a missed wiring-up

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

## 21. The habitat carbon loop only closes if mineralization CO₂ is counted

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
