"""Tests for MARSBAR's actual habitat configuration.

Build spec step 3's gate is that the config "validates against `etc/schema/`
and starts", and those are the two halves tested here: schema validation runs in
the default suite, and the live `/start` round-trip is marked `integration`.

The rest of the file guards decisions that cannot be changed after `/start`
without discarding a 12,330-tick run, and the guardrails that fail silently.
"""

from __future__ import annotations

import ast
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from marsbar_biosim.clock import MissionClock
from marsbar_biosim.config import build_marsbar_spec, build_xml, validate_against_schema
from marsbar_biosim.config.marsbar_spec import (
    CULTURED_MEAT_REACTOR,
    EVA_CREW,
    GROW_BAY_ENV,
    HABITAT_CREW,
    HABITAT_ENV,
    PBR_ENV,
    SPIRULINA_REACTOR,
    YEAST_REACTOR,
)

BIOSIM_NS = "http://www.traclabs.com/biosim"
_PACKAGE_DIR = Path(__file__).resolve().parents[1] / "marsbar_biosim"


@pytest.fixture(scope="module")
def marsbar_xml() -> str:
    return build_xml(build_marsbar_spec())


@pytest.fixture(scope="module")
def marsbar_root(marsbar_xml: str) -> ET.Element:
    return ET.fromstring(marsbar_xml)


def _all(root: ET.Element, tag: str) -> list[ET.Element]:
    return root.findall(f".//{{{BIOSIM_NS}}}{tag}")


def _named(root: ET.Element, tag: str, name: str) -> ET.Element:
    matches = [e for e in _all(root, tag) if e.get("moduleName") == name]
    assert len(matches) == 1, f"expected exactly one <{tag}> named {name}, found {len(matches)}"
    return matches[0]


# --------------------------------------------------------------------------- #
# Step 3's gate
# --------------------------------------------------------------------------- #


def test_marsbar_config_validates_against_the_biosim_schema(marsbar_xml: str) -> None:
    """Build spec step 3's literal gate.

    This is also the ONLY schema check anywhere in the pipeline that reports
    anything: BioSim configures a validating parser and then installs a
    `DefaultHandler` whose `error()` is a no-op, so the server itself accepts a
    schema-invalid config without complaint.
    """
    validate_against_schema(marsbar_xml)


def test_build_is_deterministic() -> None:
    """Two builds of the same spec must be byte-identical, or the run manifest's
    config hash (build spec standard 9) cannot mean anything."""
    assert build_xml(build_marsbar_spec()) == build_xml(build_marsbar_spec())


# --------------------------------------------------------------------------- #
# Guardrails that fail silently
# --------------------------------------------------------------------------- #


def test_config_starts_paused(marsbar_root: ET.Element) -> None:
    """CLAUDE.md guardrail 11. Without this BioSim's driver free-runs on a
    background thread between REST calls and there is no pause/resume endpoint
    to recover with -- the control loop would race an autonomous ticker and the
    resulting ledger would be plausible and wrong."""
    globals_element = marsbar_root.find(f"{{{BIOSIM_NS}}}Globals")
    assert globals_element is not None
    assert globals_element.get("startPaused") == "true"


def test_tick_length_is_one_hour(marsbar_root: ET.Element) -> None:
    """CLAUDE.md guardrail 1. `Plant.java` never calls `getTickLength()` and
    hardcodes `/24f` in 14 places while `CrewPerson.java` honours it in 8, so
    any other tick length desynchronises crops from crew with no error."""
    globals_element = marsbar_root.find(f"{{{BIOSIM_NS}}}Globals")
    assert globals_element is not None
    assert float(globals_element.get("tickLength", "")) == 1.0


def test_every_environment_day_length_comes_from_the_clock(marsbar_root: ET.Element) -> None:
    """Sol time is recovered by rate scaling, not by changing the tick length,
    so `dayLength` must be the sol length on every atmosphere."""
    clock = MissionClock()
    environments = _all(marsbar_root, "SimEnvironment")
    assert environments, "no SimEnvironment declared"
    for environment in environments:
        assert float(environment.get("dayLength", "")) == pytest.approx(clock.sol_hours)


