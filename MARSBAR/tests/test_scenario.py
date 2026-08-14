"""Tests for scenario.py -- the REST boundary, not the live run.

The tick loop needs a server and is excluded from the default suite. What is
tested here is the part that can be wrong silently: whether every reactor flow
resolves to a BioSim endpoint or is explicitly declared Python-side, and
whether the unit conversions are right. A flow that quietly went nowhere would
show up only as a plausible-looking store trend.
"""

from __future__ import annotations

import pytest

from marsbar_biosim.clock import MissionClock
from marsbar_biosim.config import marsbar_spec as spec
from marsbar_biosim.reactors.cultured_meat import CulturedMeatReactor
from marsbar_biosim.reactors.fractionation import fractionate
from marsbar_biosim.reactors.methanol_plant import MethanolPlantReactor
from marsbar_biosim.reactors.methylotroph_scp import (
    MethylotrophSCPReactor,
    solve_from_biomass_target,
)
from marsbar_biosim.reactors.spirulina import SpirulinaReactor
from marsbar_biosim.scenario import (
    ENVIRONMENT_SET_AT_BUILD,
    FoodBasis,
    MethanolInventory,
    ScenarioError,
    _to_rest_units,
    build_setpoints,
    derive_food_streams,
    injected_food_calorie_inflation,
    synthesizing_modules,
    unrepresentable_flows,
)


def _setpoints(food_basis: FoodBasis = FoodBasis.MASS):  # type: ignore[no-untyped-def]
    clock = MissionClock()
    fermenter = solve_from_biomass_target()
    split = fractionate(fermenter.biomass_kg, fermenter.composition)
    reactors = (
        MethylotrophSCPReactor(),
        MethanolPlantReactor(),
        SpirulinaReactor(),
        CulturedMeatReactor(),
    )
    requests = {r.name: r.step(None, clock) for r in reactors}  # type: ignore[arg-type]
    return build_setpoints(requests, derive_food_streams(split, clock), clock, food_basis)


class TestBoundaryCompleteness:
    def test_every_reactor_flow_resolves(self) -> None:
        """The whole point of the module. `build_setpoints` raises on any flow
        that is neither bound to a BioSim resource nor declared internal, so
        this passing means no stream was silently dropped."""
        assert _setpoints()

    def test_an_unknown_resource_type_raises_rather_than_being_skipped(self) -> None:
        from marsbar_biosim.reactors.base import FlowRequest, ResourceFlow

        bogus = FlowRequest(
            reactor_name=spec.YEAST_REACTOR,
            consumes=(ResourceFlow("Unobtainium", 1.0, "kg"),),
            produces=(),
        )
        clock = MissionClock()
        fermenter = solve_from_biomass_target()
        split = fractionate(fermenter.biomass_kg, fermenter.composition)
        with pytest.raises(ScenarioError, match="unbound"):
            build_setpoints({spec.YEAST_REACTOR: bogus}, derive_food_streams(split, clock), clock)


class TestUnitConversion:
    def test_gases_become_moles(self) -> None:
        # 0.032 kg of O2 is one mole, near enough for a sanity check.
        assert _to_rest_units("O2", 0.032, "kg") == pytest.approx(1.0, rel=1e-3)

    def test_a_flow_already_in_moles_passes_through(self) -> None:
        """The methanol plant's stoichiometry is written in moles and the
        fermenter's in kilograms; both bind to the same CO2 resource."""
        assert _to_rest_units("CO2", 25.0, "mol") == 25.0

    def test_water_stays_litres_and_power_stays_watts(self) -> None:
        assert _to_rest_units("potableWater", 2.5, "L") == 2.5
        assert _to_rest_units("power", 8100.0, "W") == 8100.0

    def test_a_wrong_unit_raises(self) -> None:
        with pytest.raises(ScenarioError):
            _to_rest_units("power", 1.0, "kg")


class TestBiosimStructuralLimits:
    """Two hard limits found by running this against a live server."""

    def test_the_environment_endpoint_pair_is_known(self) -> None:
        """These two cannot be written over REST at all -- BioSim resolves a
        connection by module name and an environment's gas sub-store
        (`PBR_Environment.CO2`) is not a top-level module. They go into the XML
        instead; the set is asserted so it cannot silently grow."""
        assert ENVIRONMENT_SET_AT_BUILD == {
            (spec.SPIRULINA_REACTOR, "CO2", "consumer"),
            (spec.SPIRULINA_REACTOR, "O2", "producer"),
        }

    def test_reactor_returns_would_be_dead_without_the_synthesis_flag(self) -> None:
        """WHY THE THIRD JAVA CHANGE EXISTS, pinned so the reason survives.

        `ResourceMover` pushes only what it gathered OF THE SAME RESOURCE, so
        an Injector cannot create a product. Evaluated with no module
        synthesizing, every reactor return is structurally dead -- which is
        what the habitat did before `synthesizesOutputs` (guardrail 20).
        """
        flows = unrepresentable_flows(_setpoints(), synthesizing=frozenset())
        assert f"{spec.YEAST_REACTOR}.food" in flows
        assert f"{spec.YEAST_REACTOR}.CO2" in flows
        assert len(flows) >= 10
        assert "no matching" in flows[f"{spec.YEAST_REACTOR}.food"]

    def test_nothing_is_unrepresentable_with_the_flag_on(self) -> None:
        """And with it on -- the config's actual state -- every return
        delivers. Verified live at 200 ticks: all eleven push their configured
        rate exactly."""
        assert unrepresentable_flows(_setpoints()) == {}

    def test_only_the_production_units_synthesize(self) -> None:
        """Transport Injectors must NOT synthesize: they move tank oxygen into
        the cabin and CO2 into the grow bay, and a mover that invented mass
        would corrupt the ECLSS ledger everywhere."""
        assert synthesizing_modules() == {
            spec.YEAST_REACTOR,
            spec.SPIRULINA_REACTOR,
            spec.CULTURED_MEAT_REACTOR,
            spec.METHANOL_PLANT,
            # Added 2026-08-11: wet-air oxidation turns solid organic carbon
            # into gaseous CO2, which is a conversion and not a transfer.
            spec.MINERAL_RECOVERY,
        }


class TestFoodBasis:
    def test_the_calorie_basis_inflates_only_food(self) -> None:
        mass = {(p.module, p.rest_resource): p.rate for p in _setpoints(FoodBasis.MASS)}
        calorie = {(p.module, p.rest_resource): p.rate for p in _setpoints(FoodBasis.CALORIE)}
        for key, rate in mass.items():
            if key[1] == "food":
                assert calorie[key] > rate
            else:
                assert calorie[key] == pytest.approx(rate)

    def test_the_inflation_matches_the_diets_real_energy_density(self) -> None:
        """BioSim values unknown food at a flat 1000 kcal/kg; MARSBAR's
        injected food is several times that, and the factor is derived from
        macros.py rather than hardcoded."""
        assert 3.0 < injected_food_calorie_inflation() < 8.0


class TestMethanolInventory:
    def test_surplus_accumulates_at_the_oversize_factor(self) -> None:
        inventory = MethanolInventory()
        inventory.step(produced_kg=1.17, demanded_kg=1.0)
        assert inventory.stock_kg == pytest.approx(0.17)
        assert inventory.ticks_starved == 0

    def test_a_shortfall_is_counted_not_absorbed(self) -> None:
        inventory = MethanolInventory()
        delivered = inventory.step(produced_kg=0.5, demanded_kg=1.0)
        assert delivered == pytest.approx(0.5)
        assert inventory.ticks_starved == 1
        assert inventory.stock_kg == pytest.approx(0.0)
