"""MARSBAR's actual habitat topology.

`build_marsbar_spec(clock)` returns the `MissionSpec` that every later build
step runs against: `scenario.py`'s tick loop, the reactors, the balance checks
and the report all start from this configuration.

**What is settled here is expensive to change and cheap to get wrong.** BioSim
accepts XML only at `POST /start` and has no API to add a module afterwards
(CLAUDE.md guardrail 5), so a module that is not declared here cannot be added
without discarding the run. Three consequences shape the whole file:

1. **The grow bay and the photobioreactor get their own `SimEnvironment`s**,
   fed CO2 by controlled `Injector`s from `CO2_Store` rather than sharing the
   habitat atmosphere. Build spec 7.3 calls CO2 contention the highest-priority
   interconnect, and BioSim resolves contention for a shared resource
   winner-take-all in effectively random order -- crops, spirulina and VCCR
   drawing on one pool would produce irreproducible results. Retrofitting this
   means rebuilding the config from scratch (CLAUDE.md guardrail 6).

2. **Every Injector MARSBAR might ever need is declared now, at zero flow.**
   That includes both candidate effluent routings for spirulina, whose Zarrouk
   medium question is an unresolved `[REFINE]` item -- declaring both a grey
   and a dirty water producer at zero means whichever answer comes back can be
   selected over REST instead of forcing a config rebuild.

3. **Gases need explicit Injectors to move between stores and atmospheres.**
   BioSim models no plumbing: OGS pushes O2 into `O2_Store` and nothing carries
   it to the air the crew breathe unless an Injector does, exactly as
   `minihab.biosim`'s `Maintenance_Oxygen_Injector` does.

The reactors themselves are `Injector`s, never new Java classes:
`ResourceMover` implements all 23 producer/consumer interfaces and `Injector`
extends it, and flow rates are writable over REST at runtime. That is the
escape hatch that makes "no Java changes" possible (CLAUDE.md guardrail 4);
the stoichiometry driving those flows lives in Python at build spec step 5.

WHAT REV E CHANGED IN THIS TOPOLOGY
-----------------------------------
`MARSBAR_Production_Equipment_and_Stream_Ledger.md` Rev E (project root) is
authoritative for every physical number and for the reactor architecture. Four
changes reach this file, and the first is the one that would have cost a run:

1. **A fourth production Injector, `Methanol_Plant`.** Yeast is a heterotroph
   and Rev E section 7.2 deletes the `dryWaste`-as-feedstock path entirely, so
   carbon now comes from CO2 + 3H2 -> CH3OH + H2O. There is no API to add a
   module after `/start` (guardrail 5), so this had to be declared here or the
   whole run would have to be discarded and rebuilt.

2. **`OGS` is re-purposed and re-sized.** It is no longer the crew's oxygen
   backup; it is the electrolyser feeding the methanol plant, and its oxygen is
   a co-product that happens to cover the entire habitat. `ogs_power_setpoint`
   is now derived from the plant's hydrogen demand (2,264 W) rather than from
   crew O2 demand, and Rev E section 10 rates its redundancy life-critical.

3. **`CRS` goes to zero.** The methanol plant replaces Sabatier as the hydrogen
   sink, which is what eliminates the habitat's carbon vent and the ~6.1 tonnes
   of water an open-loop architecture loses with it. CRS stays declared as
   contingency hardware. **This makes the methanol plant the only H2 sink**, and
   since it is declared at zero like every other reactor, `H2_Store` is sized
   for a full mission with no sink at all rather than for the steady state.

4. **Two new flow paths.** A `dryWaste` producer on the yeast Injector, for the
   mineralization residue the fractionation split leaves; and a `nitrogen`
   producer on the cultured-meat Injector, because its amino-acid feed carries
   more nitrogen than the cells retain.

What Rev E does **not** change here: the separate `SimEnvironment`s, the four
power buses, the crew topology, and every store but `H2_Store`.

Every number comes from `data/*.yaml` with a source. Most are explicitly
provisional -- see `placeholder_habitat_sizing.yaml` and
`placeholder_crew_schedule.yaml`, whose names are meant to be hard to mistake
for calibrated values. In particular **the crew activity intensities are not
calibrated**, and BioSim's crew O2 demand is cubic in intensity, so the step-4
O2 ledger should be read as arithmetically closed rather than physiologically
right (CLAUDE.md guardrail 9).
"""

from __future__ import annotations

from marsbar_biosim.clock import MissionClock
from marsbar_biosim.config.spec import (
    BiomassPSSpec,
    CrewGroupSpec,
    CrewPersonSpec,
    EnvironmentSpec,
    FlowModuleSpec,
    FlowSpec,
    GlobalsSpec,
    MissionSpec,
    PercentageInitialization,
    PowerBusSpec,
    ScheduleActivity,
    ShelfSpec,
    StoreSpec,
    consumes,
    produces,
)
from marsbar_biosim.constants import constant, integer_constant

_SIZING = "placeholder_habitat_sizing.yaml"
_SCHEDULE = "placeholder_crew_schedule.yaml"
_REACTORS = "reactor_params.yaml"


def _size(name: str) -> float:
    return constant(_SIZING, name)


def _reactor(name: str) -> float:
    return constant(_REACTORS, name)


# --------------------------------------------------------------------------- #
# Module names. Collected in one place because `moduleName` must be unique
# across the entire document (CLAUDE.md guardrail 12) and because every flow
# below references these by string -- `xml_builder` rejects any reference that
# does not resolve, but only if the name is spelled the same in both places.
# --------------------------------------------------------------------------- #

HABITAT_ENV = "Habitat_Environment"
GROW_BAY_ENV = "Grow_Bay_Environment"
PBR_ENV = "PBR_Environment"
EVA_ENV = "EVA_Environment"