def test_day_length_tracks_a_non_default_clock() -> None:
    """The sol length must actually be threaded from the clock rather than
    written as a literal that happens to match."""
    clock = MissionClock(sol_hours=30.0, tick_hours=1.0)  # type: ignore[arg-type]
    root = ET.fromstring(build_xml(build_marsbar_spec(clock)))
    for environment in _all(root, "SimEnvironment"):
        assert float(environment.get("dayLength", "")) == pytest.approx(30.0)


def test_no_module_outside_clock_contains_a_bare_sol_or_day_literal() -> None:
    """CLAUDE.md guardrail 2, enforced here rather than only by `/check`'s
    manual grep. `MissionClock` owns every time conversion; a stray `24` or
    `24.66` elsewhere is a second, silently divergent source of truth.

    Checks numeric literals via the AST rather than grepping text, so prose
    *about* the guardrail -- of which there is a lot, deliberately -- does not
    read as a violation of it.
    """
    offenders: list[str] = []
    for path in sorted(_PACKAGE_DIR.rglob("*.py")):
        if path.name == "clock.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, (int, float))
                and not isinstance(node.value, bool)
                and node.value in (24, 24.66)
            ):
                offenders.append(
                    f"{path.relative_to(_PACKAGE_DIR)}:{node.lineno}: literal {node.value}"
                )
    assert not offenders, "bare 24/24.66 outside clock.py:\n" + "\n".join(offenders)


def test_no_store_starts_above_capacity(marsbar_root: ET.Element) -> None:
    """`Store.add()` discards overflow silently while incrementing a counter
    (CLAUDE.md guardrail 7), so an over-filled store loses mass before tick 1
    and step 4's zero-overflow gate would fail for an unrelated reason."""
    for element in marsbar_root.iter():
        level, capacity = element.get("level"), element.get("capacity")
        if level is None or capacity is None:
            continue
        assert float(level) <= float(capacity), f"{element.get('moduleName')} starts over capacity"


def test_power_stores_start_below_capacity(marsbar_root: ET.Element) -> None:
    """A power store that starts full overflows on the first tick where
    generation exceeds load, which would fail step 4's zero-overflow gate for a
    reason unrelated to life support."""
    stores = _all(marsbar_root, "PowerStore")
    assert stores, "no PowerStore declared"
    for store in stores:
        assert float(store.get("level", "")) < float(store.get("capacity", ""))


def test_module_names_are_unique_across_the_whole_document(marsbar_root: ET.Element) -> None:
    """`BiosimInitSchema.xsd` declares `nameIsKey` over `.//*`, document-wide."""
    names = [e.get("moduleName") for e in marsbar_root.iter() if e.get("moduleName")]
    duplicates = {n for n in names if names.count(n) > 1}
    assert not duplicates, f"duplicate moduleNames: {sorted(duplicates)}"


# --------------------------------------------------------------------------- #
# Interconnect decisions that cannot be retrofitted
# --------------------------------------------------------------------------- #


def test_grow_bay_and_pbr_have_their_own_atmospheres(marsbar_root: ET.Element) -> None:
    """Build spec 7.3, the highest-priority interconnect. BioSim resolves
    contention for a shared resource winner-take-all in effectively random
    order, so crops, spirulina and VCCR must not draw on one CO2 pool.
    Retrofitting this means rebuilding the config from scratch (guardrail 6)."""
    names = {e.get("moduleName") for e in _all(marsbar_root, "SimEnvironment")}
    assert {HABITAT_ENV, GROW_BAY_ENV, PBR_ENV} <= names


def test_co2_reaches_the_growing_atmospheres_through_controlled_injectors(
    marsbar_root: ET.Element,
) -> None:
    """The other half of 7.3: separate atmospheres are only useful if CO2 is
    metered into them."""
    targets = set()
    for injector in _all(marsbar_root, "Injector"):
        producer = injector.find(f"{{{BIOSIM_NS}}}CO2Producer")
        if producer is not None:
            targets.update((producer.get("outputs") or "").split())
    assert {GROW_BAY_ENV, PBR_ENV} <= targets


