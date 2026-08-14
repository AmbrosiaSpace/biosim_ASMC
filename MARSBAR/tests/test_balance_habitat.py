"""Tests for balance.py's habitat-scale ledgers -- Rev E sections 7.3, 8.2, 8.3.

THE HEADLINE RESULT OF THE ARCHITECTURE IS ASSERTED HERE. Rev E section 8.2's
carbon closure is what MARSBAR's whole case rests on: the habitat becomes a
carbon sink rather than a source, which eliminates the vent and the ~6.1 tonnes
of water an open-loop Sabatier architecture loses over 500 sols. That is a test,
not a plot.

The oversize-1.0 cases are as important as the design-point ones. A closure that
holds no matter what the plant is sized at would not be evidence of anything;
showing that both carbon and oxygen go clearly negative without the 17% oversize
is what makes the design point a decision rather than a coincidence.
"""

from __future__ import annotations

import pytest

from marsbar_biosim.balance import (
    HABITAT_CLOSURE_TOLERANCE,
    check_habitat_carbon,
    check_habitat_oxygen,
    check_mineral_loop,
    habitat_design_point,
    mineralization_co2_kg,
)
from marsbar_biosim.constants import constant

_HABITAT = "habitat_streams.yaml"
_ELEMENTAL = "elemental_composition.yaml"

REV_E_TOLERANCE = 0.07
"""Same basis and justification as tests/test_methylotroph_scp.py's."""


def _rev_e_point(**kwargs):  # type: ignore[no-untyped-def]
    """The habitat assembled at Rev E's design point rather than MARSBAR's.

    Used by the comparisons against Rev E's section 8.2 and 8.3 tables, which
    are for its own 6.80 kg dry/sol plant. MARSBAR runs 7.40 since 2026-08-10.
    """
    return habitat_design_point(
        lipid_fraction=0.2647, biomass_kg_per_sol=6.80, isolate_kg=0.30, **kwargs
    )