O2_STORE = "O2_Store"
CO2_STORE = "CO2_Store"
H2_STORE = "H2_Store"
NITROGEN_STORE = "Nitrogen_Store"
METHANE_STORE = "Methane_Store"
POTABLE_WATER_STORE = "Potable_Water_Store"
GREY_WATER_STORE = "Grey_Water_Store"
DIRTY_WATER_STORE = "Dirty_Water_Store"
FOOD_STORE = "Food_Store"
BIOMASS_STORE = "Biomass_Store"
DRY_WASTE_STORE = "Dry_Waste_Store"

GENERAL_POWER_STORE = "General_Power_Store"
GROW_BAY_POWER_STORE = "GrowBay_Power_Store"
PBR_POWER_STORE = "PBR_Power_Store"
REACTOR_POWER_STORE = "Reactor_Power_Store"

HABITAT_CREW = "Habitat_Crew_Group"
EVA_CREW = "EVA_Crew_Group"
BIOMASS_PS = "Grow_Bay_Biomass"

YEAST_REACTOR = "Yeast_SCP_Reactor"
SPIRULINA_REACTOR = "Spirulina_PBR_Reactor"
CULTURED_MEAT_REACTOR = "Cultured_Meat_Reactor"
METHANOL_PLANT = "Methanol_Plant"
MINERAL_RECOVERY = "Mineral_Recovery"
MARS_CO2_STORE = "Mars_Atmosphere_CO2_Store"
ISRU_CO2_INJECTOR = "ISRU_CO2_Injector"


# --------------------------------------------------------------------------- #
# Atmospheres
# --------------------------------------------------------------------------- #


def _atmosphere() -> PercentageInitialization:
    return PercentageInitialization(
        total_pressure_kpa=_size("atmosphere_total_pressure"),
        o2_percentage=_size("atmosphere_o2_fraction"),
        co2_percentage=_size("atmosphere_co2_fraction"),
        nitrogen_percentage=_size("atmosphere_nitrogen_fraction"),
        water_percentage=_size("atmosphere_water_fraction"),
        other_percentage=_size("atmosphere_other_fraction"),
    )


def _environments(clock: MissionClock) -> tuple[EnvironmentSpec, ...]:
    """The four atmospheres.

    `day_length_hours` comes from `clock.sol_hours` in every case. This is the
    only place in the package outside `clock.py` that legitimately needs the sol
    length, and it must not be written as a literal -- CLAUDE.md guardrail 2
    keeps `24`/`24.66` out of every other module, enforced by grep.

    `airlock_volume_l` is deliberately left unset on `EVA_Environment`. Build
    spec 7.11 flags EVA airlock gas loss per cycle as `[REFINE]`, and BioSim
    turns out to have no per-cycle loss concept at all -- `airlockVolume` is a
    fixed `SimEnvironment` attribute, not a rate. Leaving it at the schema's own
    default rather than inventing a number keeps the open question visible; the
    real accounting is Python-side once EVA cycles are tracked.
    """
    return (
        EnvironmentSpec(
            module_name=HABITAT_ENV,
            initial_volume_l=_size("habitat_environment_volume"),
            day_length_hours=clock.sol_hours,
            initialization=_atmosphere(),
        ),
        EnvironmentSpec(
            module_name=GROW_BAY_ENV,
            initial_volume_l=_size("grow_bay_environment_volume"),
            day_length_hours=clock.sol_hours,
            initialization=_atmosphere(),
        ),
        EnvironmentSpec(
            module_name=PBR_ENV,
            initial_volume_l=_size("pbr_environment_volume"),
            day_length_hours=clock.sol_hours,
            initialization=_atmosphere(),
        ),
        EnvironmentSpec(
            module_name=EVA_ENV,
            initial_volume_l=_size("eva_environment_volume"),
            day_length_hours=clock.sol_hours,
            initialization=_atmosphere(),
        ),
    )


# --------------------------------------------------------------------------- #
# Stores
# --------------------------------------------------------------------------- #


def _stores() -> tuple[StoreSpec, ...]:
    gas_capacity = _size("gas_store_capacity")
    water_capacity = _size("water_store_capacity")
    solid_capacity = _size("solid_store_capacity")
    return (
        StoreSpec("O2Store", O2_STORE, gas_capacity, _size("o2_store_initial_level")),
        # Non-zero starting level since 2026-08-11: at 0 this behaved as a
        # pass-through and the photobioreactor lost every contention for it.
        StoreSpec("CO2Store", CO2_STORE, gas_capacity, _size("co2_store_initial_level")),
        # The Martian atmosphere, as an effectively unlimited CO2 source.
        # Declared at build time because guardrail 5 forbids adding a module
        # after /start; the injector that draws on it runs at zero.
        StoreSpec(
            "CO2Store",
            MARS_CO2_STORE,
            _size("mars_atmosphere_co2_reservoir"),
            _size("mars_atmosphere_co2_reservoir"),
        ),
        # Sized separately from the other gas stores (guardrail 16): once
        # crew starvation stops crew CO2 production, CO2_Store empties and
        # CRS's Sabatier reaction stops running, so it stops sinking H2 --
        # but OGS keeps producing H2 from power and water alone, unopposed,
        # for the rest of the mission. Has to cover that full-mission worst
        # case, not a measured steady-state rate -- see `h2_store_capacity`.
        StoreSpec("H2Store", H2_STORE, _size("h2_store_capacity"), 0),
        StoreSpec(
            "NitrogenStore", NITROGEN_STORE, gas_capacity, _size("nitrogen_store_initial_level")
        ),
        # Sized separately from the other gas stores: CRS fills this for the
        # whole run and nothing ever empties it, since Pyrolizer is a stub.
        # An overflow here would silently delete the record of how much carbon
        # CRS destroys -- see `methane_store_capacity`.
        StoreSpec("MethaneStore", METHANE_STORE, _size("methane_store_capacity"), 0),
        StoreSpec(
            "PotableWaterStore",
            POTABLE_WATER_STORE,
            water_capacity,
            _size("potable_water_initial_level"),
        ),
        StoreSpec("GreyWaterStore", GREY_WATER_STORE, water_capacity, 0),
        StoreSpec("DirtyWaterStore", DIRTY_WATER_STORE, water_capacity, 0),
        # The Earth-supplied food allowance, capped at 50% of mission calories.
        # Typed WHEAT because BioSim converts stored mass to calories by crop
        # type and wheat's 3,300 kcal/kg is the staple proxy the seed mass was
        # derived against -- see `earth_food_seed_mass`. Build spec 7.12 is
        # unresolved: the Python nutrition layer must own the calorie basis,
        # since BioSim models no macronutrient at all and defaults unknown
        # produce to 1,000 kcal/kg (CLAUDE.md guardrail 3).
        StoreSpec(
            "FoodStore",
            FOOD_STORE,
            _size("food_store_capacity"),
            _size("earth_food_seed_mass"),
            crop_type="WHEAT",
        ),
        StoreSpec("BiomassStore", BIOMASS_STORE, solid_capacity, 0),
        # Inedible crop biomass lands here and is the yeast SCP feedstock
        # (build spec 7.7). No Incinerator is declared at all: it would contend
        # for this same store as a competing mass sink with no upside, and
        # omitting it is cleaner than declaring one and throttling it to zero
        # (build spec 7.6).
        StoreSpec("DryWasteStore", DRY_WASTE_STORE, solid_capacity, 0),
    )


