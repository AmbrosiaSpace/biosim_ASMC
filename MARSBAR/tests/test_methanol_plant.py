"""Tests for reactors/methanol_plant.py.

CO2 + 3H2 -> CH3OH + H2O is exact chemistry, so most of what is checked here is
that the *sizing chain* is right: the plant is derived from the fermenter's
demand times the Rev E section 8.2 oversize factor, and its hydrogen draw is
what sets the electrolyser and therefore the habitat's entire oxygen supply.
"""

from __future__ import annotations

import pytest

from marsbar_biosim.balance import check_closure
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.methanol_plant import (
    MethanolPlantError,
    MethanolPlantReactor,
    solve_methanol_plant,
)
from marsbar_biosim.reactors.methylotroph_scp import solve_from_biomass_target

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"

REV_E_TOLERANCE = 0.07
"""Same basis and justification as tests/test_methylotroph_scp.py's."""


def _rev_e_plant():  # type: ignore[no-untyped-def]
    """The plant sized from Rev E's fermenter, not MARSBAR's.

    MARSBAR's plant is 7.40 kg dry/sol as of 2026-08-10; Rev E's section 2.4
    and 8.2 figures are for its own 6.80. Comparing across the two would test a
    design decision rather than the stoichiometry.
    """
    return solve_methanol_plant(solve_from_biomass_target(6.80, 0.2647, 0.30).methanol_kg)


class TestStoichiometry:
    def test_step_closes_on_mass_carbon_and_nitrogen(self) -> None:
        check_closure(MethanolPlantReactor().step(None, MissionClock()))  # type: ignore[arg-type]

    def test_one_co2_and_three_h2_per_methanol(self) -> None:
        """Stoichiometric coefficients, so exact rather than approximate."""
        p = _rev_e_plant()
        methanol_mol = p.methanol_kg * 1000.0 / constant(_ELEMENTAL, "methanol_molar_mass")
        co2_mol = p.carbon_dioxide_kg * 1000.0 / constant(_ELEMENTAL, "co2_molar_mass")
        h2_mol = p.hydrogen_kg * 1000.0 / constant(_ELEMENTAL, "h2_molar_mass")

        assert co2_mol == pytest.approx(methanol_mol, rel=1e-12)
        assert h2_mol == pytest.approx(
            methanol_mol * constant(_STOICHIOMETRY, "methanol_synthesis_h2_per_co2"), rel=1e-12
        )

    def test_one_water_per_methanol(self) -> None:
        p = _rev_e_plant()
        methanol_mol = p.methanol_kg * 1000.0 / constant(_ELEMENTAL, "methanol_molar_mass")
        water_mol = (
            p.product_water_liters
            * constant(_ELEMENTAL, "water_density")
            * 1000.0
            / constant(_ELEMENTAL, "water_molar_mass")
        )
        assert water_mol == pytest.approx(methanol_mol, rel=1e-12)

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("methanol_kg", 18.3),
            ("carbon_dioxide_kg", 25.1),
            ("hydrogen_kg", 3.46),
            ("surplus_methanol_kg", 2.6),
        ],
    )
    def test_matches_rev_e_sections_2_4_and_8_2(self, field: str, expected: float) -> None:
        assert getattr(_rev_e_plant(), field) == pytest.approx(expected, rel=REV_E_TOLERANCE)

    def test_does_not_match_rev_e_section_8_1s_stale_co2_figure(self) -> None:
        """Rev E disagrees with itself and this package picks a side.

        Sections 2.4 and 8.2 say 25.1 kg CO2/sol, which is exactly
        stoichiometric for 18.3 kg methanol and makes the section 8.2 carbon
        table close at 26.9 = 26.9. Section 8.1's gas-routing row says 30.0,
        which corresponds to 21.8 kg methanol -- the Rev D plant, sized for the
        8.70 kg/sol yeast target Rev E replaced with 6.80. This asserts the
        implemented figure is the one that closes, so a future edit toward
        section 8.1 fails loudly instead of quietly breaking carbon closure.
        """
        assert _rev_e_plant().carbon_dioxide_kg < 27.0