class TestCarbonClosure:
    def test_the_habitat_carbon_loop_closes_at_the_design_point(self) -> None:
        """Rev E section 8.2. The result the submission leads with."""
        balance = check_habitat_carbon(habitat_design_point())
        assert balance.closes, balance.describe()

    def test_the_habitat_carbon_loop_closes(self) -> None:
        """THE HEADLINE RESULT, and it changed on 2026-08-11.

        It used to read as a net SINK -- 27.7 kg CO2/sol produced against 29.2
        consumed -- which sounds like a strong circularity claim and is
        actually a 1.44 kg/sol hole with nothing filling it. Running the
        reactors in BioSim exposed it immediately: the methanol plant ran at
        73% of demand and the photobioreactor was starved outright.
        Crediting the mineralization CO2 that Rev E section 7.2 always intended
        ("dry waste is a mineral and CO2 recovery stream, not a feedstock")
        closes it to 0.16%. That is a real closed loop rather than a deficit
        wearing a flattering label.
        """
        balance = check_habitat_carbon(habitat_design_point())
        assert balance.closes, balance.describe()
        assert abs(balance.sink_margin_kg) < 0.1, balance.describe()

    def test_mineralization_is_what_closes_it(self) -> None:
        """Without the oxidation loop's carbon the habitat is 1.4 kg CO2/sol
        short, which is the state that produced the BioSim starvation."""
        habitat = habitat_design_point()
        credited = mineralization_co2_kg(habitat)
        assert credited == pytest.approx(1.49, rel=0.05)
        balance = check_habitat_carbon(habitat)
        assert balance.produced_total_kg - credited < balance.consumed_total_kg - 1.0

    def test_total_carbon_flux_matches_rev_e_section_8_2(self) -> None:
        """At Rev E's plant size. MARSBAR runs a 7.40 kg dry/sol fermenter
        since 2026-08-10, which moves more carbon than Rev E's 6.80 through
        both sides of the loop."""
        balance = check_habitat_carbon(_rev_e_point())
        assert balance.produced_total_kg == pytest.approx(26.9, rel=REV_E_TOLERANCE)
        assert balance.consumed_total_kg == pytest.approx(26.9, rel=REV_E_TOLERANCE)

    def test_carbon_does_not_close_without_the_oversize(self) -> None:
        """WHY THE 17% OVERSIZE EXISTS -- and the SIGN OF THE FAILURE FLIPPED on
        2026-08-11 when mineralization CO2 was credited.

        Rev E section 8.2 describes the no-oversize case as leaving +3.6 kg
        CO2/sol to vent, costing ~2.9 kg H2O/sol in Sabatier penalty -- 1,470 kg
        of water over the mission for the sake of 0.9 kW. That is a SURPLUS.
        Before the oxidation loop's carbon was counted this package reported the
        no-oversize case as a deficit instead, because the whole ledger was
        1.4 kg/sol short; now it reports the surplus Rev E always described.
        The oversize is what absorbs it either way, and the number lands near
        Rev E's own figure.
        """
        balance = check_habitat_carbon(habitat_design_point(methanol_oversize_factor=1.0))
        assert not balance.closes, balance.describe()
        assert balance.sink_margin_kg < -1.0, balance.describe()
        assert -balance.sink_margin_kg == pytest.approx(3.6, abs=1.0), (
            "should be roughly Rev E section 8.2's +3.6 kg CO2/sol of vented carbon; a "
            "materially different figure means the natural plant size has moved: "
            + balance.describe()
        )

    def test_the_oversize_failure_is_well_outside_the_tolerance(self) -> None:
        """Guards the tolerance itself: if 5% ever grew wide enough to swallow
        the no-oversize case, the test above would pass for the wrong reason."""
        balance = check_habitat_carbon(_rev_e_point(methanol_oversize_factor=1.0))
        assert abs(balance.sink_margin_kg) > 2.0 * HABITAT_CLOSURE_TOLERANCE * balance.scale_kg

    def test_biology_alone_is_a_net_carbon_source(self) -> None:
        """Rev E section 8.2: "The system becomes a sink only because the
        methanol plant is inside the boundary." Worth asserting because the
        flow diagram creates the opposite impression."""
        h = habitat_design_point()
        biological_sources = h.fermenter_carbon_dioxide_kg + h.cultured_meat_carbon_dioxide_kg
        biological_sinks = h.spirulina_carbon_dioxide_kg + constant(
            _HABITAT, "aeroponics_co2_uptake"
        )
        assert biological_sources > biological_sinks


class TestOxygenSurplus:
    def test_the_habitat_runs_an_oxygen_surplus_at_the_design_point(self) -> None:
        """Rev E section 8.3, and the reason the dedicated OGA is deleted."""
        balance = check_habitat_oxygen(habitat_design_point())
        assert balance.supply_margin_kg > 0.0, balance.describe()

    def test_oxygen_goes_short_without_the_oversize(self) -> None:
        """The same 17% that closes carbon also supplies this margin -- one
        0.9 kW increment buying both."""
        balance = check_habitat_oxygen(_rev_e_point(methanol_oversize_factor=1.0))
        assert balance.supply_margin_kg < 0.0, balance.describe()
        assert abs(balance.supply_margin_kg) > 2.0 * HABITAT_CLOSURE_TOLERANCE * balance.scale_kg

    def test_the_electrolyser_carries_the_supply(self) -> None:
        """Not biology. Rev E section 2.1 calls this "the single most valuable
        integration in the design"."""
        balance = check_habitat_oxygen(habitat_design_point())
        electrolyser = dict(balance.produced)["electrolyser co-product"]
        assert electrolyser > 0.85 * balance.produced_total_kg

    def test_the_food_system_consumes_more_oxygen_than_the_crew(self) -> None:
        """Rev E section 8.3: "This is the opposite of the intuition the flow
        diagram creates." """
        h = habitat_design_point()
        assert h.fermenter_oxygen_kg > constant(_HABITAT, "crew_o2_consumption")

    def test_total_oxygen_flux_matches_rev_e_section_8_3(self) -> None:
        balance = check_habitat_oxygen(habitat_design_point())
        assert balance.consumed_total_kg == pytest.approx(28.5, rel=0.10), (
            "Rev E section 8.3's demand total is 28.5 kg/sol; this package derives cultured-cell "
            "oxygen at ~0.82 rather than Rev E's internally inconsistent 0.4, so a 10% band is "
            "used here rather than the 7% applied to figures Rev E derives consistently"
        )
        assert balance.produced_total_kg == pytest.approx(29.7, rel=0.10)


