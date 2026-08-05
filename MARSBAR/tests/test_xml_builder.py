"""Tests for `marsbar_biosim.config.xml_builder`.

These target the constraints that fail *silently* -- schema-mandated child
ordering, document-wide name uniqueness, unresolved references, and the
inconsistent element casing between module kinds. Each of those produces a
config that looks fine and behaves wrong, which is why they are unit-tested
against hand-built specs rather than left to the end-to-end check in
`test_config_marsbar.py`.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from marsbar_biosim.config.spec import (
    BiomassPSSpec,
    CrewGroupSpec,
    CrewPersonSpec,
    EnvironmentSpec,
    FlowModuleSpec,
    FlowSpec,
    GlobalsSpec,
    MissionSpec,
    PowerBusSpec,
    ScheduleActivity,
    ShelfSpec,
    StoreSpec,
    consumes,
    produces,
)
from marsbar_biosim.config.validate import validate_against_schema
from marsbar_biosim.config.xml_builder import (
    ConfigBuildError,
    DuplicateModuleNameError,
    MissingRequiredFlowError,
    UnknownModuleReferenceError,
    build_xml,
)

BIOSIM_NS = "http://www.traclabs.com/biosim"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


def _globals() -> GlobalsSpec:
    return GlobalsSpec(tick_length=1.0)


def _local_names(element: ET.Element) -> list[str]:
    return [child.tag.rsplit("}", 1)[-1] for child in element]


def _find(xml_text: str, tag: str) -> ET.Element:
    """Find the single element with local name `tag` in the generated XML."""
    root = ET.fromstring(xml_text)
    found = root.find(f".//{{{BIOSIM_NS}}}{tag}")
    assert found is not None, f"<{tag}> not found in generated XML"
    return found


# --------------------------------------------------------------------------- #
# Child ordering -- the constraint a template could not enforce
# --------------------------------------------------------------------------- #


def test_injector_children_render_in_schema_order_not_input_order() -> None:
    """An Injector's children must follow InjectorType's xsd:sequence
    regardless of the order they were specified in."""
    scrambled = FlowModuleSpec(
        kind="Injector",
        module_name="Scrambled_Injector",
        flows=(
            produces("dryWaste", "Dry_Waste_Store", desired=1),
            consumes("CO2", "CO2_Store", desired=1),
            consumes("power", "Power_Store", desired=1),
            produces("O2", "Habitat", desired=1),
            consumes("potableWater", "Potable_Water_Store", desired=1),
        ),
    )
    spec = MissionSpec(
        globals=_globals(),
        environments=(EnvironmentSpec("Habitat", 1000, 24.66),),
        stores=(
            StoreSpec("PowerStore", "Power_Store", 100, 100),
            StoreSpec("CO2Store", "CO2_Store", 100, 0),
            StoreSpec("PotableWaterStore", "Potable_Water_Store", 100, 100),
            StoreSpec("DryWasteStore", "Dry_Waste_Store", 100, 0),
        ),
        flow_modules=(scrambled,),
    )

    injector = _find(build_xml(spec), "Injector")
    assert _local_names(injector) == [
        "powerConsumer",
        "potableWaterConsumer",
        "O2Producer",
        "CO2Consumer",
        "dryWasteProducer",
    ]


def test_crew_group_ordering_differs_from_the_generic_injector_ordering() -> None:
    """CrewGroupType leads with potableWaterConsumer and interleaves producers
    differently from InjectorType -- the reason ordering is per module kind."""
    spec = _minimal_crew_spec()
    crew_group = _find(build_xml(spec), "CrewGroup")
    assert _local_names(crew_group) == [
        "potableWaterConsumer",
        "airConsumer",
        "foodConsumer",
        "dirtyWaterProducer",
        "greyWaterProducer",
        "airProducer",
        "dryWasteProducer",
        "crewPerson",
    ]


def test_biomass_ps_shelves_precede_every_flow_element() -> None:
    """BiomassPSType declares `shelf` first in its sequence; emitting shelves
    after the flows would be schema-invalid."""
    spec = MissionSpec(
        globals=_globals(),
        environments=(EnvironmentSpec("Grow_Bay", 1000, 24.66),),
        stores=(
            StoreSpec("PowerStore", "Power_Store", 100, 100),
            StoreSpec("PotableWaterStore", "Potable_Water_Store", 100, 100),
            StoreSpec("GreyWaterStore", "Grey_Water_Store", 100, 0),
            StoreSpec("DirtyWaterStore", "Dirty_Water_Store", 100, 0),
            StoreSpec("BiomassStore", "Biomass_Store", 100, 0),
        ),
        biomass_modules=(
            BiomassPSSpec(
                module_name="Grow_Bay_Biomass",
                shelves=(
                    ShelfSpec("LETTUCE", 10),
                    ShelfSpec("TOMATO", 10),
                ),
                flows=(
                    produces("air", "Grow_Bay", desired=1),
                    produces("biomass", "Biomass_Store", desired=1),
                    produces("dirtyWater", "Dirty_Water_Store", desired=1),
                    consumes("air", "Grow_Bay", desired=1),
                    consumes("greyWater", "Grey_Water_Store", desired=1),
                    consumes("potableWater", "Potable_Water_Store", desired=1),
                    consumes("power", "Power_Store", desired=1),
                ),
            ),
        ),
    )
    biomass = _find(build_xml(spec), "BiomassPS")
    assert _local_names(biomass) == [
        "shelf",
        "shelf",
        "powerConsumer",
        "potableWaterConsumer",
        "greyWaterConsumer",
        "airConsumer",
        "dirtyWaterProducer",
        "biomassProducer",
        "airProducer",
    ]


def test_fan_puts_power_consumer_between_its_air_consumer_and_producer() -> None:
    """FanType's sequence is airConsumer, powerConsumer, airProducer -- power
    is NOT first, unlike almost every other module kind."""
    spec = MissionSpec(
        globals=_globals(),
        environments=(
            EnvironmentSpec("Room_A", 1000, 24.66),
            EnvironmentSpec("Room_B", 1000, 24.66),
        ),
        stores=(StoreSpec("PowerStore", "Power_Store", 100, 100),),
        flow_modules=(
            FlowModuleSpec(
                kind="Fan",
                module_name="A_to_B_Fan",
                flows=(
                    consumes("power", "Power_Store", desired=50),
                    consumes("air", "Room_A", desired=100),
                    produces("air", "Room_B", desired=100),
                ),
            ),
        ),
    )
    fan = _find(build_xml(spec), "Fan")
    assert _local_names(fan) == ["airConsumer", "powerConsumer", "airProducer"]


def test_power_ps_light_consumer_is_lowercase() -> None:
    """`PowerPS` spells it `lightConsumer` while `Injector` spells it
    `LightConsumer`. The Java switch in
    SimulationInitializer.configureSimBioModule() matches only the lowercase
    form and has no default case, so getting this wrong is silently ignored
    rather than rejected."""
    spec = MissionSpec(
        globals=_globals(),
        environments=(EnvironmentSpec("Habitat", 1000, 24.66),),
        stores=(StoreSpec("PowerStore", "Power_Store", 100, 100),),
        flow_modules=(
            FlowModuleSpec(
                kind="PowerPS",
                module_name="Solar_Array",
                generation_type="SOLAR",
                flows=(
                    produces("power", "Power_Store", desired=1000),
                    consumes("light", "Habitat", desired=1),
                ),
            ),
        ),
    )
    power_ps = _find(build_xml(spec), "PowerPS")
    assert _local_names(power_ps) == ["powerProducer", "lightConsumer"]


# --------------------------------------------------------------------------- #
# Name uniqueness and referential integrity
# --------------------------------------------------------------------------- #


def test_duplicate_module_name_raises_even_across_different_module_kinds() -> None:
    """`nameIsKey` selects `.//*` document-wide, so a store and an environment
    may not share a name either."""
    spec = MissionSpec(
        globals=_globals(),
        environments=(EnvironmentSpec("Shared_Name", 1000, 24.66),),
        stores=(StoreSpec("PowerStore", "Shared_Name", 100, 100),),
    )
    with pytest.raises(DuplicateModuleNameError, match="Shared_Name"):
        build_xml(spec)


def test_flow_referencing_an_undeclared_module_raises() -> None:
    """The XSD enforces name uniqueness but not that references resolve, and
    BioSim's getOutputs() does not null-check at all."""
    spec = MissionSpec(
        globals=_globals(),
        stores=(StoreSpec("PowerStore", "Power_Store", 100, 100),),
        flow_modules=(
            FlowModuleSpec(
                kind="Injector",
                module_name="Typo_Injector",
                flows=(consumes("power", "Powr_Store", desired=1),),
            ),
        ),
    )
    with pytest.raises(UnknownModuleReferenceError, match="Powr_Store"):
        build_xml(spec)


