"""Tests for reactors/spirulina.py. Same closure gate as yeast: step()'s
FlowRequest must pass balance.check_closure(). Also regression-guards the
water-direction bug this reactor had during development (photosynthesis
*consumes* water; it does not produce it, unlike yeast's oxidation)."""

from __future__ import annotations

from marsbar_biosim.balance import check_closure
from marsbar_biosim.client import GlobalState, SimulationState
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.reactors.spirulina import SpirulinaReactor


def _empty_state() -> SimulationState:
    globals_ = GlobalState(
        sim_id=1,
        simulation_is_paused=True,
        simulation_started=True,
        simulation_ended=False,
        ticks_gone_by=0,  # type: ignore[arg-type]
        run_till_n=-1,
        run_till_crew_death=False,
        run_till_plant_death=False,
        looping=False,
        driver_stutter_length=500,
        tick_length=1.0,
    )
    return SimulationState(globals=globals_, modules={})


def test_step_closes() -> None:
    request = SpirulinaReactor().step(_empty_state(), MissionClock())
    check_closure(request)


def test_water_is_consumed_not_produced() -> None:
    request = SpirulinaReactor().step(_empty_state(), MissionClock())
    water_consumers = [f for f in request.consumes if f.resource_type == "PotableWater"]
    water_producers = [f for f in request.produces if f.resource_type == "DirtyWater"]
    assert water_consumers and water_consumers[0].rate > 0
    assert not water_producers


def test_produces_food_and_o2_consumes_co2_and_nitrogen() -> None:
    request = SpirulinaReactor().step(_empty_state(), MissionClock())
    produced_types = {f.resource_type for f in request.produces}
    consumed_types = {f.resource_type for f in request.consumes}
    assert {"Biomass", "O2"} <= produced_types
    assert {"CO2", "Nitrogen", "PotableWater"} <= consumed_types


def test_rate_is_positive_and_scales_with_clock_tick_length() -> None:
    request = SpirulinaReactor().step(_empty_state(), MissionClock())
    food = next(f for f in request.produces if f.resource_type == "Biomass")
    assert food.rate > 0
    # Half-length ticks should mean roughly half the per-tick biomass.
    # sol_hours left at its sourced default -- only tick_hours varies here.
    half_tick_clock = MissionClock(tick_hours=0.5)  # type: ignore[arg-type]
    half_request = SpirulinaReactor().step(_empty_state(), half_tick_clock)
    half_food = next(f for f in half_request.produces if f.resource_type == "Biomass")
    assert half_food.rate < food.rate