# --------------------------------------------------------------------------- #
# Power
# --------------------------------------------------------------------------- #


def _power_buses() -> tuple[PowerBusSpec, ...]:
    """Four independent nuclear buses, one per subsystem.

    Separating them is what makes the per-subsystem power breakdown build spec
    7.8 asks for fall out of the run for free, instead of having to be
    reconstructed from setpoints afterwards. No `RPCM` breakers: those model
    switchable circuit control, which nothing in the mission parameters calls
    for.
    """
    capacity = _size("power_store_capacity")
    level = _size("power_store_initial_level")
    generation = _size("power_generation_setpoint")
    ceiling = _size("power_generation_ceiling")

    def bus(store_name: str, generator_name: str) -> PowerBusSpec:
        return PowerBusSpec(
            store_name=store_name,
            generator_name=generator_name,
            capacity_w=capacity,
            level_w=level,
            generation_w=generation,
            generation_type="NUCLEAR",
            upper_power_generation_w=ceiling,
        )

    return (
        bus(GENERAL_POWER_STORE, "General_Power_Source"),
        bus(GROW_BAY_POWER_STORE, "GrowBay_Power_Source"),
        bus(PBR_POWER_STORE, "PBR_Power_Source"),
        bus(REACTOR_POWER_STORE, "Reactor_Power_Source"),
    )


# --------------------------------------------------------------------------- #
# ECLSS
# --------------------------------------------------------------------------- #


def _eclss() -> tuple[FlowModuleSpec, ...]:
    """The habitat's physicochemical life support, all on the general bus.

    OGS, VCCR and CRS are all **power-driven**: each reads its power setpoint
    and derives everything else from it (`OGS.gatherWater()` computes water
    from watts before running 2H2O -> 2H2 + O2; `VCCRLinear.gatherCO2()`
    computes moles of air processed from watts and strips all CO2 from them;
    `CRS.gatherH2andCO2()` computes `CO2Needed = power * 0.0277778 * tickLength`
    and `H2Needed = 4 * CO2Needed`). Power is therefore the throttle control.py
    turns when biology starts carrying the O2 loop -- the "biology offsets X% of
    OGS power" result build spec section 6 asks for.

    **CRS is a one-way carbon sink and is sized as a carbon decision, not a
    round number.** Its methane goes to `Methane_Store` and stays there: BioSim's
    `Pyrolizer` -- the only module that could crack CH4 back to H2 and solid
    carbon -- is a stub whose `tick()` does nothing (`Pyrolizer.java:56-58`), so
    no path in BioSim returns that carbon. It is deliberately not declared here
    despite guardrail 5's "declare everything at zero" rule: a module that can
    never do anything would read to a reviewer as modelled methane cracking.
    `crs_power_setpoint` is derived to consume exactly OGS's H2 output, which
    costs 62% of the mission's carbon flux -- see that entry for the full trade
    and why shrinking OGS, not tuning CRS, is the real fix.

    No `Incinerator` either, for a related reason (build spec 7.6): it would
    contend for `Dry_Waste_Store`, which is yeast's feedstock, as a competing
    mass sink with no upside.
    """
    gas_ceiling = _size("eclss_gas_flow_ceiling")
    liquid_ceiling = _size("eclss_liquid_flow_ceiling")
    module_power = _size("eclss_module_power_setpoint")
    recycling = _size("waterrs_recycling_setpoint")

    return (
        FlowModuleSpec(
            kind="OGS",
            module_name="OGS",
            flows=(
                consumes(
                    "power",
                    GENERAL_POWER_STORE,
                    desired=_size("ogs_power_setpoint"),
                    maximum=_size("power_generation_ceiling"),
                ),
                consumes("potableWater", POTABLE_WATER_STORE, desired=liquid_ceiling),
                produces("O2", O2_STORE, desired=gas_ceiling),
                produces("H2", H2_STORE, desired=gas_ceiling),
            ),
        ),
        FlowModuleSpec(
            kind="VCCR",
            module_name="VCCR",
            implementation="LINEAR",
            flows=(
                consumes(
                    "power",
                    GENERAL_POWER_STORE,
                    desired=_size("vccr_power_setpoint"),
                    maximum=_size("power_generation_ceiling"),
                ),
                consumes("air", HABITAT_ENV, desired=gas_ceiling),
                produces("air", HABITAT_ENV, desired=gas_ceiling),
                produces("CO2", CO2_STORE, desired=gas_ceiling),
            ),
        ),
        # Sabatier: CO2 + 4H2 -> CH4 + 2H2O. Closes part of the water loop by
        # consuming the H2 that OGS produces as a byproduct.
        FlowModuleSpec(
            kind="CRS",
            module_name="CRS",
            flows=(
                consumes(
                    "power",
                    GENERAL_POWER_STORE,
                    desired=_size("crs_power_setpoint"),
                    maximum=_size("power_generation_ceiling"),
                ),
                consumes("CO2", CO2_STORE, desired=_size("crs_co2_draw_ceiling")),
                consumes("H2", H2_STORE, desired=_size("crs_h2_draw_ceiling")),
                produces("potableWater", POTABLE_WATER_STORE, desired=liquid_ceiling),
                produces("methane", METHANE_STORE, desired=gas_ceiling),
            ),
        ),
        FlowModuleSpec(
            kind="WaterRS",
            module_name="WaterRS",
            implementation="LINEAR",
            flows=(
                consumes("power", GENERAL_POWER_STORE, desired=module_power),
                consumes(
                    "dirtyWater", DIRTY_WATER_STORE, desired=recycling, maximum=liquid_ceiling
                ),
                consumes("greyWater", GREY_WATER_STORE, desired=recycling, maximum=liquid_ceiling),
                produces("potableWater", POTABLE_WATER_STORE, desired=liquid_ceiling),
            ),
        ),
    )


