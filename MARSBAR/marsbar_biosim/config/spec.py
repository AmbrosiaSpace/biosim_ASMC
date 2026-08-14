"""Frozen dataclasses describing a BioSim mission topology.

These types know nothing about XML -- they describe *what* the habitat is made
of, and `xml_builder.py` turns that into BioSim's serialisation. The split
matters because BioSim's XML has several constraints that are invisible in the
document itself (schema-mandated child ordering, globally unique module names,
references that resolve to declared modules); keeping the topology in plain
dataclasses lets the builder enforce all of them in one place.

Units follow BioSim's own conventions throughout (`doc/users_manual.md`
"Units and Conventions"):

| Resource                                   | Unit         |
|--------------------------------------------|--------------|
| power                                       | watts (W)    |
| potable / grey / dirty water                | liters (L)   |
| air, O2, CO2, H2, nitrogen, methane, vapor  | moles (mol)  |
| biomass, food, dry waste                    | kilograms    |
| environment volume, airlock volume          | liters (L)   |

Flow rates are all *per tick*, and one tick is one Earth hour (CLAUDE.md
guardrail 1). Per-sol quantities must be divided down by `MissionClock` before
they reach any field here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

# --------------------------------------------------------------------------- #
# Resources and module kinds
# --------------------------------------------------------------------------- #

ResourceType = Literal[
    "power",
    "potableWater",
    "greyWater",
    "dirtyWater",
    "water",
    "air",
    "H2",
    "nitrogen",
    "methane",
    "O2",
    "CO2",
    "light",
    "biomass",
    "food",
    "dryWaste",
]
"""The resource flavours BioSim moves between modules and stores.

`water` is BioSim's undifferentiated water resource (only `FoodProcessor`
produces it); the three graded water resources are separate flavours.
"""

Direction = Literal["consumer", "producer"]

FlowModuleKind = Literal[
    "OGS",
    "VCCR",
    "CRS",
    "CDRS",
    "Pyrolizer",
    "WaterRS",
    "Dehumidifier",
    "Fan",
    "Injector",
    "Accumulator",
    "PowerPS",
    "Incinerator",
    "FoodProcessor",
]
"""Module kinds whose whole configuration is a set of resource flows.

Deliberately one dataclass (`FlowModuleSpec`) rather than thirteen identical
ones: what actually differs between an `OGS` and a `VCCR` is *which* flows are
required and *what order* their elements go in, and both of those live in
`xml_builder`'s per-kind ordering table, which is the only place that can
enforce them.
"""

StoreKind = Literal[
    "O2Store",
    "CO2Store",
    "H2Store",
    "NitrogenStore",
    "MethaneStore",
    "PotableWaterStore",
    "GreyWaterStore",
    "DirtyWaterStore",
    "PowerStore",
    "DryWasteStore",
    "FoodStore",
    "BiomassStore",
]

CropType = Literal[
    "DRY_BEAN",
    "LETTUCE",
    "PEANUT",
    "RICE",
    "SOYBEAN",
    "SWEET_POTATO",
    "TOMATO",
    "WHEAT",
    "WHITE_POTATO",
]
"""The nine crops `BiomassPS` can grow (`etc/schema/simulation/Food.xsd`).