def test_eva_crew_group_reference_is_checked_too() -> None:
    """`evaCrewGroup` is a cross-module reference like any other."""
    spec = _minimal_crew_spec(eva_group="No_Such_Group")
    with pytest.raises(UnknownModuleReferenceError, match="No_Such_Group"):
        build_xml(spec)


# --------------------------------------------------------------------------- #
# Required and impossible flows
# --------------------------------------------------------------------------- #


def test_omitting_a_schema_required_flow_raises_naming_the_element() -> None:
    spec = MissionSpec(
        globals=_globals(),
        environments=(EnvironmentSpec("Habitat", 1000, 24.66),),
        stores=(StoreSpec("DirtyWaterStore", "Dirty_Water_Store", 100, 0),),
        dehumidifiers=(
            FlowModuleSpec(
                kind="Dehumidifier",
                module_name="Broken_Dehumidifier",
                flows=(consumes("air", "Habitat", desired=100),),
            ),
        ),
    )
    with pytest.raises(MissingRequiredFlowError, match="dirtyWaterProducer"):
        build_xml(spec)


def test_flow_with_no_schema_slot_on_that_module_kind_raises() -> None:
    """A Dehumidifier has no powerConsumer in the schema (unlike a Fan), so
    asking for one is a modelling mistake rather than something to drop."""
    spec = MissionSpec(
        globals=_globals(),
        environments=(EnvironmentSpec("Habitat", 1000, 24.66),),
        stores=(
            StoreSpec("DirtyWaterStore", "Dirty_Water_Store", 100, 0),
            StoreSpec("PowerStore", "Power_Store", 100, 100),
        ),
        dehumidifiers=(
            FlowModuleSpec(
                kind="Dehumidifier",
                module_name="Powered_Dehumidifier",
                flows=(
                    consumes("air", "Habitat", desired=100),
                    produces("dirtyWater", "Dirty_Water_Store", desired=100),
                    consumes("power", "Power_Store", desired=50),
                ),
            ),
        ),
    )
    with pytest.raises(ConfigBuildError, match="no schema slot"):
        build_xml(spec)