def test_oxygen_has_a_path_from_the_store_into_the_crew_atmosphere(
    marsbar_root: ET.Element,
) -> None:
    """BioSim models no plumbing. OGS pushes O2 into `O2_Store` and nothing
    carries it to the air the crew breathe unless an Injector does -- omitting
    it is a habitat with no line from the oxygen tank."""
    targets = set()
    for injector in _all(marsbar_root, "Injector"):
        producer = injector.find(f"{{{BIOSIM_NS}}}O2Producer")
        if producer is not None:
            targets.update((producer.get("outputs") or "").split())
    assert HABITAT_ENV in targets


def test_crs_cannot_out_demand_the_habitat_carbon_supply(marsbar_root: ET.Element) -> None:
    """CRS converts CO2 to methane that BioSim can never return (its Pyrolizer
    is a stub), so it competes with the crops and the PBR for the mission's
    scarce carbon.

    CRS is power-driven: `CRS.gatherH2andCO2()` computes
    `CO2Needed = power * 0.0277778 * tickLength`. The crew respire ~13.73 mol
    CO2/tick and that is the entire carbon flux, so CRS's draw must stay below
    it -- otherwise it strips `CO2_Store` bare every tick and the CO2 injectors
    feeding the grow bay win or lose at random (guardrail 6).
    """
    crs = _named(marsbar_root, "CRS", "CRS")
    power_element = crs.find(f"{{{BIOSIM_NS}}}powerConsumer")
    assert power_element is not None
    power = float((power_element.get("desiredFlowRates") or "").split()[0])

    co2_needed = power * 0.0277778
    crew_co2_supply = 13.73
    assert co2_needed < crew_co2_supply, (
        f"CRS at {power} W draws {co2_needed:.2f} mol CO2/tick against a "
        f"{crew_co2_supply} mol/tick crew supply — it would starve the grow bay"
    )


def test_o2_injection_cannot_outrun_ogs(marsbar_root: ET.Element) -> None:
    """Total O2 injected into all atmospheres must not exceed what OGS makes,
    or `O2_Store` drains monotonically for the whole run.

    This is a regression guard. An earlier revision gave the habitat and the
    EVA environment the full crew O2 demand each, on the reasoning that both
    need supplying -- but they are the same 15 crew breathing in two places,
    not 30 people. That drew 32 mol/tick against OGS's 16.96 and emptied
    `O2_Store` by tick 665, sol 27 of 500, measured live.

    OGS output is derived from its power setpoint, since OGS is power-driven:
    water = (power/75) * 0.04167 L/tick, and `OGS.pushGasses()` yields
    O2 = molesOfWater / 2.
    """
    ogs = _named(marsbar_root, "OGS", "OGS")
    power_element = ogs.find(f"{{{BIOSIM_NS}}}powerConsumer")
    assert power_element is not None
    ogs_power = float((power_element.get("desiredFlowRates") or "").split()[0])
    o2_produced = ((ogs_power / 75.0) * 0.04167 * 1000.0 / 18.01524) / 2.0

    injected = 0.0
    for injector in _all(marsbar_root, "Injector"):
        producer = injector.find(f"{{{BIOSIM_NS}}}O2Producer")
        if producer is None:
            continue
        # Recovery injectors return biological O2 to the store; they are a
        # source, not a draw on it.
        targets = (producer.get("outputs") or "").split()
        if "O2_Store" in targets:
            continue
        injected += sum(float(r) for r in (producer.get("desiredFlowRates") or "").split())

    assert injected <= o2_produced, (
        f"O2 injectors draw {injected:.2f} mol/tick but OGS makes only "
        f"{o2_produced:.2f} mol/tick — O2_Store drains for the whole run"
    )