def _dehumidifiers() -> tuple[FlowModuleSpec, ...]:
    """One per atmosphere with a real humidity load (build spec 7.2).

    Transpiration goes to an environment's *vapor* store, not to any water
    store, so without these the grow bay's humidity climbs until plants
    heat-stress and the condensate -- a significant clean-water credit -- is
    never recovered.

    `DehumidifierType` has **no** `powerConsumer` in the schema, unlike `Fan`.
    Its condensate therefore arrives with no modelled power cost, which the
    writeup should state rather than quietly bank.
    """
    air = _size("dehumidifier_air_setpoint")
    water_ceiling = _size("dehumidifier_water_ceiling")

    def dehumidifier(name: str, environment: str) -> FlowModuleSpec:
        return FlowModuleSpec(
            kind="Dehumidifier",
            module_name=name,
            flows=(
                consumes("air", environment, desired=air),
                produces("dirtyWater", DIRTY_WATER_STORE, desired=water_ceiling),
            ),
        )

    return (
        dehumidifier("Habitat_Dehumidifier", HABITAT_ENV),
        dehumidifier("Grow_Bay_Dehumidifier", GROW_BAY_ENV),
    )


# --------------------------------------------------------------------------- #
# Gas routing Injectors
# --------------------------------------------------------------------------- #


def _gas_routing_injectors(pbr_co2_mol_per_tick: float = 0.0) -> tuple[FlowModuleSpec, ...]:
    """Injectors that move gases between stores and atmospheres.

    BioSim has no plumbing concept, so each of these is a physical connection
    that simply does not exist unless declared. `SimulationInitializer` resolves
    an O2/CO2/nitrogen consumer or producer naming a `SimEnvironment` to that
    environment's internal store (`SimulationInitializer.java:536-547` for CO2,
    and the same shape for O2 and nitrogen), which is what lets one Injector
    span a store and an atmosphere.

    Nitrogen injectors are declared at zero: nothing in BioSim fixes nitrogen
    and no leak rate is configured, so they are make-up paths held open for
    later rather than active flows (build spec 7.5).
    """
    gas_ceiling = _size("eclss_gas_flow_ceiling")
    habitat_o2_setpoint = _size("habitat_o2_injection_setpoint")
    eva_o2_setpoint = _size("eva_o2_injection_setpoint")
    grow_bay_co2_setpoint = _size("grow_bay_co2_injection_setpoint")
    pbr_co2_setpoint = pbr_co2_mol_per_tick or _size("pbr_co2_injection_setpoint")

    def injector(
        name: str, resource: str, source: str, target: str, desired: float
    ) -> FlowModuleSpec:
        assert resource in ("O2", "CO2", "nitrogen")
        return FlowModuleSpec(
            kind="Injector",
            module_name=name,
            flows=(
                consumes(resource, source, desired=desired, maximum=gas_ceiling),  # type: ignore[arg-type]
                produces(resource, target, desired=desired, maximum=gas_ceiling),  # type: ignore[arg-type]
            ),
        )

    return (
        # O2 from the tank into the air the crew actually breathe. Without this
        # the habitat has no path from OGS output to crew respiration.
        # These two SHARE the crew's total O2 demand -- EVA crew are the same
        # people breathing elsewhere for part of the sol, not extra demand.
        # Giving each the full crew figure drew 32 mol/tick against OGS's 16.96
        # and emptied O2_Store by sol 27 on a live run.
        injector("Habitat_O2_Injector", "O2", O2_STORE, HABITAT_ENV, habitat_o2_setpoint),
        injector("EVA_O2_Injector", "O2", O2_STORE, EVA_ENV, eva_o2_setpoint),
        # Metered CO2 into the two growing atmospheres -- build spec 7.3.
        # Sized to MEASURED crop uptake, not to a round number. An Injector
        # requests its desired rate from the store, so an over-requested
        # transport setpoint is not free the way an over-sized ceiling is: at
        # 10 mol/tick each these two drained CO2_Store every tick, starved CRS,
        # and overflowed H2_Store inside the run.
        injector("Grow_Bay_CO2_Injector", "CO2", CO2_STORE, GROW_BAY_ENV, grow_bay_co2_setpoint),
        injector("PBR_CO2_Injector", "CO2", CO2_STORE, PBR_ENV, pbr_co2_setpoint),
        # Photosynthetic O2 recovered from the growing atmospheres back into the
        # tank, so biological O2 can offset OGS. Zero until there is a crop or a
        # culture producing any; control.py opens them.
        injector("Grow_Bay_O2_Recovery_Injector", "O2", GROW_BAY_ENV, O2_STORE, 0),
        injector("PBR_O2_Recovery_Injector", "O2", PBR_ENV, O2_STORE, 0),
        # Nitrogen make-up, declared at zero (guardrail 5).
        injector("Habitat_N2_Injector", "nitrogen", NITROGEN_STORE, HABITAT_ENV, 0),
        injector("EVA_N2_Injector", "nitrogen", NITROGEN_STORE, EVA_ENV, 0),
        injector("Grow_Bay_N2_Injector", "nitrogen", NITROGEN_STORE, GROW_BAY_ENV, 0),
        injector("PBR_N2_Injector", "nitrogen", NITROGEN_STORE, PBR_ENV, 0),
        # Martian CO2 make-up. Zero by default -- the carbon loop closes on its
        # own once mineralization CO2 is credited -- but declared so that
        # opening it is a REST call rather than a config rebuild. See
        # mars_atmosphere_co2_reservoir for what this does NOT model.
        injector(ISRU_CO2_INJECTOR, "CO2", MARS_CO2_STORE, CO2_STORE, 0),
    )