# --------------------------------------------------------------------------- #
# EVA activities
# --------------------------------------------------------------------------- #


def test_eva_activity_renders_xsi_type_attribute_and_crew_group() -> None:
    xml_text = build_xml(_minimal_crew_spec(eva_group="EVA_Crew_Group"))
    root = ET.fromstring(xml_text)
    activities = root.findall(f".//{{{BIOSIM_NS}}}activity")
    eva = [a for a in activities if a.get("name") == "EVA"]
    assert len(eva) == 1
    assert eva[0].get(f"{{{XSI_NS}}}type") == "EVAActivityType"
    assert eva[0].get("evaCrewGroup") == "EVA_Crew_Group"
    # The xsi prefix must be declared, or the type reference is unresolvable.
    assert 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"' in xml_text


def test_non_eva_activities_carry_no_xsi_type() -> None:
    xml_text = build_xml(_minimal_crew_spec(eva_group="EVA_Crew_Group"))
    root = ET.fromstring(xml_text)
    sleep = [a for a in root.findall(f".//{{{BIOSIM_NS}}}activity") if a.get("name") == "sleep"]
    assert len(sleep) == 1
    assert sleep[0].get(f"{{{XSI_NS}}}type") is None


def test_eva_activity_survives_schema_validation() -> None:
    """`xsi:type` substitution is the one part of the document that depends on
    schema-aware parsing, so validate it rather than only inspecting the tree."""
    validate_against_schema(build_xml(_minimal_crew_spec(eva_group="EVA_Crew_Group")))


# --------------------------------------------------------------------------- #
# Attribute rendering
# --------------------------------------------------------------------------- #


def test_optional_attributes_are_omitted_so_schema_defaults_apply() -> None:
    """An unset optional is left out entirely rather than written at its
    default -- an emitted number reads as a decision someone made."""
    spec = MissionSpec(
        globals=_globals(),
        environments=(EnvironmentSpec("Habitat", 1000, 24.66),),
    )
    environment = _find(build_xml(spec), "SimEnvironment")
    assert environment.get("dayLength") == "24.66"
    assert environment.get("airlockVolume") is None
    assert environment.get("leakRate") is None
    assert environment.get("maxLumens") is None


def test_multi_connection_flow_renders_parallel_space_separated_lists() -> None:
    spec = MissionSpec(
        globals=_globals(),
        environments=(
            EnvironmentSpec("Room_A", 1000, 24.66),
            EnvironmentSpec("Room_B", 1000, 24.66),
        ),
        stores=(StoreSpec("O2Store", "O2_Store", 100, 100),),
        flow_modules=(
            FlowModuleSpec(
                kind="Injector",
                module_name="Split_O2_Injector",
                flows=(
                    consumes("O2", "O2_Store", desired=2),
                    FlowSpec(
                        resource="O2",
                        direction="producer",
                        connections=("Room_A", "Room_B"),
                        max_rates=(5.0, 5.0),
                        desired_rates=(1.0, 1.0),
                    ),
                ),
            ),
        ),
    )
    injector = _find(build_xml(spec), "Injector")
    producer = injector.find(f"{{{BIOSIM_NS}}}O2Producer")
    assert producer is not None
    assert producer.get("outputs") == "Room_A Room_B"
    assert producer.get("maxFlowRates") == "5 5"
    assert producer.get("desiredFlowRates") == "1 1"


