"""`MissionSpec` -> BioSim initialisation XML.

This module is programmatic (`xml.etree.ElementTree` plus per-module-kind
ordering tables) rather than template-driven, and that is a deliberate design
decision rather than a style preference. Three constraints on BioSim's XML are
invisible in the document itself, and every one of them fails *silently*:

1. **Child elements are `xsd:sequence`, not `xsd:choice`/`xsd:all`.** Every
   consumer/producer element inside a module must appear in the exact order the
   schema declares, and **the order differs per module kind** -- an `Injector`
   goes power -> water -> air -> gases -> biomass -> food -> dryWaste, but a
   `CrewGroup` leads with `potableWaterConsumer`, a `BiomassPS` leads with its
   `shelf` elements, and a `Fan` puts `powerConsumer` *between* its air
   consumer and producer. A template author has no structural reason to know
   this, and a reordered template diff looks harmless.

2. **`moduleName` is globally unique across the whole document.**
   `BiosimInitSchema.xsd` declares `xsd:unique` (`nameIsKey`) with selector
   `.//*` -- not per module kind, not per category. One registry, not several.

3. **Element names are not consistently cased.** An `Injector`'s light element
   is `LightConsumer` (capital L) while a `PowerPS`'s is `lightConsumer`. Worse,
   `SimulationInitializer.configureSimBioModule()` switches on the literal
   string `"lightConsumer"` and has **no default case**, so an `Injector`'s
   `LightConsumer` validates against the schema and is then silently discarded
   by the server. The ordering tables below carry the exact spelling per kind so
   this can never be typed by hand.

The builder also checks something the XSD cannot: **referential integrity.**
`xsd:unique` guarantees names are unique but not that references resolve, and
BioSim handles the two directions asymmetrically --
`SimulationInitializer.getInputs()` raises `IllegalArgumentException` on an
unknown name, but `getOutputs()` does not null-check at all, so a typo'd
`outputs=` silently yields a null output that surfaces much later as a
`NullPointerException` or a quietly missing flow. Every connection name and
every `evaCrewGroup` is therefore resolved against the name registry here,
before any XML is returned.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator

from marsbar_biosim.config.spec import (
    BiomassPSSpec,
    CrewGroupSpec,
    CrewPersonSpec,
    Direction,
    EnvironmentSpec,
    FlowModuleKind,
    FlowModuleSpec,
    FlowSpec,
    GlobalsSpec,
    MissionSpec,
    MoleInitialization,
    PercentageInitialization,
    ResourceType,
    StoreKind,
    StoreSpec,
)

BIOSIM_NS = "http://www.traclabs.com/biosim"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


class ConfigBuildError(Exception):
    """A `MissionSpec` that cannot be serialised into valid BioSim XML."""


class DuplicateModuleNameError(ConfigBuildError):
    """Two modules share a `moduleName`.

    Violates `BiosimInitSchema.xsd`'s document-wide `nameIsKey` constraint, and
    would make `BiosimInitializer.getModule()` resolve references to whichever
    module happened to register last.
    """


class UnknownModuleReferenceError(ConfigBuildError):
    """A flow connection or `evaCrewGroup` names a module that is not declared."""


class MissingRequiredFlowError(ConfigBuildError):
    """A module omits a flow element the schema declares `minOccurs="1"`."""


# --------------------------------------------------------------------------- #
# Schema-declared child ordering, one table per module kind.
#
# Each entry is (element name, resource, direction, required). Order is the
# schema's `xsd:sequence` order, copied element-for-element from the XSD named
# in the comment. Do not sort these, do not share them between kinds, and do
# not "fix" the inconsistent casing -- it is what BioSim parses.
# --------------------------------------------------------------------------- #

_FlowElement = tuple[str, ResourceType, Direction, bool]

# etc/schema/simulation/Framework.xsd -- InjectorType / AccumulatorType.
# Note `LightConsumer`: schema-valid but silently ignored by the server (see
# module docstring). MARSBAR never emits one.
_GENERIC_MOVER_ORDER: tuple[_FlowElement, ...] = (
    ("powerConsumer", "power", "consumer", False),
    ("powerProducer", "power", "producer", False),
    ("potableWaterConsumer", "potableWater", "consumer", False),
    ("potableWaterProducer", "potableWater", "producer", False),
    ("greyWaterConsumer", "greyWater", "consumer", False),
    ("greyWaterProducer", "greyWater", "producer", False),
    ("dirtyWaterConsumer", "dirtyWater", "consumer", False),
    ("dirtyWaterProducer", "dirtyWater", "producer", False),
    ("airConsumer", "air", "consumer", False),
    ("airProducer", "air", "producer", False),
    ("H2Consumer", "H2", "consumer", False),
    ("H2Producer", "H2", "producer", False),
    ("nitrogenConsumer", "nitrogen", "consumer", False),
    ("nitrogenProducer", "nitrogen", "producer", False),
    ("O2Consumer", "O2", "consumer", False),
    ("O2Producer", "O2", "producer", False),
    ("CO2Consumer", "CO2", "consumer", False),
    ("CO2Producer", "CO2", "producer", False),
    ("LightConsumer", "light", "consumer", False),
    ("biomassConsumer", "biomass", "consumer", False),
    ("biomassProducer", "biomass", "producer", False),
    ("foodConsumer", "food", "consumer", False),
    ("foodProducer", "food", "producer", False),
    ("dryWasteConsumer", "dryWaste", "consumer", False),
    ("dryWasteProducer", "dryWaste", "producer", False),
)

_ELEMENT_ORDER: dict[FlowModuleKind, tuple[_FlowElement, ...]] = {
    "Injector": _GENERIC_MOVER_ORDER,
    "Accumulator": _GENERIC_MOVER_ORDER,
    # etc/schema/simulation/Air.xsd
    "OGS": (
        ("powerConsumer", "power", "consumer", True),
        ("potableWaterConsumer", "potableWater", "consumer", True),
        ("O2Producer", "O2", "producer", True),
        ("H2Producer", "H2", "producer", True),
    ),
    "VCCR": (
        ("powerConsumer", "power", "consumer", True),
        ("airConsumer", "air", "consumer", True),
        ("airProducer", "air", "producer", True),
        ("CO2Producer", "CO2", "producer", True),
    ),
    "CRS": (
        ("powerConsumer", "power", "consumer", True),
        ("CO2Consumer", "CO2", "consumer", True),
        ("H2Consumer", "H2", "consumer", True),
        ("potableWaterProducer", "potableWater", "producer", True),
        ("methaneProducer", "methane", "producer", True),
    ),
    "CDRS": (
        ("powerConsumer", "power", "consumer", True),
        ("greyWaterConsumer", "greyWater", "consumer", True),
        ("greyWaterProducer", "greyWater", "producer", True),
        ("airConsumer", "air", "consumer", True),
        ("airProducer", "air", "producer", True),
        ("CO2Producer", "CO2", "producer", True),
    ),
    "Pyrolizer": (
        ("powerConsumer", "power", "consumer", True),
        ("methaneConsumer", "methane", "consumer", True),
        ("H2Producer", "H2", "producer", True),
        ("dryWasteProducer", "dryWaste", "producer", True),
    ),
    # etc/schema/simulation/Water.xsd
    "WaterRS": (
        ("powerConsumer", "power", "consumer", True),
        ("dirtyWaterConsumer", "dirtyWater", "consumer", True),
        ("greyWaterConsumer", "greyWater", "consumer", True),
        ("potableWaterProducer", "potableWater", "producer", True),
    ),
    # etc/schema/simulation/Environment.xsd -- note Dehumidifier has NO
    # powerConsumer (unlike Fan), and Fan's powerConsumer sits between its air
    # consumer and producer.
    "Dehumidifier": (
        ("airConsumer", "air", "consumer", True),
        ("dirtyWaterProducer", "dirtyWater", "producer", True),
    ),
    "Fan": (
        ("airConsumer", "air", "consumer", True),
        ("powerConsumer", "power", "consumer", True),
        ("airProducer", "air", "producer", True),
    ),
    # etc/schema/simulation/Power.xsd -- lowercase `lightConsumer` here.
    "PowerPS": (
        ("powerProducer", "power", "producer", True),
        ("lightConsumer", "light", "consumer", False),
    ),
    # etc/schema/simulation/Waste.xsd
    "Incinerator": (
        ("powerConsumer", "power", "consumer", True),
        ("O2Consumer", "O2", "consumer", True),
        ("dryWasteConsumer", "dryWaste", "consumer", True),
        ("CO2Producer", "CO2", "producer", True),
    ),
    # etc/schema/simulation/Food.xsd
    "FoodProcessor": (
        ("powerConsumer", "power", "consumer", True),
        ("biomassConsumer", "biomass", "consumer", True),
        ("foodProducer", "food", "producer", True),
        ("dryWasteProducer", "dryWaste", "producer", True),
        ("waterProducer", "water", "producer", True),
    ),
}

# etc/schema/simulation/Crew.xsd -- CrewGroupType. `crewPerson` children follow.
_CREW_GROUP_ORDER: tuple[_FlowElement, ...] = (
    ("potableWaterConsumer", "potableWater", "consumer", True),
    ("airConsumer", "air", "consumer", True),
    ("foodConsumer", "food", "consumer", True),
    ("dirtyWaterProducer", "dirtyWater", "producer", True),
    ("greyWaterProducer", "greyWater", "producer", True),
    ("airProducer", "air", "producer", True),
    ("dryWasteProducer", "dryWaste", "producer", True),
)

# etc/schema/simulation/Food.xsd -- BiomassPSType. `shelf` children come FIRST.
_BIOMASS_PS_ORDER: tuple[_FlowElement, ...] = (
    ("powerConsumer", "power", "consumer", True),
    ("potableWaterConsumer", "potableWater", "consumer", True),
    ("greyWaterConsumer", "greyWater", "consumer", True),
    ("airConsumer", "air", "consumer", True),
    ("dirtyWaterProducer", "dirtyWater", "producer", True),
    ("biomassProducer", "biomass", "producer", True),
    ("airProducer", "air", "producer", True),
)

# Which `<SimBioModules>` category each module kind is declared under. The
# category elements themselves are `xsd:all` (any order), but a module in the
# wrong category is simply never created -- `crawlSimModules()` dispatches on
# the category name.
_FLOW_MODULE_CATEGORY: dict[FlowModuleKind, str] = {
    "OGS": "air",
    "VCCR": "air",
    "CRS": "air",
    "CDRS": "air",
    "Pyrolizer": "air",
    "WaterRS": "water",
    "Dehumidifier": "environment",
    "Fan": "environment",
    "Injector": "framework",
    "Accumulator": "framework",
    "PowerPS": "power",
    "Incinerator": "waste",
    "FoodProcessor": "food",
}

_STORE_CATEGORY: dict[StoreKind, str] = {
    "O2Store": "air",
    "CO2Store": "air",
    "H2Store": "air",
    "NitrogenStore": "air",
    "MethaneStore": "air",
    "PotableWaterStore": "water",
    "GreyWaterStore": "water",
    "DirtyWaterStore": "water",
    "PowerStore": "power",
    "DryWasteStore": "waste",
    "FoodStore": "food",
    "BiomassStore": "food",
}

# `<SimBioModules>` is xsd:all, so this order is cosmetic -- fixed only so the
# output is stable and diffable.
_CATEGORY_ORDER = ("environment", "air", "water", "power", "food", "waste", "crew", "framework")


# --------------------------------------------------------------------------- #
# Serialisation helpers
# --------------------------------------------------------------------------- #


def _num(value: float) -> str:
    """Render a float for an XML attribute, dropping a pointless `.0`."""
    if value == int(value):
        return str(int(value))
    return str(value)


def _rates(values: Iterable[float]) -> str:
    """Render a `floatList` attribute (space-separated)."""
    return " ".join(_num(v) for v in values)


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _element(parent: ET.Element, tag: str) -> ET.Element:
    return ET.SubElement(parent, f"{{{BIOSIM_NS}}}{tag}")


def _set_optional(element: ET.Element, name: str, value: float | bool | int | None) -> None:
    """Set an attribute only when a value was actually chosen.

    Omitting means BioSim's schema default applies. That is preferable to
    writing the default out: an emitted number reads as a decision someone made
    and can be cited, and MARSBAR's sourcing standard treats it that way.
    """
    if value is None:
        return
    element.set(name, _bool(value) if isinstance(value, bool) else _num(value))


# --------------------------------------------------------------------------- #
# Name registry and reference checking
# --------------------------------------------------------------------------- #


def _iter_module_names(spec: MissionSpec) -> Iterator[str]:
    for environment in spec.environments:
        yield environment.module_name
    for store in spec.all_stores():
        yield store.module_name
    for module in spec.all_flow_modules():
        yield module.module_name
    for crew_group in spec.crew_groups:
        yield crew_group.module_name
    for biomass in spec.biomass_modules:
        yield biomass.module_name


def _build_name_registry(spec: MissionSpec) -> set[str]:
    registry: set[str] = set()
    for name in _iter_module_names(spec):
        if not name:
            raise ConfigBuildError("every module needs a non-empty moduleName")
        if name in registry:
            raise DuplicateModuleNameError(
                f"duplicate moduleName {name!r}: BiosimInitSchema.xsd declares moduleName "
                "unique across the entire document (nameIsKey), not just per module kind"
            )
        registry.add(name)
    return registry


def _iter_references(spec: MissionSpec) -> Iterator[tuple[str, str, str]]:
    """Yield `(referrer, what, referenced_name)` for every cross-module link."""

    def from_flows(owner: str, flows: tuple[FlowSpec, ...]) -> Iterator[tuple[str, str, str]]:
        for flow in flows:
            what = f"{flow.resource} {flow.direction}"
            for connection in flow.connections:
                yield (owner, what, connection)

    for module in spec.all_flow_modules():
        yield from from_flows(module.module_name, module.flows)
    for biomass in spec.biomass_modules:
        yield from from_flows(biomass.module_name, biomass.flows)
    for crew_group in spec.crew_groups:
        yield from from_flows(crew_group.module_name, crew_group.flows)
        for member in crew_group.members:
            for activity in member.schedule:
                if activity.eva_crew_group is not None:
                    yield (
                        crew_group.module_name,
                        f"evaCrewGroup on activity {activity.name!r} of {member.name!r}",
                        activity.eva_crew_group,
                    )


def _check_references(spec: MissionSpec, registry: set[str]) -> None:
    for referrer, what, name in _iter_references(spec):
        if name not in registry:
            raise UnknownModuleReferenceError(
                f"{referrer}: {what} references undeclared module {name!r}. "
                "BioSim resolves inputs and outputs asymmetrically -- an unknown "
                "`inputs` raises at startup, but an unknown `outputs` is not "
                "null-checked and fails silently later."
            )


# --------------------------------------------------------------------------- #
# Flow elements
# --------------------------------------------------------------------------- #


def _append_flows(
    parent: ET.Element,
    module_name: str,
    flows: tuple[FlowSpec, ...],
    order: tuple[_FlowElement, ...],
) -> None:
    """Emit `flows` as children of `parent`, in the schema's declared order.

    Anything the ordering table does not mention is rejected rather than
    dropped: a flow the schema has no slot for (say a `foodProducer` on a
    `Dehumidifier`) is a modelling mistake, and silently omitting it would
    produce a config that runs and quietly does less than intended.
    """
    by_key = {flow.key: flow for flow in flows}
    known = {(resource, direction) for _, resource, direction, _ in order}
    for key in by_key:
        if key not in known:
            resource, direction = key
            raise ConfigBuildError(
                f"{module_name}: no schema slot for a {resource} {direction} on this module kind"
            )

    for tag, resource, direction, required in order:
        flow = by_key.get((resource, direction))
        if flow is None:
            if required:
                raise MissingRequiredFlowError(
                    f"{module_name}: schema requires a <{tag}> element ({resource} {direction})"
                )
            continue
        child = _element(parent, tag)
        child.set("inputs" if direction == "consumer" else "outputs", " ".join(flow.connections))
        child.set("maxFlowRates", _rates(flow.max_rates))
        child.set("desiredFlowRates", _rates(flow.desired_rates))


# --------------------------------------------------------------------------- #
# Per-module-kind builders
# --------------------------------------------------------------------------- #


def _build_environment(parent: ET.Element, environment: EnvironmentSpec) -> None:
    element = _element(parent, "SimEnvironment")
    element.set("moduleName", environment.module_name)
    element.set("initialVolume", _num(environment.initial_volume_l))
    element.set("dayLength", _num(environment.day_length_hours))
    _set_optional(element, "leakRate", environment.leak_rate)
    _set_optional(element, "hourOfDayStart", environment.hour_of_day_start)
    _set_optional(element, "maxLumens", environment.max_lumens)
    _set_optional(element, "airlockVolume", environment.airlock_volume_l)
    _set_optional(element, "dangerousOxygenThreshold", environment.dangerous_oxygen_threshold)

    initialization = environment.initialization
    if isinstance(initialization, PercentageInitialization):
        child = _element(element, "percentageInitialization")
        child.set("totalPressure", _num(initialization.total_pressure_kpa))
        child.set("o2Percentage", _num(initialization.o2_percentage))
        child.set("co2Percentage", _num(initialization.co2_percentage))
        child.set("nitrogenPercentage", _num(initialization.nitrogen_percentage))
        child.set("waterPercentage", _num(initialization.water_percentage))
        child.set("otherPercentage", _num(initialization.other_percentage))
    elif isinstance(initialization, MoleInitialization):
        child = _element(element, "moleInitialization")
        child.set("initialO2Moles", _num(initialization.o2_moles))
        child.set("initialCO2Moles", _num(initialization.co2_moles))
        child.set("initialNitrogenMoles", _num(initialization.nitrogen_moles))
        child.set("initialWaterMoles", _num(initialization.water_moles))
        child.set("initialOtherMoles", _num(initialization.other_moles))


def _build_store(parent: ET.Element, store: StoreSpec) -> None:
    element = _element(parent, store.kind)
    element.set("moduleName", store.module_name)
    element.set("capacity", _num(store.capacity))
    element.set("level", _num(store.level))
    if store.crop_type is not None:
        element.set("cropType", store.crop_type)


def _build_flow_module(parent: ET.Element, module: FlowModuleSpec) -> None:
    element = _element(parent, module.kind)
    element.set("moduleName", module.module_name)
    if module.generation_type is not None:
        element.set("generationType", module.generation_type)
    if module.upper_power_generation is not None:
        element.set("upperPowerGeneration", _num(module.upper_power_generation))
    if module.implementation is not None:
        element.set("implementation", module.implementation)
    if module.synthesizes_outputs:
        # Only emitted when true, so a transport Injector's XML is byte-identical
        # to what it was before the attribute existed.
        element.set("synthesizesOutputs", "true")
    _append_flows(element, module.module_name, module.flows, _ELEMENT_ORDER[module.kind])


def _build_crew_person(parent: ET.Element, person: CrewPersonSpec) -> None:
    element = _element(parent, "crewPerson")
    element.set("name", person.name)
    element.set("age", _num(person.age))
    element.set("weight", _num(person.weight_kg))
    element.set("sex", person.sex)
    _set_optional(element, "arrivalDate", person.arrival_date)
    _set_optional(element, "departureDate", person.departure_date)

    schedule = _element(element, "schedule")
    for activity in person.schedule:
        child = _element(schedule, "activity")
        child.set("name", activity.name)
        child.set("length", str(activity.length_hours))
        child.set("intensity", str(activity.intensity))
        if activity.eva_crew_group is not None:
            # `xsi:type` substitution, exactly as `minihab.biosim` writes it.
            # The value is an unprefixed QName resolved in the default
            # namespace, which is the BioSim namespace throughout this document.
            child.set(f"{{{XSI_NS}}}type", "EVAActivityType")
            child.set("evaCrewGroup", activity.eva_crew_group)


def _build_crew_group(parent: ET.Element, crew_group: CrewGroupSpec) -> None:
    element = _element(parent, "CrewGroup")
    element.set("moduleName", crew_group.module_name)
    if crew_group.is_death_enabled is not None:
        element.set("isDeathEnabled", _bool(crew_group.is_death_enabled))
    _append_flows(element, crew_group.module_name, crew_group.flows, _CREW_GROUP_ORDER)
    for person in crew_group.members:
        _build_crew_person(element, person)


def _build_biomass_ps(parent: ET.Element, biomass: BiomassPSSpec) -> None:
    element = _element(parent, "BiomassPS")
    element.set("moduleName", biomass.module_name)
    if biomass.auto_harvest_and_replant is not None:
        element.set("autoHarvestAndReplant", _bool(biomass.auto_harvest_and_replant))
    if biomass.is_death_enabled is not None:
        element.set("isDeathEnabled", _bool(biomass.is_death_enabled))
    # `shelf` elements precede every flow element in BiomassPSType's sequence.
    for shelf in biomass.shelves:
        child = _element(element, "shelf")
        child.set("cropType", shelf.crop_type)
        child.set("cropArea", _num(shelf.crop_area_m2))
        _set_optional(child, "startTick", shelf.start_tick)
    _append_flows(element, biomass.module_name, biomass.flows, _BIOMASS_PS_ORDER)


def _build_globals(parent: ET.Element, globals_spec: GlobalsSpec) -> None:
    element = _element(parent, "Globals")
    element.set("tickLength", _num(globals_spec.tick_length))
    element.set("startPaused", _bool(globals_spec.start_paused))
    if globals_spec.crews_to_watch:
        element.set("crewsToWatch", " ".join(globals_spec.crews_to_watch))
    if globals_spec.plants_to_watch:
        element.set("plantsToWatch", " ".join(globals_spec.plants_to_watch))
    _set_optional(element, "runTillN", globals_spec.run_till_n)
    _set_optional(element, "runTillCrewDeath", globals_spec.run_till_crew_death)
    _set_optional(element, "runTillPlantDeath", globals_spec.run_till_plant_death)
    _set_optional(element, "driverStutterLength", globals_spec.driver_stutter_length)
    # GlobalsType's sequence is comment, then author.
    if globals_spec.comment is not None:
        _element(element, "comment").text = globals_spec.comment
    if globals_spec.author is not None:
        _element(element, "author").text = globals_spec.author


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def build_xml(spec: MissionSpec) -> str:
    """Serialise a `MissionSpec` into BioSim initialisation XML.

    Raises `ConfigBuildError` (or a subclass) before returning anything if the
    spec would produce XML BioSim cannot faithfully load. Passing here does not
    prove schema validity -- run `validate.validate_against_schema()` on the
    result, which is the only XSD check in the pipeline that reports anything
    (BioSim's own parser installs a `DefaultHandler`, whose `error()` is a
    no-op, so the server silently accepts schema-invalid configs).
    """
    registry = _build_name_registry(spec)
    _check_references(spec, registry)

    ET.register_namespace("", BIOSIM_NS)
    ET.register_namespace("xsi", XSI_NS)

    root = ET.Element(f"{{{BIOSIM_NS}}}biosim")
    _build_globals(root, spec.globals)

    sim_modules = _element(root, "SimBioModules")
    categories: dict[str, ET.Element] = {}

    def category(name: str) -> ET.Element:
        if name not in categories:
            categories[name] = _element(sim_modules, name)
        return categories[name]

    for environment in spec.environments:
        _build_environment(category("environment"), environment)
    for store in spec.all_stores():
        _build_store(category(_STORE_CATEGORY[store.kind]), store)
    for module in spec.all_flow_modules():
        _build_flow_module(category(_FLOW_MODULE_CATEGORY[module.kind]), module)
    for biomass in spec.biomass_modules:
        _build_biomass_ps(category("food"), biomass)
    for crew_group in spec.crew_groups:
        _build_crew_group(category("crew"), crew_group)

    # Reorder the category children into _CATEGORY_ORDER. `SimBioModulesType` is
    # xsd:all so this is cosmetic, but a stable document makes config diffs
    # between mission variants readable.
    ordered = sorted(sim_modules, key=lambda child: _CATEGORY_ORDER.index(_local_name(child.tag)))
    sim_modules[:] = ordered

    ET.indent(root, space="\t")
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