# --------------------------------------------------------------------------- #
# Reactors
# --------------------------------------------------------------------------- #


def _reactor_injectors(
    spirulina_co2_mol_per_tick: float = 0.0,
    spirulina_o2_mol_per_tick: float = 0.0,
) -> tuple[FlowModuleSpec, ...]:
    """The four MARSBAR production Injectors, every flow declared at zero.

    Build spec step 4 requires exactly this state -- reactors off, Injectors
    declared at zero -- so that config, clock and client are proved before any
    reactor stoichiometry is layered on. `desiredFlowRates` is zero everywhere;
    `maxFlowRates` carries generous headroom from `reactor_params.yaml`, since
    a ceiling cannot be raised after `/start` (guardrail 5) while an oversized
    one costs nothing.

    THE METHANOL PLANT IS THE REV E ADDITION, and it is the one module here
    whose absence would have forced a config rebuild. Rev E section 2.1 puts a
    carbon plant in front of the fermenter -- CO2 + 3H2 -> CH3OH + H2O over
    Cu/ZnO/Al2O3 -- because yeast is a heterotroph and CO2 plus electricity is
    the only scalable carbon source on Mars. It is not a new BioSim module
    class: it is an `Injector` drawing the CO2 that `VCCR` scrubs and the H2
    that `OGS` makes, which is the same hydrogen stream `CRS` used to take.

    IT IS ALSO THE HABITAT'S ONLY HYDROGEN SINK AT REV E, because
    `crs_power_setpoint` goes to zero. `OGS` produces H2 from power and water
    alone and never throttles itself, so while this Injector sits at its
    declared zero there is no sink at all and `H2_Store` fills monotonically --
    `Store.add()` then discards the excess silently (CLAUDE.md guardrails 7 and
    16). `h2_store_capacity` is sized for that full-mission zero-sink case
    rather than for the steady state, which is what makes the gap between
    `/start` and control.py opening this Injector survivable instead of a race.

    Flows are declared generously for the same reason. Where a `[REFINE]`
    question could resolve either way, **both** paths are declared at zero so
    the answer can be selected over REST rather than forcing a config rebuild:

    * Spirulina gets **both** a grey and a dirty water producer. Zarrouk medium
      runs at pH ~9.5-10, so its effluent is not directly recoverable as grey
      water; whether MARSBAR models a closed internal recycle plus makeup or
      hands off to `DirtyWaterStore` with a treatment penalty is unresolved.
    * Cultured meat gets both as well -- its medium recycle fraction is the
      driving parameter for mass and water and must be swept as a range
      (Rev E section 11 item 4 asks for 0.0-0.9).

    Yeast draws O2 from `O2_Store`, the same tank the crew's habitat injector
    draws from. That contention is real and belongs in the ledger: build spec
    7.4 requires the O2 buffer be verified never negative under an EVA-heavy
    profile. Under Rev E it is also much larger than the crew's own draw --
    Rev E section 8.3: "The food system consumes more oxygen than the crew do,
    and also supplies all of it."
    """
    gas = _reactor("reactor_gas_flow_headroom")
    water = _reactor("reactor_water_flow_headroom")
    solid = _reactor("reactor_solid_flow_headroom")
    power = _reactor("reactor_power_flow_headroom")

    def off(resource: str, direction: str, target: str, ceiling: float) -> FlowSpec:
        """A declared-but-inactive flow: desired 0, max at headroom."""
        if direction == "consumer":
            return consumes(resource, target, desired=0, maximum=ceiling)  # type: ignore[arg-type]
        return produces(resource, target, desired=0, maximum=ceiling)  # type: ignore[arg-type]

    yeast = FlowModuleSpec(
        kind="Injector",
        module_name=YEAST_REACTOR,
        # Its carbon arrives as methanol, which BioSim cannot hold, so its
        # products have no matching input here and must be synthesized.
        synthesizes_outputs=True,
        flows=(
            off("power", "consumer", REACTOR_POWER_STORE, power),
            off("potableWater", "consumer", POTABLE_WATER_STORE, water),
            off("greyWater", "producer", GREY_WATER_STORE, water),
            off("dirtyWater", "producer", DIRTY_WATER_STORE, water),
            off("nitrogen", "consumer", NITROGEN_STORE, gas),
            off("O2", "consumer", O2_STORE, gas),
            off("CO2", "producer", CO2_STORE, gas),
            off("food", "producer", FOOD_STORE, solid),
            # RETAINED AT ZERO, NO LONGER THE FEEDSTOCK. Rev E section 7.2
            # deletes the dryWaste-to-substrate path outright: the whole
            # net-new waste stream is ~0.26 kg dry/sol, worth ~170 kcal for
            # 1.0 kW, a 0.8% return against the methanol route's ~8%. "Dry
            # waste is a mineral and CO2 recovery stream, not a feedstock."
            # The consumer stays declared because a ceiling cannot be added
            # after /start (guardrail 5) and an unused one costs nothing.
            off("dryWaste", "consumer", DRY_WASTE_STORE, solid),
            # NEW AT REV E: the mineralization residue. Fractionation leaves
            # ash, nucleic acid, unextracted lipid and the mandatory 25%
            # protein bleed (Rev E sections 2.3 and 2.5), all of which route to
            # the section 7.3 wet-air oxidation loop. BioSim has no mineral
            # resource, so dryWaste is where that mass lands.
            off("dryWaste", "producer", DRY_WASTE_STORE, solid),
        ),
    )

    spirulina = FlowModuleSpec(
        kind="Injector",
        module_name=SPIRULINA_REACTOR,
        # Its carbon arrives as methanol, which BioSim cannot hold, so its
        # products have no matching input here and must be synthesized.
        synthesizes_outputs=True,
        flows=(
            off("power", "consumer", PBR_POWER_STORE, power),
            off("potableWater", "consumer", POTABLE_WATER_STORE, water),
            off("greyWater", "producer", GREY_WATER_STORE, water),
            off("dirtyWater", "producer", DIRTY_WATER_STORE, water),
            off("nitrogen", "consumer", NITROGEN_STORE, gas),
            # SET HERE RATHER THAN OVER REST, and it is the only pair in
            # MARSBAR that has to be. These two are the only reactor flows
            # whose endpoint is a SimEnvironment rather than a Store, and
            # BioSim's REST API cannot update them at all -- see CLAUDE.md
            # guardrail 18. `scenario.py` passes the design-point rates in;
            # they default to zero so step 4's "Injectors declared at zero"
            # state is unchanged.
            produces("O2", PBR_ENV, desired=spirulina_o2_mol_per_tick, maximum=gas),
            consumes("CO2", PBR_ENV, desired=spirulina_co2_mol_per_tick, maximum=gas),
            off("food", "producer", FOOD_STORE, solid),
        ),
    )

    cultured_meat = FlowModuleSpec(
        kind="Injector",
        module_name=CULTURED_MEAT_REACTOR,
        # Its carbon arrives as methanol, which BioSim cannot hold, so its
        # products have no matching input here and must be synthesized.
        synthesizes_outputs=True,
        flows=(
            off("power", "consumer", REACTOR_POWER_STORE, power),
            off("potableWater", "consumer", POTABLE_WATER_STORE, water),
            off("greyWater", "producer", GREY_WATER_STORE, water),
            off("dirtyWater", "producer", DIRTY_WATER_STORE, water),
            off("nitrogen", "consumer", NITROGEN_STORE, gas),
            # NEW AT REV E, and it runs the opposite way to every other
            # reactor's nitrogen flow. The amino-acid feed (Rev E section 5:
            # 0.14 kg/sol from surplus yeast protein) carries more nitrogen
            # than the cells build into protein, so this reactor is a nitrogen
            # SOURCE -- real mammalian culture excretes the excess as ammonia.
            # Without this producer the closure check sees nitrogen in and none
            # out, and the surplus would have to be silently dropped.
            off("nitrogen", "producer", NITROGEN_STORE, gas),
            off("O2", "consumer", O2_STORE, gas),
            off("CO2", "producer", CO2_STORE, gas),
            off("food", "consumer", FOOD_STORE, solid),
            off("food", "producer", FOOD_STORE, solid),
        ),
    )

    # Rev E section 2.1's carbon plant. CO2 + 3H2 -> CH3OH + H2O.
    #
    # Methanol itself has NO BioSim resource type and none can be added after
    # /start, so the product does not appear in this Injector's flows at all --
    # the Python layer owns that inventory, including Rev E section 8.2's
    # 2.6 kg/sol contingency stockpile, and the writeup has to say so rather
    # than let a reader assume the simulator is tracking it. What BioSim does
    # see is the CO2 and H2 drawn down and the product water returned.
    #
    # The electrolyser is deliberately absent here too: that is BioSim's OGS,
    # already declared in _eclss() and already power-driven, and its
    # ogs_power_setpoint is now derived from THIS plant's hydrogen demand
    # rather than from crew O2 demand. The 27.5 kg O2/sol it co-produces is
    # what deletes the dedicated OGA (Rev E section 8.3).
    methanol_plant = FlowModuleSpec(
        kind="Injector",
        module_name=METHANOL_PLANT,
        # Its carbon arrives as methanol, which BioSim cannot hold, so its
        # products have no matching input here and must be synthesized.
        synthesizes_outputs=True,
        flows=(
            off("power", "consumer", REACTOR_POWER_STORE, power),
            # Condensed out of the reactor effluent -- one of the few genuinely
            # clean water streams in Rev E section 8.4's table, so it returns
            # to potable rather than to grey or dirty.
            off("potableWater", "producer", POTABLE_WATER_STORE, water),
            off("CO2", "consumer", CO2_STORE, gas),
            # THE HYDROGEN REDIRECT THAT IS THE WHOLE POINT OF REV E, and it
            # required the project's SECOND sanctioned Java change to be
            # expressible at all (CLAUDE.md guardrail 17, Mario's call
            # 2026-08-10). Declaring this element used to fail at /start with
            # `ClassCastException: Injector cannot be cast to H2Consumer`,
            # because `ResourceMover` implemented the entire H2 machinery --
            # definitions, malfunction and reset handling, getters, and real
            # transport in tick() -- while omitting `H2Consumer`/`H2Producer`
            # from its `implements` clause. Re-verify after any merge from
            # scottbell/biosim; a merge will silently revert it and this
            # element is what fails first.
            off("H2", "consumer", H2_STORE, gas),
        ),
    )

    # Rev E section 7.3's wet-air oxidation loop, and the habitat's only
    # internal carbon source besides the crew and the reactors. Rev E section
    # 7.2 states its purpose exactly: "dry waste is a mineral and CO2 recovery
    # stream, not a feedstock." Modelled for its minerals until 2026-08-11 and
    # its CO2 dropped, which left the habitat consuming 29.2 kg CO2/sol against
    # 27.7 produced -- visible in BioSim as the methanol plant at 73% and the
    # photobioreactor starved outright.
    mineral_recovery = FlowModuleSpec(
        kind="Injector",
        module_name=MINERAL_RECOVERY,
        # Oxidation turns solid organic carbon into gaseous CO2, which is a
        # conversion and not a transfer, so it needs the synthesis flag for the
        # same reason every reactor does.
        synthesizes_outputs=True,
        flows=(
            off("power", "consumer", REACTOR_POWER_STORE, power),
            off("potableWater", "producer", POTABLE_WATER_STORE, water),
            off("nitrogen", "producer", NITROGEN_STORE, gas),
            off("CO2", "producer", CO2_STORE, gas),
            off("dryWaste", "consumer", DRY_WASTE_STORE, solid),
        ),
    )

    return (yeast, spirulina, cultured_meat, methanol_plant, mineral_recovery)