# --------------------------------------------------------------------------- #
# FlowSpec / StoreSpec invariants
# --------------------------------------------------------------------------- #


def test_flow_spec_rejects_mismatched_array_lengths() -> None:
    with pytest.raises(ValueError, match="max_rates"):
        FlowSpec(
            resource="O2",
            direction="producer",
            connections=("A", "B"),
            max_rates=(1.0,),
            desired_rates=(1.0, 1.0),
        )


def test_flow_spec_rejects_desired_above_max() -> None:
    """BioSim would silently clamp to max, so a spec that asks for more than
    its ceiling is a setpoint that never takes effect."""
    with pytest.raises(ValueError, match="exceeds max"):
        consumes("power", "Power_Store", desired=100, maximum=10)


def test_store_spec_rejects_level_above_capacity() -> None:
    """`Store.add()` discards the excess silently (guardrail 7), so an
    over-filled store loses mass before tick 1."""
    with pytest.raises(ValueError, match="exceeds capacity"):
        StoreSpec("PowerStore", "Power_Store", capacity=10, level=100)


def test_module_rejects_two_flows_of_the_same_resource_and_direction() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        FlowModuleSpec(
            kind="Injector",
            module_name="Doubled_Injector",
            flows=(
                consumes("O2", "O2_Store", desired=1),
                consumes("O2", "Other_O2_Store", desired=1),
            ),
        )


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _minimal_crew_spec(eva_group: str | None = None) -> MissionSpec:
    """One habitat, one crew group with one crew member, plus the stores a
    CrewGroup's seven required flow elements have to point at."""
    schedule = [
        ScheduleActivity("sleep", 8, 0),
        ScheduleActivity("IVA-nominal", 16, 2),
    ]
    if eva_group is not None:
        schedule = [
            ScheduleActivity("sleep", 8, 0),
            ScheduleActivity("IVA-nominal", 12, 2),
            ScheduleActivity("EVA", 4, 4, eva_crew_group=eva_group),
        ]

    crew_flows = (
        consumes("potableWater", "Potable_Water_Store", desired=3),
        consumes("air", "Habitat", desired=0),
        consumes("food", "Food_Store", desired=5),
        produces("dirtyWater", "Dirty_Water_Store", desired=10),
        produces("greyWater", "Grey_Water_Store", desired=10),
        produces("air", "Habitat", desired=0),
        produces("dryWaste", "Dry_Waste_Store", desired=10),
    )
    eva_flows = (
        consumes("potableWater", "Potable_Water_Store", desired=3),
        consumes("air", "EVA_Environment", desired=0),
        consumes("food", "Food_Store", desired=5),
        produces("dirtyWater", "Dirty_Water_Store", desired=10),
        produces("greyWater", "Grey_Water_Store", desired=10),
        produces("air", "EVA_Environment", desired=0),
        produces("dryWaste", "Dry_Waste_Store", desired=10),
    )

    return MissionSpec(
        globals=_globals(),
        environments=(
            EnvironmentSpec("Habitat", 1000000, 24.66),
            EnvironmentSpec("EVA_Environment", 1000000, 24.66),
        ),
        power_buses=(PowerBusSpec("Power_Store", "Power_Source", 1000, 100, 100),),
        stores=(
            StoreSpec("PotableWaterStore", "Potable_Water_Store", 1000, 1000),
            StoreSpec("GreyWaterStore", "Grey_Water_Store", 1000, 0),
            StoreSpec("DirtyWaterStore", "Dirty_Water_Store", 1000, 0),
            StoreSpec("DryWasteStore", "Dry_Waste_Store", 1000, 0),
            StoreSpec("FoodStore", "Food_Store", 1000, 1000),
        ),
        crew_groups=(
            CrewGroupSpec(
                module_name="Habitat_Crew_Group",
                flows=crew_flows,
                members=(
                    CrewPersonSpec(
                        name="Test Crew",
                        age=35,
                        weight_kg=70,
                        sex="FEMALE",
                        schedule=tuple(schedule),
                    ),
                ),
            ),
            CrewGroupSpec(module_name="EVA_Crew_Group", flows=eva_flows),
        ),
    )