class TestOxygenIntegration:
    def test_oxygen_co_production_matches_rev_e_section_2_1(self) -> None:
        """ "The methanol plant is also the oxygen plant." 27.7 kg O2/sol."""
        assert _rev_e_plant().oxygen_co_production_kg == pytest.approx(27.7, rel=REV_E_TOLERANCE)

    def test_oxygen_is_exposed_as_an_accessor_and_not_in_the_flow_request(self) -> None:
        """BioSim's OGS is what actually produces this oxygen and pushes it to
        O2_Store. Emitting it here as well would double-count it in the mass
        ledger, so the connection is visible through a typed accessor instead.
        """
        request = MethanolPlantReactor().step(None, MissionClock())  # type: ignore[arg-type]
        produced = {f.resource_type for f in request.produces}
        assert "O2" not in produced
        assert produced == {"Methanol", "PotableWater"}
        assert _rev_e_plant().oxygen_co_production_kg > 0.0

    def test_oxygen_follows_the_electrolysis_ratio(self) -> None:
        p = _rev_e_plant()
        assert p.oxygen_co_production_kg == pytest.approx(
            p.hydrogen_kg * constant(_STOICHIOMETRY, "electrolysis_o2_per_h2_mass")
        )

    def test_the_ogs_setpoint_reproduces_this_plants_hydrogen_demand(self) -> None:
        """The chain that makes 2,264 W the right BioSim setpoint rather than
        Rev E's physical 7.7 kW electrolyser rating.

        OGS.java: water_L/tick = (power/75) * 0.04167; H2 mol = water mol;
        O2 = H2/2. Re-deriving it here means a change to the methanol-mode
        setpoint that is not matched by a change to the plant fails this test
        rather than silently over- or under-producing hydrogen for 12,330 ticks.

        Reads `ogs_power_setpoint_methanol_mode`, NOT `ogs_power_setpoint`.
        The latter is the startup rate covering crew O2 only; running the
        electrolyser at methanol-mode rate while the plant that consumes its
        oxygen is shut overflowed O2_Store by 143,189 mol on the 2026-08-10
        step-4 run.
        """
        clock = MissionClock()
        power = constant("placeholder_habitat_sizing.yaml", "ogs_power_setpoint_methanol_mode")
        water_liters_per_tick = (power / 75.0) * 0.04167
        h2_mol_per_tick = water_liters_per_tick * 1000.0 / constant(_ELEMENTAL, "water_molar_mass")
        h2_kg_per_sol = (
            clock.per_tick_to_per_sol(h2_mol_per_tick)
            * constant(_ELEMENTAL, "h2_molar_mass")
            / 1000.0
        )
        assert h2_kg_per_sol == pytest.approx(solve_methanol_plant().hydrogen_kg, rel=0.01)

    def test_the_ogs_setpoint_is_not_rev_es_physical_electrolyser_rating(self) -> None:
        """Guards against the specific error the reconciliation brief invited:
        entering 9,200 W (a real electrolyser's draw at the Rev D hydrogen rate)
        into a BioSim setpoint would make ~4x the required hydrogen and oxygen,
        straight into a silent Store.add() overflow."""
        setpoint = constant("placeholder_habitat_sizing.yaml", "ogs_power_setpoint_methanol_mode")
        assert setpoint < constant(_STOICHIOMETRY, "electrolyser_physical_power")

    def test_the_startup_setpoint_is_below_the_methanol_mode_one(self) -> None:
        """The habitat starts with every O2 consumer at zero, so the
        electrolyser cannot start at the rate that feeds them."""
        sizing = "placeholder_habitat_sizing.yaml"
        assert constant(sizing, "ogs_power_setpoint") < constant(
            sizing, "ogs_power_setpoint_methanol_mode"
        )


class TestOversizing:
    def test_the_plant_is_the_fermenter_demand_times_the_oversize_factor(self) -> None:
        p = solve_methanol_plant()
        assert p.fermenter_demand_kg == pytest.approx(solve_from_biomass_target().methanol_kg)
        assert p.methanol_kg == pytest.approx(
            p.fermenter_demand_kg * constant(_STOICHIOMETRY, "methanol_plant_oversize_factor")
        )

    def test_at_oversize_one_the_plant_exactly_feeds_the_fermenter(self) -> None:
        p = solve_methanol_plant(oversize_factor=1.0)
        assert p.surplus_methanol_kg == pytest.approx(0.0, abs=1e-12)

    def test_the_natural_size_matches_rev_e_section_8_2s_21_5(self) -> None:
        """Rev E prices the trade against this figure: at the natural size the
        loop leaves +3.6 kg CO2/sol to vent, costing ~2.9 kg H2O/sol in Sabatier
        penalty -- 1,470 kg of water over the mission for the sake of 0.9 kW."""
        rev_e_natural = solve_methanol_plant(
            solve_from_biomass_target(6.80, 0.2647, 0.30).methanol_kg, oversize_factor=1.0
        )
        assert rev_e_natural.carbon_dioxide_kg == pytest.approx(21.5, rel=REV_E_TOLERANCE)

    def test_an_oversize_below_one_is_rejected(self) -> None:
        with pytest.raises(MethanolPlantError, match="below 1.0"):
            solve_methanol_plant(oversize_factor=0.9)

    def test_a_negative_demand_is_rejected(self) -> None:
        with pytest.raises(MethanolPlantError, match="cannot be negative"):
            solve_methanol_plant(-1.0)