def test_h2_store_capacity_covers_ogs_output_with_crs_fully_offline(
    marsbar_root: ET.Element,
) -> None:
    """CLAUDE.md guardrail 16: once crew starvation stops crew CO2 production,
    CO2_Store empties, CRS.gatherH2andCO2()'s reaction stops (it needs both
    CO2 and H2 positive), and CRS stops sinking H2 entirely — but
    OGS.pushGasses() keeps producing H2 from power and water alone,
    regardless of CO2/CRS state, for the rest of the mission.

    So H2_Store's capacity has to cover OGS's full-mission output with zero
    offset from CRS, not a measured partial-mission rate (unlike
    methane_store_capacity, which is self-limiting because that reaction
    stops too). This is a regression guard: if `ogs_power_setpoint` ever
    goes up, this catches an under-sized H2_Store before a live run does.

    H2 = molesOfWater since OGS.pushGasses() sets myProductionRate=1 with no
    malfunction: H2Produced = molesOfReactant * 2 * rate,
    molesOfReactant = molesOfWater / 2, so H2Produced = molesOfWater.
    """
    ogs = _named(marsbar_root, "OGS", "OGS")
    power_element = ogs.find(f"{{{BIOSIM_NS}}}powerConsumer")
    assert power_element is not None
    ogs_power = float((power_element.get("desiredFlowRates") or "").split()[0])

    water_consumed = (ogs_power / 75.0) * 0.04167
    moles_of_water = (water_consumed * 1000.0) / 18.01524
    h2_produced_per_tick = moles_of_water

    total_ticks = MissionClock().total_ticks(500)
    worst_case_h2 = h2_produced_per_tick * total_ticks

    h2_store = _named(marsbar_root, "H2Store", "H2_Store")
    h2_capacity = float(h2_store.get("capacity") or "")

    assert h2_capacity >= worst_case_h2, (
        f"H2_Store capacity {h2_capacity:.0f} mol is below the analytical "
        f"worst case {worst_case_h2:.0f} mol (OGS's {h2_produced_per_tick:.3f} "
        f"mol/tick H2 output over {total_ticks} ticks with CRS never sinking any "
        "of it) — it will overflow once crew starvation collapses the CO2 loop"
    )


def test_no_stub_module_is_declared(marsbar_root: ET.Element) -> None:
    """`Pyrolizer` and `IATCS` declare their flow definitions and then do
    nothing — `Pyrolizer.tick()` is `super.tick()` and no more
    (`Pyrolizer.java:56-58`). Guardrail 5 says declare everything you might
    need at zero, but that reasoning assumes the module *works*; a stub in the
    config would read as modelled behaviour that does not exist.
    """
    for stub in ("Pyrolizer", "IATCS"):
        assert not _all(marsbar_root, stub), f"{stub} is a no-op stub; declaring it misleads"


def test_no_incinerator_is_declared(marsbar_root: ET.Element) -> None:
    """Build spec 7.6. Yeast SCP is the intended waste-valorisation path, and
    an Incinerator would contend for the same `Dry_Waste_Store` as a competing
    mass sink with no upside. Omitted outright rather than declared and
    throttled."""
    assert not _all(marsbar_root, "Incinerator")


def test_each_subsystem_has_its_own_power_bus(marsbar_root: ET.Element) -> None:
    """Build spec 7.8 asks for a per-subsystem power breakdown, which separate
    buses give for free instead of having to be reconstructed afterwards."""
    assert len(_all(marsbar_root, "PowerStore")) == 4
    assert len(_all(marsbar_root, "PowerPS")) == 4


def test_both_dehumidifiers_are_declared(marsbar_root: ET.Element) -> None:
    """Build spec 7.2: transpiration goes to an environment's vapor store, not
    to any water store, so without a Dehumidifier the grow bay's humidity
    climbs until plants heat-stress and the condensate credit is lost."""
    assert len(_all(marsbar_root, "Dehumidifier")) == 2


