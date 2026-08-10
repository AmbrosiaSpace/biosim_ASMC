"""Tests for reactors/aeroponics_shim.py: read-only accessors over
BiomassPS state, nothing computed or driven."""

from __future__ import annotations

import pytest

from marsbar_biosim.client import (
    BiomassPSModuleState,
    BiomassPSProperties,
    GlobalState,
    ShelfInfo,
    SimulationState,
)
from marsbar_biosim.reactors.aeroponics_shim import (
    GROW_BAY_BIOMASS_PS,
    read_shelves,
    total_co2_uptake,
)


def _state_with_shelves(*shelves: ShelfInfo) -> SimulationState:
    module = BiomassPSModuleState(
        module_name=GROW_BAY_BIOMASS_PS,
        module_type="BiomassPS",
        consumers=(),
        producers=(),
        malfunctions=(),
        properties=BiomassPSProperties(shelves=shelves),
    )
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
    return SimulationState(globals=globals_, modules={GROW_BAY_BIOMASS_PS: module})


def _shelf(crop_type: str, co2_inhaled: float) -> ShelfInfo:
    return ShelfInfo(
        plant_type=crop_type,
        crop_area_used=1.0,
        crop_area_total=1.0,
        time_till_canopy_closure=10.0,
        harvest_interval=80.0,
        ppf_needed=600.0,
        moles_of_co2_inhaled=co2_inhaled,
    )


def test_read_shelves_returns_one_summary_per_shelf() -> None:
    state = _state_with_shelves(_shelf("LETTUCE", 0.1), _shelf("TOMATO", 0.2))
    summaries = read_shelves(state)
    assert [s.crop_type for s in summaries] == ["LETTUCE", "TOMATO"]


def test_total_co2_uptake_sums_across_shelves() -> None:
    state = _state_with_shelves(_shelf("LETTUCE", 0.1), _shelf("TOMATO", 0.2))
    assert total_co2_uptake(state) == pytest.approx(0.3)


def test_wrong_module_type_raises() -> None:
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
    state = SimulationState(globals=globals_, modules={})
    with pytest.raises(KeyError):
        read_shelves(state)
