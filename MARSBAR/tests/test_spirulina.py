"""Tests for reactors/spirulina.py. Same closure gate as yeast: step()'s
FlowRequest must pass balance.check_closure(). Also regression-guards the
water-direction bug this reactor had during development (photosynthesis
*consumes* water; it does not produce it, unlike yeast's oxidation)."""

from __future__ import annotations

import pytest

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


class TestRevESection3Reconciliation:
    """Rev E section 3 states three figures that cannot all hold -- 0.50 kg
    dry/sol, 0.35 g/L/sol and 1,125 L (0.50 at 0.35 needs 1,428 L). These pin
    the resolution so it cannot quietly regress."""

    def test_output_is_the_rev_e_locked_setpoint(self) -> None:
        from marsbar_biosim.constants import constant
        from marsbar_biosim.reactors.spirulina import SpirulinaReactor

        assert SpirulinaReactor().biomass_kg_per_sol == pytest.approx(
            constant("reactor_stoichiometry.yaml", "spirulina_output_target")
        )

    def test_the_volume_is_confirmed_by_rev_es_own_panel_geometry(self) -> None:
        """22.5 x 1 m^2 flat panels at a 5 cm light path is 1.125 m^3. Two
        independent routes to the same number is what makes the volume the
        trustworthy leg of the inconsistent triple."""
        from marsbar_biosim.constants import constant

        panels_m2, light_path_m = 22.5, 0.05
        assert constant("reactor_stoichiometry.yaml", "pbr_liquid_culture_volume") == pytest.approx(
            panels_m2 * light_path_m * 1000.0
        )

    def test_the_implied_productivity_is_below_the_sourced_peak(self) -> None:
        """The plausibility check that makes this a resolution rather than
        arithmetic: 0.444 g/L/sol must land under PMC9844339's 0.48 g/L/day
        measured peak. Above it, the resolution would be wrong."""
        from marsbar_biosim.constants import constant

        implied = constant("reactor_stoichiometry.yaml", "spirulina_design_volumetric_productivity")
        peak = constant("reactor_stoichiometry.yaml", "spirulina_max_productivity")
        assert implied == pytest.approx(
            constant("reactor_stoichiometry.yaml", "spirulina_output_target")
            * 1000.0
            / constant("reactor_stoichiometry.yaml", "pbr_liquid_culture_volume"),
            abs=1e-3,
        )
        assert implied < peak

    def test_the_design_point_is_light_saturated(self) -> None:
        """Rev E runs at 200 micromol/m^2/s against a 125 efficiency optimum."""
        from marsbar_biosim.reactors.spirulina import light_limitation_factor

        assert light_limitation_factor() == pytest.approx(1.0)

    def test_capacity_covers_the_setpoint_with_thin_margin(self) -> None:
        from marsbar_biosim.reactors.spirulina import SpirulinaReactor, capacity_kg_per_sol

        reactor = SpirulinaReactor()
        assert capacity_kg_per_sol() > reactor.biomass_kg_per_sol
        assert 0.0 < reactor.capacity_margin < 0.15

    def test_a_setpoint_above_capacity_raises_rather_than_clamping(self) -> None:
        """The habitat carbon and oxygen ledgers read spirulina_output_target
        directly, so a reactor that quietly under-delivered would make those
        ledgers describe a culture that does not exist."""
        from marsbar_biosim.reactors.spirulina import SpirulinaError, SpirulinaReactor

        with pytest.raises(SpirulinaError, match="exceeds"):
            SpirulinaReactor(biomass_kg_per_sol=5.0)

    def test_starving_the_culture_of_light_reduces_capacity(self) -> None:
        from marsbar_biosim.reactors.spirulina import capacity_kg_per_sol

        assert capacity_kg_per_sol(operating_ppfd=25.0) < capacity_kg_per_sol()