# --------------------------------------------------------------------------- #
# Step 4's precondition: reactors declared but off
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("reactor", [YEAST_REACTOR, SPIRULINA_REACTOR, CULTURED_MEAT_REACTOR])
def test_every_reactor_is_declared(marsbar_root: ET.Element, reactor: str) -> None:
    """CLAUDE.md guardrail 5: there is no API to add a module after `/start`, so
    a reactor omitted here cannot be added without discarding the run."""
    _named(marsbar_root, "Injector", reactor)


@pytest.mark.parametrize("reactor", [YEAST_REACTOR, SPIRULINA_REACTOR, CULTURED_MEAT_REACTOR])
def test_every_reactor_flow_starts_at_zero(marsbar_root: ET.Element, reactor: str) -> None:
    """Build spec step 4 runs with "reactors off, Injectors declared at zero"
    so config, clock and client are proved before reactor complexity."""
    injector = _named(marsbar_root, "Injector", reactor)
    for flow in injector:
        rates = [float(r) for r in (flow.get("desiredFlowRates") or "").split()]
        assert rates and all(
            r == 0.0 for r in rates
        ), f"{reactor}/{flow.tag.rsplit('}', 1)[-1]} starts at {rates}, expected all zero"


@pytest.mark.parametrize("reactor", [YEAST_REACTOR, SPIRULINA_REACTOR, CULTURED_MEAT_REACTOR])
def test_every_reactor_has_headroom_to_be_turned_up(marsbar_root: ET.Element, reactor: str) -> None:
    """`maxFlowRates` is a hard ceiling that cannot be raised on a running
    simulation, so a reactor declared at zero max could never be switched on."""
    injector = _named(marsbar_root, "Injector", reactor)
    for flow in injector:
        rates = [float(r) for r in (flow.get("maxFlowRates") or "").split()]
        assert rates and all(
            r > 0.0 for r in rates
        ), f"{reactor}/{flow.tag.rsplit('}', 1)[-1]} has no headroom"


def test_spirulina_declares_both_candidate_effluent_routes(marsbar_root: ET.Element) -> None:
    """The Zarrouk medium question is an unresolved [REFINE] item: at pH
    ~9.5-10 the effluent is not directly recoverable as grey water. Declaring
    both a grey and a dirty water producer at zero means either answer can be
    selected over REST instead of forcing a config rebuild (guardrail 5)."""
    injector = _named(marsbar_root, "Injector", SPIRULINA_REACTOR)
    assert injector.find(f"{{{BIOSIM_NS}}}greyWaterProducer") is not None
    assert injector.find(f"{{{BIOSIM_NS}}}dirtyWaterProducer") is not None


def test_yeast_draws_oxygen_so_the_contention_is_in_the_ledger(
    marsbar_root: ET.Element,
) -> None:
    """Build spec 7.4: yeast OUR competes with the crew for O2 and the buffer
    must be verified never negative under an EVA-heavy profile."""
    injector = _named(marsbar_root, "Injector", YEAST_REACTOR)
    assert injector.find(f"{{{BIOSIM_NS}}}O2Consumer") is not None


# --------------------------------------------------------------------------- #
# Crew
# --------------------------------------------------------------------------- #


def test_fifteen_crew_are_declared(marsbar_root: ET.Element) -> None:
    """Locked mission parameter (build spec section 1)."""
    crew_group = _named(marsbar_root, "CrewGroup", HABITAT_CREW)
    assert len(crew_group.findall(f"{{{BIOSIM_NS}}}crewPerson")) == 15


def test_eva_crew_group_is_resource_only(marsbar_root: ET.Element) -> None:
    """It exists so EVA activities have an environment to charge respiration
    to; duplicating the crew into it would double-count them."""
    eva_group = _named(marsbar_root, "CrewGroup", EVA_CREW)
    assert eva_group.findall(f"{{{BIOSIM_NS}}}crewPerson") == []


def test_every_crew_schedule_sums_to_twenty_four_ticks(marsbar_root: ET.Element) -> None:
    """Build spec section 2: integer-hour blocks summing to 24 ticks. The
    resulting 0.66 h/sol drift against the sol is accepted and documented --
    BioSim has no circadian biology, and a 25-tick schedule is ruled out."""
    people = _all(marsbar_root, "crewPerson")
    assert people, "no crewPerson declared"
    for person in people:
        schedule = person.find(f"{{{BIOSIM_NS}}}schedule")
        assert schedule is not None
        hours = sum(int(a.get("length", "0")) for a in schedule)
        assert hours == 24, f"{person.get('name')} is scheduled for {hours} h, expected 24"