class TestMineralLoop:
    def test_nitrogen_is_modelled_as_two_paths(self) -> None:
        """46% of fermenter nitrogen returns via the Rev E section 2.5 protein
        recycle without ever entering the oxidation loop. Pooling the paths and
        applying one recovery rate gets the percentage wrong."""
        ledger = check_mineral_loop(habitat_design_point())
        assert ledger.nitrogen.recycle_path_kg_per_sol > 0.0
        assert ledger.nitrogen.oxidation_path_recovered_kg_per_sol > 0.0
        for element in (ledger.phosphorus, ledger.potassium, ledger.sulfur):
            assert element.recycle_path_kg_per_sol == 0.0, (
                f"{element.element} has no recycle path -- only nitrogen does, because only "
                "protein hydrolysate goes back to the fermenter directly"
            )

    def test_the_recycle_path_matches_rev_e_section_2_5(self) -> None:
        """1.14 kg/sol of hydrolysate at 16% N = 0.18 kg N/sol."""
        ledger = check_mineral_loop(_rev_e_point())
        assert ledger.nitrogen.recycle_path_kg_per_sol == pytest.approx(0.18, rel=REV_E_TOLERANCE)

    def test_nitrogen_recovers_better_than_the_other_three(self) -> None:
        """The structural consequence of the second path, and the reason Rev E
        reports nitrogen separately from P, K and S."""
        ledger = check_mineral_loop(habitat_design_point())
        assert ledger.nitrogen.recovery_fraction > ledger.phosphorus.recovery_fraction

    @pytest.mark.parametrize("element", ["phosphorus", "potassium", "sulfur"])
    def test_single_path_elements_recover_at_exactly_the_sourced_efficiency(
        self, element: str
    ) -> None:
        """Rev E section 7.3 reports exactly 85% for all three, which is what
        makes its 98% nitrogen row the outlier."""
        recovery = getattr(check_mineral_loop(habitat_design_point()), element)
        assert recovery.recovery_fraction == pytest.approx(
            constant(_HABITAT, "mineral_recovery_efficiency"), rel=1e-9
        )

    def test_derived_nitrogen_recovery_is_below_rev_es_claimed_98_percent(self) -> None:
        """A DELIBERATE DISAGREEMENT, ASSERTED SO IT CANNOT BE QUIETLY LOST.

        Rev E section 7.3 reports 98% nitrogen recovery. Decomposed into its own
        two paths that requires the oxidation path to run at 97%, not the 85%
        Rev E states and which its own P, K and S rows all sit at exactly.
        Applying 85% consistently gives ~91%, and roughly quadruples the shipped
        nitrogen makeup. Rev E gives no basis for nitrogen recovering better
        than the other three through the same reactor.
        """
        ledger = check_mineral_loop(habitat_design_point())
        assert 0.88 < ledger.nitrogen.recovery_fraction < 0.94
        assert ledger.nitrogen.recovery_fraction < 0.98

    def test_every_element_still_needs_makeup(self) -> None:
        """A recovery loop that needed no makeup would mean mass appearing from
        nowhere. Rev E's own headline is 1,175 kg shipped reduced to ~91 kg,
        not to zero."""
        for element in check_mineral_loop(habitat_design_point()).elements:
            assert element.makeup_kg_per_sol > 0.0
            assert element.recovered_kg_per_sol < element.circulating_kg_per_sol