# --------------------------------------------------------------------------- #
# Grow bay
# --------------------------------------------------------------------------- #


def _biomass_ps() -> BiomassPSSpec:
    """The aeroponic grow bay, breathing `Grow_Bay_Environment`.

    Both a potable and a grey water consumer are schema-required. MARSBAR's
    intent is grey water as the primary supply with potable as a smaller
    top-up -- aeroponic misting needs cleaner water than raw grey water, and
    reuse over fresh draw is the sustainability story (build spec 7.1). That
    split is a setpoint policy for control.py; the ceilings here are equal so
    neither path is structurally capped.

    `autoHarvestAndReplant` is left at the schema default so BioSim manages the
    crop cycle until control.py takes over staggered harvest scheduling.
    """
    water_ceiling = _size("biomass_ps_water_ceiling")
    air_ceiling = _size("biomass_ps_air_ceiling")
    return BiomassPSSpec(
        module_name=BIOMASS_PS,
        shelves=(
            ShelfSpec(crop_type="LETTUCE", crop_area_m2=_size("lettuce_shelf_area")),
            ShelfSpec(crop_type="TOMATO", crop_area_m2=_size("tomato_shelf_area")),
        ),
        flows=(
            consumes(
                "power",
                GROW_BAY_POWER_STORE,
                desired=_size("grow_bay_power_setpoint"),
                maximum=_size("power_generation_ceiling"),
            ),
            consumes("potableWater", POTABLE_WATER_STORE, desired=water_ceiling),
            consumes("greyWater", GREY_WATER_STORE, desired=water_ceiling),
            consumes("air", GROW_BAY_ENV, desired=air_ceiling),
            produces("dirtyWater", DIRTY_WATER_STORE, desired=water_ceiling),
            produces("biomass", BIOMASS_STORE, desired=_size("biomass_ps_biomass_ceiling")),
            produces("air", GROW_BAY_ENV, desired=air_ceiling),
        ),
    )


