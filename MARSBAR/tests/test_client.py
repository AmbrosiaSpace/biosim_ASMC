"""Tests for marsbar_biosim.client.

Fixtures in tests/fixtures/*.json are real responses captured from a locally
built BioSim server (see the Step 2 plan for exact capture steps), so these
tests run with no live server. One @pytest.mark.integration test at the bottom
exercises a real server and is excluded from default runs.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import responses

from marsbar_biosim.client import (
    BiomassPSModuleState,
    BioSimClient,
    BioSimError,
    BioSimModuleNotFoundError,
    CrewGroupModuleState,
    FlowModuleState,
    SimEnvironmentModuleState,
    SimulationEndedError,
    StoreModuleState,
    UnparsedModuleState,
)

_BASE_URL = "http://localhost:8009"
_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _fixture_text(name: str) -> str:
    return (_FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8")


def _client() -> BioSimClient:
    return BioSimClient(_BASE_URL)


@responses.activate
def test_start_parses_sim_id() -> None:
    responses.add(
        responses.POST,
        f"{_BASE_URL}/api/simulation/start",
        body=_fixture_text("start_response"),
        content_type="application/json",
    )
    sim_id = _client().start("<biosim/>")
    assert sim_id == 1


@responses.activate
def test_tick_returns_new_tick_count() -> None:
    responses.add(
        responses.POST,
        f"{_BASE_URL}/api/simulation/1/tick",
        body=_fixture_text("tick_response"),
        content_type="application/json",
    )
    assert _client().tick(1) == 1


@responses.activate
def test_tick_raises_after_client_has_seen_simulation_ended() -> None:
    ended_globals = _fixture_text("globals_tick0").replace(
        '"simulationEnded":false', '"simulationEnded":true'
    )
    responses.add(
        responses.GET,
        f"{_BASE_URL}/api/simulation/1/globals",
        body=ended_globals,
        content_type="application/json",
    )
    client = _client()
    client.get_globals(1)
    with pytest.raises(SimulationEndedError):
        client.tick(1)


@responses.activate
def test_list_simulations() -> None:
    responses.add(
        responses.GET,
        f"{_BASE_URL}/api/simulation",
        body=_fixture_text("list_simulations"),
        content_type="application/json",
    )
    assert _client().list_simulations() == (1,)


@responses.activate
def test_get_module_biomassps_parses_shelves() -> None:
    responses.add(
        responses.GET,
        f"{_BASE_URL}/api/simulation/1/modules/BiomassPS",
        body=_fixture_text("module_biomassps"),
        content_type="application/json",
    )
    module = _client().get_module(1, "BiomassPS")
    assert isinstance(module, BiomassPSModuleState)
    assert module.module_name == "BiomassPS"
    assert len(module.properties.shelves) == 1
    shelf = module.properties.shelves[0]
    assert shelf.plant_type == "Soybean"
    assert shelf.crop_area_used == 1.0
    power_consumer = next(c for c in module.consumers if c.resource_type == "Power")
    assert power_consumer.rates.desired == (400.0,)
    assert power_consumer.connections == ("General_Power_Store",)


@responses.activate
def test_get_state_parses_every_module_variant() -> None:
    responses.add(
        responses.GET,
        f"{_BASE_URL}/api/simulation/1",
        body=_fixture_text("state_tick0"),
        content_type="application/json",
    )
    state = _client().get_state(1)

    assert state.globals.sim_id == 1
    assert state.globals.simulation_is_paused is True
    assert state.globals.ticks_gone_by == 0

    assert isinstance(state.modules["CO2_Store"], StoreModuleState)
    assert state.modules["CO2_Store"].properties.current_capacity == 1000.0
    assert state.modules["CO2_Store"].properties.overflow == 0.0

    env = state.modules["Crew_Quarters_Environment"]
    assert isinstance(env, SimEnvironmentModuleState)
    assert env.properties.o2_moles == pytest.approx(23332.049)

    crew = state.modules["Crew_Quarters_Group"]
    assert isinstance(crew, CrewGroupModuleState)
    assert len(crew.properties.crew_people) == 1
    person = crew.properties.crew_people[0]
    assert person.name == "Buck Rogers"
    assert person.sex == "male"
    assert len(person.schedule) == 4
    assert person.schedule[1].name == "leisure"
    assert person.schedule[1].activity_intensity == 2.0

    biomass = state.modules["BiomassPS"]
    assert isinstance(biomass, BiomassPSModuleState)
    assert biomass.properties.shelves[0].plant_type == "Soybean"

    assert isinstance(state.modules["Nuclear_Source"], FlowModuleState)
    assert isinstance(state.modules["VCCR"], FlowModuleState)
    assert isinstance(state.modules["OGS"], FlowModuleState)

    # GasConcentrationSensor modules: no dedicated dataclass, still typed.
    sensor = state.modules["O22GasConcentrationSensor"]
    assert isinstance(sensor, UnparsedModuleState)
    assert sensor.raw_properties["monitoringResult"] == "NOMINAL"


@responses.activate
def test_set_consumer_flows_sends_correct_request_body() -> None:
    responses.add(
        responses.POST,
        f"{_BASE_URL}/api/simulation/1/modules/BiomassPS/consumers/Power",
        body=_fixture_text("set_consumer_flows_response"),
        content_type="application/json",
    )
    _client().set_consumer_flows(1, "BiomassPS", "Power", [350.0])
    assert len(responses.calls) == 1
    request = responses.calls[0].request
    assert request.body is not None
    payload = json.loads(request.body)
    assert payload == {"desiredFlowRates": [350.0]}


@responses.activate
def test_set_producer_flows_includes_connections_when_given() -> None:
    responses.add(
        responses.POST,
        f"{_BASE_URL}/api/simulation/1/modules/BiomassPS/producers/Biomass",
        json={"message": "ok"},
    )
    _client().set_producer_flows(1, "BiomassPS", "Biomass", [10.0], connections=["Biomass_Store"])
    payload = json.loads(responses.calls[0].request.body)
    assert payload == {"desiredFlowRates": [10.0], "connections": ["Biomass_Store"]}


@responses.activate
def test_module_not_found_raises_typed_error() -> None:
    responses.add(
        responses.GET,
        f"{_BASE_URL}/api/simulation/1/modules/DoesNotExist",
        body=_fixture_text("module_not_found_error"),
        status=404,
        content_type="application/json",
    )
    with pytest.raises(BioSimModuleNotFoundError):
        _client().get_module(1, "DoesNotExist")


@responses.activate
def test_unknown_resource_type_raises_typed_error() -> None:
    responses.add(
        responses.POST,
        f"{_BASE_URL}/api/simulation/1/modules/BiomassPS/consumers/NotAResource",
        body=_fixture_text("resource_type_not_found_error"),
        status=404,
        content_type="application/json",
    )
    with pytest.raises(BioSimModuleNotFoundError):
        _client().set_consumer_flows(1, "BiomassPS", "NotAResource", [1.0])


@responses.activate
def test_server_error_raises_generic_biosim_error() -> None:
    responses.add(
        responses.GET,
        f"{_BASE_URL}/api/simulation/999",
        json={"error": "Simulation ID not found."},
        status=404,
    )
    with pytest.raises(BioSimError) as exc_info:
        _client().get_state(999)
    assert not isinstance(exc_info.value, BioSimModuleNotFoundError)


@responses.activate
def test_malfunction_returns_id() -> None:
    responses.add(
        responses.POST,
        f"{_BASE_URL}/api/simulation/1/modules/BiomassPS/malfunctions",
        body=_fixture_text("malfunction_post_response"),
        content_type="application/json",
    )
    malfunction_id = _client().malfunction(1, "BiomassPS", "LOW_MALF", "TEMPORARY_MALF")
    assert malfunction_id == 1


@responses.activate
def test_get_malfunctions_parses_list() -> None:
    responses.add(
        responses.GET,
        f"{_BASE_URL}/api/simulation/1/modules/BiomassPS/malfunctions",
        body=_fixture_text("malfunctions_list"),
        content_type="application/json",
    )
    malfunctions = _client().get_malfunctions(1, "BiomassPS")
    assert len(malfunctions) == 1
    assert malfunctions[0].id == 1
    assert malfunctions[0].intensity == "LOW_MALF"
    assert malfunctions[0].length == "TEMPORARY_MALF"


@responses.activate
def test_clear_malfunctions_specific_id() -> None:
    responses.add(
        responses.DELETE,
        f"{_BASE_URL}/api/simulation/1/modules/BiomassPS/malfunctions/1",
        body=_fixture_text("malfunction_delete_response"),
        content_type="application/json",
    )
    _client().clear_malfunctions(1, "BiomassPS", 1)
    assert responses.calls[0].request.url == (
        f"{_BASE_URL}/api/simulation/1/modules/BiomassPS/malfunctions/1"
    )


@responses.activate
def test_clear_malfunctions_all() -> None:
    responses.add(
        responses.DELETE,
        f"{_BASE_URL}/api/simulation/1/modules/BiomassPS/malfunctions",
        json={"message": "All malfunctions cleared."},
    )
    _client().clear_malfunctions(1, "BiomassPS")


@responses.activate
def test_get_log_parses_envelope_and_per_tick_states() -> None:
    responses.add(
        responses.GET,
        f"{_BASE_URL}/api/simulation/1/log",
        body=_fixture_text("log_response"),
        content_type="application/json",
    )
    run_log = _client().get_log(1)
    assert run_log.sim_id == 1
    assert run_log.run_ended is False
    assert len(run_log.ticks) == 2
    assert run_log.ticks[0].globals.ticks_gone_by in (0, 1)
    assert run_log.ticks[1].globals.ticks_gone_by in (1, 2)
    assert "BiomassPS" in run_log.ticks[0].modules


@pytest.mark.integration
def test_reproduces_default_biosim_against_live_server() -> None:
    """Build spec section 8 step 2 gate: reproduces default.biosim from Python;
    state parses to typed objects. Requires a live server on :8009 -- run
    `bin/start-biosim-server` from the repo root first.

    default.biosim ships with startPaused="false", under which BioSim's driver
    free-runs on a background thread (see client.py's module docstring,
    Finding 1) -- ticking it manually here would race that thread and make the
    tick-count assertion flaky through no fault of the client. Patching
    startPaused="true" for this test isolates what this test actually checks:
    that the Python client can start the real config and that tick()/get_state()
    single-step it correctly. Step 3 (config/xml_builder.py) is what makes
    startPaused="true" the default for MARSBAR's own generated configs.
    """
    config_path = Path(__file__).resolve().parents[2] / "configuration" / "default.biosim"
    config_xml = config_path.read_text(encoding="utf-8").replace(
        'startPaused="false"', 'startPaused="true"'
    )

    client = BioSimClient(_BASE_URL)
    sim_id = client.start(config_xml)
    assert sim_id > 0

    before = client.get_state(sim_id)
    assert "BiomassPS" in before.modules
    assert before.globals.simulation_is_paused is True

    client.tick(sim_id)
    client.tick(sim_id)
    after = client.get_state(sim_id)
    assert after.globals.ticks_gone_by == before.globals.ticks_gone_by + 2