def test_eva_hours_match_the_locked_mission_cadence(marsbar_root: ET.Element) -> None:
    """Build spec section 1: >=4 crew/sol x 6-8 h, ~28 EVA-hr/sol."""
    eva_hours = 0
    eva_crew = 0
    for person in _all(marsbar_root, "crewPerson"):
        schedule = person.find(f"{{{BIOSIM_NS}}}schedule")
        assert schedule is not None
        person_eva = sum(
            int(a.get("length", "0")) for a in schedule if a.get("evaCrewGroup") is not None
        )
        if person_eva:
            eva_crew += 1
            eva_hours += person_eva
    assert eva_crew >= 4
    assert 28 == pytest.approx(eva_hours, abs=2), f"{eva_hours} EVA-hr/sol, expected ~28"


def test_every_eva_activity_targets_the_declared_eva_crew_group(
    marsbar_root: ET.Element,
) -> None:
    for activity in _all(marsbar_root, "activity"):
        group = activity.get("evaCrewGroup")
        if group is not None:
            assert group == EVA_CREW


# --------------------------------------------------------------------------- #
# Tripwire: the placeholders must not outlive their replacement
# --------------------------------------------------------------------------- #


def test_placeholder_crew_schedule_is_retired_once_calibration_exists() -> None:
    """The single biggest risk in this config is that a placeholder quietly
    becomes permanent. Once build spec step 6 lands
    `data/crew_calibration.yaml`, the uncalibrated intensities must no longer
    feed the config -- BioSim's crew O2 demand is cubic in intensity, so
    keeping both would silently overstate the O2 loop (guardrail 9)."""
    data_dir = Path(__file__).resolve().parents[1] / "data"
    if not (data_dir / "crew_calibration.yaml").is_file():
        pytest.skip("crew calibration not built yet (build spec step 6)")
    source = (_PACKAGE_DIR / "config" / "marsbar_spec.py").read_text(encoding="utf-8")
    assert "placeholder_crew_schedule.yaml" not in source, (
        "data/crew_calibration.yaml now exists, so marsbar_spec.py must read the "
        "calibrated intensities from it instead of the placeholder schedule"
    )


# --------------------------------------------------------------------------- #
# The "and starts" half of step 3's gate. Needs a live server on :8009.
# --------------------------------------------------------------------------- #


@pytest.mark.integration
def test_marsbar_config_starts_on_a_live_server(marsbar_xml: str) -> None:
    """Round-trips the generated config through a real BioSim server and reads
    the state back as typed objects.

    Asserts `simulation_is_paused` because that is the guardrail-11 behaviour
    that cannot be verified any other way: a config that started unpaused would
    already be ticking by the time this assertion ran.
    """
    from marsbar_biosim.client import BioSimClient, SimEnvironmentModuleState

    client = BioSimClient()
    sim_id = client.start(marsbar_xml)
    assert sim_id > 0

    state = client.get_state(sim_id)
    assert state.globals.simulation_is_paused is True
    assert state.globals.ticks_gone_by == 0
    assert state.globals.tick_length == 1.0

    for name in (HABITAT_ENV, GROW_BAY_ENV, PBR_ENV):
        module = state.modules[name]
        assert isinstance(module, SimEnvironmentModuleState)
        assert module.properties.day_length == pytest.approx(MissionClock().sol_hours)

    for reactor in (YEAST_REACTOR, SPIRULINA_REACTOR, CULTURED_MEAT_REACTOR):
        assert reactor in state.modules

    # A single explicit tick must advance exactly one tick -- the evidence that
    # nothing is free-running in the background.
    client.tick(sim_id)
    assert client.get_globals(sim_id).ticks_gone_by == 1