# --------------------------------------------------------------------------- #
# Crew
# --------------------------------------------------------------------------- #


def _activity(
    name: str, hours_key: str, intensity_key: str, *, eva_group: str | None = None
) -> ScheduleActivity:
    return ScheduleActivity(
        name=name,
        length_hours=integer_constant(_SCHEDULE, hours_key),
        intensity=integer_constant(_SCHEDULE, intensity_key),
        eva_crew_group=eva_group,
    )


def _eva_specialist_schedule() -> tuple[ScheduleActivity, ...]:
    return (
        _activity("sleep", "eva_specialist_sleep_hours", "eva_specialist_sleep_intensity"),
        _activity(
            "meal-hygiene",
            "eva_specialist_meal_hygiene_hours",
            "eva_specialist_meal_hygiene_intensity",
        ),
        _activity("EVA-prep", "eva_specialist_eva_prep_hours", "eva_specialist_eva_prep_intensity"),
        # The one activity that detaches the crew member to EVA_Crew_Group, so
        # respiration is charged to EVA_Environment instead of the habitat.
        _activity(
            "EVA", "eva_specialist_eva_hours", "eva_specialist_eva_intensity", eva_group=EVA_CREW
        ),
        _activity(
            "EVA-recovery",
            "eva_specialist_eva_recovery_hours",
            "eva_specialist_eva_recovery_intensity",
        ),
        _activity(
            "IVA-nominal",
            "eva_specialist_iva_nominal_hours",
            "eva_specialist_iva_nominal_intensity",
        ),
    )


def _food_labor_schedule() -> tuple[ScheduleActivity, ...]:
    return (
        _activity("sleep", "food_labor_sleep_hours", "food_labor_sleep_intensity"),
        _activity(
            "meal-hygiene", "food_labor_meal_hygiene_hours", "food_labor_meal_hygiene_intensity"
        ),
        _activity("food-system-labor", "food_labor_work_hours", "food_labor_work_intensity"),
        _activity(
            "IVA-nominal", "food_labor_iva_nominal_hours", "food_labor_iva_nominal_intensity"
        ),
        _activity("exercise", "food_labor_exercise_hours", "food_labor_exercise_intensity"),
    )


def _general_iva_schedule() -> tuple[ScheduleActivity, ...]:
    return (
        _activity("sleep", "general_iva_sleep_hours", "general_iva_sleep_intensity"),
        _activity(
            "meal-hygiene", "general_iva_meal_hygiene_hours", "general_iva_meal_hygiene_intensity"
        ),
        _activity("IVA-nominal", "general_iva_work_hours", "general_iva_work_intensity"),
        _activity("exercise", "general_iva_exercise_hours", "general_iva_exercise_intensity"),
    )