BioSim has no aeroponic-greens or novel-crop type; MARSBAR's grow bay is
expressed in these terms and the Python nutrition layer re-describes the
harvest (build spec section 6).
"""

Sex = Literal["MALE", "FEMALE"]
GenerationType = Literal["SOLAR", "NUCLEAR", "STATE_MACHINE"]


# --------------------------------------------------------------------------- #
# Flows
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class FlowSpec:
    """One consumer or producer connection on a module.

    BioSim models each connection as parallel arrays: `connections[i]` is fed at
    `desired_rates[i]`, capped at `max_rates[i]`. All three must be the same
    length, which is checked here rather than left to the schema (the schema
    types them as independent lists and would accept a mismatch).

    `max_rates` is a hard ceiling BioSim never exceeds; `desired_rates` is the
    setpoint, and is what MARSBAR rewrites over REST every tick. Declaring a
    reactor at `desired=0` with non-zero `max` is how build spec step 4 gets
    "Injectors declared at zero" without having to restart the run to raise a
    ceiling later (CLAUDE.md guardrail 5).
    """

    resource: ResourceType
    direction: Direction
    connections: tuple[str, ...]
    max_rates: tuple[float, ...]
    desired_rates: tuple[float, ...]

    def __post_init__(self) -> None:
        if not self.connections:
            raise ValueError(f"{self.resource} {self.direction}: needs at least one connection")
        if len(self.max_rates) != len(self.connections):
            raise ValueError(
                f"{self.resource} {self.direction}: {len(self.connections)} connections but "
                f"{len(self.max_rates)} max_rates"
            )
        if len(self.desired_rates) != len(self.connections):
            raise ValueError(
                f"{self.resource} {self.direction}: {len(self.connections)} connections but "
                f"{len(self.desired_rates)} desired_rates"
            )
        for rate in (*self.max_rates, *self.desired_rates):
            if rate < 0:
                raise ValueError(
                    f"{self.resource} {self.direction}: negative flow rate {rate} "
                    "(schema type is nonNegativeFloat)"
                )
        for desired, maximum in zip(self.desired_rates, self.max_rates, strict=True):
            if desired > maximum:
                raise ValueError(
                    f"{self.resource} {self.direction}: desired rate {desired} exceeds max "
                    f"{maximum}; BioSim would silently clamp it"
                )

    @property
    def key(self) -> tuple[ResourceType, Direction]:
        return (self.resource, self.direction)


def consumes(
    resource: ResourceType,
    inputs: str | tuple[str, ...],
    *,
    desired: float,
    maximum: float | None = None,
) -> FlowSpec:
    """A single-connection consumer flow. `maximum` defaults to `desired`."""
    connections = (inputs,) if isinstance(inputs, str) else inputs
    ceiling = desired if maximum is None else maximum
    return FlowSpec(
        resource=resource,
        direction="consumer",
        connections=connections,
        max_rates=(ceiling,) * len(connections),
        desired_rates=(desired,) * len(connections),
    )


def produces(
    resource: ResourceType,
    outputs: str | tuple[str, ...],
    *,
    desired: float,
    maximum: float | None = None,
) -> FlowSpec:
    """A single-connection producer flow. `maximum` defaults to `desired`."""
    connections = (outputs,) if isinstance(outputs, str) else outputs
    ceiling = desired if maximum is None else maximum
    return FlowSpec(
        resource=resource,
        direction="producer",
        connections=connections,
        max_rates=(ceiling,) * len(connections),
        desired_rates=(desired,) * len(connections),
    )


def _check_unique_flows(module_name: str, flows: tuple[FlowSpec, ...]) -> None:
    """Every (resource, direction) may appear at most once per module.

    The schema declares each consumer/producer child with `maxOccurs="1"`, so a
    duplicate is invalid XML; catching it here names the offending module.
    """
    seen: set[tuple[ResourceType, Direction]] = set()
    for flow in flows:
        if flow.key in seen:
            raise ValueError(
                f"{module_name}: duplicate {flow.resource} {flow.direction}; "
                "the schema allows at most one per module"
            )
        seen.add(flow.key)


# --------------------------------------------------------------------------- #
# Modules
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class FlowModuleSpec:
    """A module configured entirely by its resource flows.

    `kind` selects both the XML element name and the schema's child ordering for
    it -- see `xml_builder._ELEMENT_ORDER`.
    """

    kind: FlowModuleKind
    module_name: str
    flows: tuple[FlowSpec, ...]
    generation_type: GenerationType | None = None
    """`PowerPS` only: SOLAR / NUCLEAR / STATE_MACHINE."""
    upper_power_generation: float | None = None
    """`PowerPS` only: generation ceiling in watts."""
    implementation: str | None = None
    synthesizes_outputs: bool = False
    """Let this module's producers push their configured rate rather than only
    what its consumers gathered.

    A `ResourceMover` is ordinarily a transport module -- for every resource it
    does `producer.push(consumer.gather())` -- so it moves a resource between
    stores and can never create one. That is right for plumbing and wrong for a
    reactor, whose products are by definition not its inputs: a producer with no
    matching consumer silently pushes 0.0 forever.

    Setting this declares that the module's inputs are accounted for OUTSIDE
    BioSim, so its outputs may be synthesized at the configured rate. MARSBAR's
    four production Injectors set it, because their carbon arrives as methanol
    and BioSim has no representation for methanol at all. Every transport
    Injector leaves it False and is unaffected.

    Requires the `synthesizesOutputs` attribute added to `InjectorType` in this
    fork -- CLAUDE.md guardrail 20, and the project's THIRD sanctioned Java
    change. Unlike guardrails 15 and 17 this is new functionality rather than a
    missed wiring-up, so a merge from upstream will not merely revert it, it
    will make the config fail schema validation."""
    """`VCCR` (DETAILED/LINEAR) and `WaterRS` (NORMAL/LINEAR) only."""

    def __post_init__(self) -> None:
        _check_unique_flows(self.module_name, self.flows)
        if self.kind != "PowerPS" and (
            self.generation_type is not None or self.upper_power_generation is not None
        ):
            raise ValueError(f"{self.module_name}: power generation attributes are PowerPS-only")
        if self.implementation is not None and self.kind not in ("VCCR", "WaterRS"):
            raise ValueError(f"{self.module_name}: 'implementation' is a VCCR/WaterRS attribute")


@dataclass(frozen=True)
class StoreSpec:
    """A resource store. Stores hold level and capacity; they have no flows.

    `Store.add()` silently discards anything above `capacity` while incrementing
    an `overflow` counter (CLAUDE.md guardrail 7), so capacities are a mass-
    ledger concern, not just a sizing convenience: an undersized store loses
    mass without raising.
    """

    kind: StoreKind
    module_name: str
    capacity: float
    level: float
    crop_type: CropType | None = None
    """`FoodStore` / `BiomassStore` only."""

    def __post_init__(self) -> None:
        if self.capacity < 0:
            raise ValueError(f"{self.module_name}: negative capacity {self.capacity}")
        if self.level < 0:
            raise ValueError(f"{self.module_name}: negative level {self.level}")
        if self.level > self.capacity:
            raise ValueError(
                f"{self.module_name}: level {self.level} exceeds capacity {self.capacity}; "
                "BioSim would discard the excess at t=0"
            )
        if self.crop_type is not None and self.kind not in ("FoodStore", "BiomassStore"):
            raise ValueError(f"{self.module_name}: 'crop_type' is a Food/BiomassStore attribute")


@dataclass(frozen=True)
class PercentageInitialization:
    """Atmosphere composition as fractions of `total_pressure_kpa`."""

    total_pressure_kpa: float
    o2_percentage: float
    co2_percentage: float
    nitrogen_percentage: float
    water_percentage: float
    other_percentage: float


@dataclass(frozen=True)
class MoleInitialization:
    """Atmosphere composition as absolute moles of each species."""

    o2_moles: float
    co2_moles: float
    nitrogen_moles: float
    water_moles: float
    other_moles: float


@dataclass(frozen=True)
class EnvironmentSpec:
    """A `SimEnvironment` -- an atmosphere other modules breathe into and out of.

    Every optional attribute left as `None` is simply omitted from the XML so
    BioSim's own schema default applies. That is deliberate: emitting a number
    asserts we chose it, and an unsourced number that looks chosen is exactly
    the failure mode CLAUDE.md's "no magic numbers" standard exists to prevent.

    `day_length_hours` is the sol length and must come from
    `MissionClock.sol_hours` -- it is the only place outside `clock.py` that
    legitimately needs it (CLAUDE.md guardrail 2).
    """

    module_name: str
    initial_volume_l: float
    day_length_hours: float
    initialization: PercentageInitialization | MoleInitialization | None = None
    leak_rate: float | None = None
    hour_of_day_start: float | None = None
    max_lumens: float | None = None
    airlock_volume_l: float | None = None
    dangerous_oxygen_threshold: float | None = None

    def __post_init__(self) -> None:
        if self.initial_volume_l <= 0:
            raise ValueError(f"{self.module_name}: initial_volume_l must be positive")
        if self.day_length_hours <= 0:
            raise ValueError(f"{self.module_name}: day_length_hours must be positive")


@dataclass(frozen=True)
class ScheduleActivity:
    """One block of a crew member's day.

    `intensity` drives BioSim's crew metabolism, and its O2 term is **cubic**:
    `V_O2 = 0.223804 + 5.64e-7*(30*I+15)^3*60` L/h. Sleep at I=0 is 0.5 g O2/h;
    EVA at I=4 is 119 g O2/h. Naive intensity assignment overstates the O2 loop
    by roughly 4x at MARSBAR's EVA cadence, so these values are a calibration
    result, not a guess (CLAUDE.md guardrail 9, build spec section 3).

    Setting `eva_crew_group` marks the block as an EVA: the activity is
    serialised with `xsi:type="EVAActivityType"` and the crew member's
    respiration is charged to that group's environment instead of the habitat.
    """

    name: str
    length_hours: int
    intensity: int
    eva_crew_group: str | None = None

    def __post_init__(self) -> None:
        if self.length_hours < 0:
            raise ValueError(f"activity {self.name!r}: negative length {self.length_hours}")
        if self.intensity < 0:
            raise ValueError(f"activity {self.name!r}: negative intensity {self.intensity}")


@dataclass(frozen=True)
class CrewPersonSpec:
    name: str
    age: float
    weight_kg: float
    sex: Sex
    schedule: tuple[ScheduleActivity, ...]
    arrival_date: int | None = None
    departure_date: int | None = None

    def __post_init__(self) -> None:
        if not self.schedule:
            raise ValueError(f"{self.name}: schedule needs at least one activity")

    @property
    def scheduled_hours(self) -> int:
        return sum(activity.length_hours for activity in self.schedule)


@dataclass(frozen=True)
class CrewGroupSpec:
    """A `CrewGroup`. All seven flow elements are schema-required.

    A group with no `members` is a resource-only group -- the shape
    `minihab.biosim` uses for `EVA_Crew_Group`, which exists so that EVA
    activities have an environment to charge respiration to without duplicating
    the crew themselves.
    """

    module_name: str
    flows: tuple[FlowSpec, ...]
    members: tuple[CrewPersonSpec, ...] = ()
    is_death_enabled: bool | None = None

    def __post_init__(self) -> None:
        _check_unique_flows(self.module_name, self.flows)


@dataclass(frozen=True)
class ShelfSpec:
    """One crop shelf inside a `BiomassPS`.

    `start_tick` staggers plantings so harvests do not all land on the same
    sol -- the scheduling `control.py` will drive later (build spec section 6).
    """

    crop_type: CropType
    crop_area_m2: float
    start_tick: int | None = None

    def __post_init__(self) -> None:
        if self.crop_area_m2 <= 0:
            raise ValueError(f"shelf {self.crop_type}: crop_area_m2 must be positive")


@dataclass(frozen=True)
class BiomassPSSpec:
    """The crop growth module. All seven flow elements are schema-required.

    `power_consumer` is the aggregate draw *including* LED lighting; BioSim has
    no separate lighting element, which is why grow-bay lighting shows up as a
    power number rather than a `light` flow (build spec 7.8).
    """

    module_name: str
    shelves: tuple[ShelfSpec, ...]
    flows: tuple[FlowSpec, ...]
    auto_harvest_and_replant: bool | None = None
    is_death_enabled: bool | None = None

    def __post_init__(self) -> None:
        _check_unique_flows(self.module_name, self.flows)


@dataclass(frozen=True)
class PowerBusSpec:
    """A `PowerPS` generator feeding its own dedicated `PowerStore`.

    Separate buses per subsystem are what make a per-subsystem power breakdown
    fall out of the run for free, which build spec 7.8 asks for and the
    submission is scored on. Expands to two modules at build time.
    """

    store_name: str
    generator_name: str
    capacity_w: float
    level_w: float
    generation_w: float
    generation_type: GenerationType = "NUCLEAR"
    upper_power_generation_w: float | None = None

    def store(self) -> StoreSpec:
        return StoreSpec(
            kind="PowerStore",
            module_name=self.store_name,
            capacity=self.capacity_w,
            level=self.level_w,
        )

    def generator(self) -> FlowModuleSpec:
        return FlowModuleSpec(
            kind="PowerPS",
            module_name=self.generator_name,
            flows=(produces("power", self.store_name, desired=self.generation_w),),
            generation_type=self.generation_type,
            upper_power_generation=self.upper_power_generation_w,
        )


# --------------------------------------------------------------------------- #
# The mission
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class GlobalsSpec:
    """BioSim's `<Globals>` block.

    `start_paused` defaults to `True` and should stay that way. BioSim's driver
    otherwise free-runs on a background thread, ticking on its own between REST
    calls, and there is no pause/resume endpoint to recover with -- a fresh
    `default.biosim` run advanced ~230 ticks during nothing but GETs
    (CLAUDE.md guardrail 11). A control loop racing an autonomous driver
    produces a plausible, wrong ledger.

    `tick_length` must be 1.0: `Plant.java` never calls `getTickLength()` and
    divides by a hardcoded `24f` in 14 places, while `CrewPerson.java` honours
    it in 8, so any other value desynchronises crops from crew silently
    (CLAUDE.md guardrail 1). It is threaded from `MissionClock.tick_hours`
    rather than written here.
    """

    tick_length: float
    start_paused: bool = True
    crews_to_watch: tuple[str, ...] = ()
    plants_to_watch: tuple[str, ...] = ()
    run_till_n: int | None = None
    run_till_crew_death: bool | None = None
    run_till_plant_death: bool | None = None
    driver_stutter_length: int | None = None
    comment: str | None = None
    author: str | None = None

    def __post_init__(self) -> None:
        if self.tick_length <= 0:
            raise ValueError(f"tick_length must be positive, got {self.tick_length}")


@dataclass(frozen=True)
class MissionSpec:
    """A complete BioSim configuration, ready for `build_xml()`.

    Nothing here is validated against BioSim's schema; that is
    `xml_builder.build_xml()` (structure, names, references) followed by
    `validate.validate_against_schema()` (the XSD itself).
    """

    globals: GlobalsSpec
    environments: tuple[EnvironmentSpec, ...] = ()
    power_buses: tuple[PowerBusSpec, ...] = ()
    stores: tuple[StoreSpec, ...] = ()
    flow_modules: tuple[FlowModuleSpec, ...] = ()
    crew_groups: tuple[CrewGroupSpec, ...] = ()
    biomass_modules: tuple[BiomassPSSpec, ...] = ()
    dehumidifiers: tuple[FlowModuleSpec, ...] = field(default=())
    """Kept separate only for readability at the call site; `Dehumidifier` is an
    ordinary `FlowModuleSpec` and is built exactly like `flow_modules`."""

    def all_flow_modules(self) -> tuple[FlowModuleSpec, ...]:
        generators = tuple(bus.generator() for bus in self.power_buses)
        return (*self.flow_modules, *self.dehumidifiers, *generators)

    def all_stores(self) -> tuple[StoreSpec, ...]:
        return (*self.stores, *(bus.store() for bus in self.power_buses))