def _crew_members() -> tuple[CrewPersonSpec, ...]:
    """15 crew across three schedule roles.

    Each schedule is integer-hour blocks summing to 24 ticks, which drifts
    0.66 h/sol against the 24.66 h sol. Build spec section 2 accepts and
    documents that rather than attempting a 25-tick schedule: BioSim has no
    circadian biology for the drift to corrupt.
    """
    age = constant(_SCHEDULE, "placeholder_crew_age")
    weight = constant(_SCHEDULE, "placeholder_crew_weight")

    roles = (
        (
            "EVA",
            integer_constant(_SCHEDULE, "eva_specialist_crew_count"),
            _eva_specialist_schedule(),
        ),
        (
            "FoodLabor",
            integer_constant(_SCHEDULE, "food_system_labor_crew_count"),
            _food_labor_schedule(),
        ),
        ("IVA", integer_constant(_SCHEDULE, "general_iva_crew_count"), _general_iva_schedule()),
    )

    members: list[CrewPersonSpec] = []
    for role_name, count, schedule in roles:
        for index in range(1, count + 1):
            members.append(
                CrewPersonSpec(
                    name=f"{role_name}_Crew_{index}",
                    age=age,
                    weight_kg=weight,
                    sex="FEMALE" if len(members) % 2 else "MALE",
                    schedule=schedule,
                )
            )
    return tuple(members)


def _crew_groups() -> tuple[CrewGroupSpec, ...]:
    """The habitat crew, plus a resource-only EVA group.

    `EVA_Crew_Group` declares no members. It exists so EVA activities have a
    group -- and therefore an environment -- to charge respiration to, exactly
    as `minihab.biosim` uses it. Duplicating the crew into it would double-count
    them.

    Air flow rates are **zero on purpose**, matching every `CrewGroup` in
    `minihab.biosim`. A crew group's air elements do not drive respiration:
    `CrewPerson` reads `getAirConsumerDefinition().getEnvironments()[0]` and
    then operates directly on that environment's O2 and CO2 stores. The
    elements only name which atmosphere the group breathes.
    """
    water_ceiling = _size("crew_potable_water_ceiling")
    food_ceiling = _size("crew_food_ceiling")
    waste_ceiling = _size("crew_waste_ceiling")
    air_flow = _size("crew_air_flow")

    def flows(environment: str) -> tuple[FlowSpec, ...]:
        return (
            consumes("potableWater", POTABLE_WATER_STORE, desired=water_ceiling),
            consumes("air", environment, desired=air_flow),
            consumes("food", FOOD_STORE, desired=food_ceiling),
            produces("dirtyWater", DIRTY_WATER_STORE, desired=waste_ceiling),
            produces("greyWater", GREY_WATER_STORE, desired=waste_ceiling),
            produces("air", environment, desired=air_flow),
            produces("dryWaste", DRY_WASTE_STORE, desired=waste_ceiling),
        )

    return (
        CrewGroupSpec(module_name=HABITAT_CREW, flows=flows(HABITAT_ENV), members=_crew_members()),
        CrewGroupSpec(module_name=EVA_CREW, flows=flows(EVA_ENV)),
    )


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def build_marsbar_spec(
    clock: MissionClock | None = None,
    spirulina_co2_mol_per_tick: float = 0.0,
    spirulina_o2_mol_per_tick: float = 0.0,
    pbr_co2_injection_mol_per_tick: float = 0.0,
) -> MissionSpec:
    """Build MARSBAR's habitat configuration.

    `clock` supplies the sol length (every environment's `dayLength`) and the
    tick length (`Globals/@tickLength`). Both must come from `MissionClock` --
    it is the single owner of time conversion, and no other module may contain
    the literal `24` or `24.66` (CLAUDE.md guardrail 2).

    The two spirulina rates are the ONLY setpoints this builder accepts, and
    they are here because BioSim's REST API cannot set them: they are the only
    reactor flows whose endpoint is a `SimEnvironment` rather than a `Store`,
    and an environment's gas sub-store is not reachable through
    `SimulationController.findModule()` (CLAUDE.md guardrail 18). Everything
    else MARSBAR drives is set at runtime by `scenario.py`. Both default to
    zero, so step 4's "every Injector declared at zero" state is unchanged.
    """
    clock = MissionClock() if clock is None else clock

    return MissionSpec(
        globals=GlobalsSpec(
            tick_length=clock.tick_hours,
            # Non-negotiable. BioSim's driver otherwise free-runs on a
            # background thread and there is no REST pause/resume endpoint to
            # recover with, so the Python control loop would race an autonomous
            # ticker (CLAUDE.md guardrail 11).
            start_paused=True,
            crews_to_watch=(HABITAT_CREW,),
            # Let the run continue past crew death: MARSBAR needs the full
            # 12,330-tick ledger even from a scenario that fails, and build spec
            # step 4 expects the crew to starve predictably rather than to end
            # the simulation.
            run_till_crew_death=False,
            driver_stutter_length=0,
            comment=(
                "MARSBAR - Ambrosia Space, NASA Deep Space Food Challenge 'Mars to Table'. "
                "Generated by marsbar_biosim.config; do not edit by hand."
            ),
            author="Ambrosia Space",
        ),
        environments=_environments(clock),
        power_buses=_power_buses(),
        stores=_stores(),
        flow_modules=(
            *_eclss(),
            *_gas_routing_injectors(pbr_co2_injection_mol_per_tick),
            *_reactor_injectors(spirulina_co2_mol_per_tick, spirulina_o2_mol_per_tick),
        ),
        dehumidifiers=_dehumidifiers(),
        crew_groups=_crew_groups(),
        biomass_modules=(_biomass_ps(),),
    )
