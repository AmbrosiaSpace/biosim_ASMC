"""Tests for reactors/cultured_meat.py.

THE TWO TESTS THAT MATTER ARE NOT THE CLOSURE TEST. Rev E was written because
two errors got through a model that closed perfectly at every boundary:

1. the glucose coefficient applied to product mass instead of cell mass,
   inflating the yeast plant 28%; and
2. the feed routed as protein where glucose was needed.

Neither is visible from inside this reactor -- it balances either way, because
its own arithmetic does not care which number it was handed. Only assertions on
the *basis* and on the *wiring* catch them, so those come first here.
"""

from __future__ import annotations

import pytest

from marsbar_biosim.balance import check_closure
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.cultured_meat import (
    CulturedMeatError,
    CulturedMeatReactor,
    solve_cultured_meat,
)
from marsbar_biosim.reactors.fractionation import fractionate
from marsbar_biosim.reactors.methylotroph_scp import solve_from_biomass_target

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"

REV_E_TOLERANCE = 0.07
"""Same basis and justification as tests/test_methylotroph_scp.py's."""


def _design_split():  # type: ignore[no-untyped-def]
    fermenter = solve_from_biomass_target()
    return fractionate(fermenter.biomass_kg, fermenter.composition)


class TestFeedMatchesFractionation:
    """The bug that motivated Rev E: the feed and the split have to agree.

    These compare the reactor's demand against what `fractionation.py` actually
    routes to it, rather than against a constant either module could get wrong
    on its own. A change to the scaffold fraction, the glucose coefficient or
    the hydrolysis conversion that reaches one module and not the other fails
    here.
    """

    def test_glucose_demand_equals_the_glucan_share_routed_to_meat(self) -> None:
        assert solve_cultured_meat().glucose_kg == pytest.approx(
            _design_split().hydrolysed_glucan_meat_kg
        )

    def test_amino_acid_demand_equals_the_amino_acids_routed_to_meat(self) -> None:
        assert solve_cultured_meat().amino_acids_kg == pytest.approx(
            _design_split().meat_amino_acids_kg
        )

    def test_scaffold_demand_equals_the_scaffold_routed_to_meat(self) -> None:
        assert solve_cultured_meat().scaffold_kg == pytest.approx(_design_split().meat_scaffold_kg)

    def test_the_sugar_feed_is_carbohydrate_and_the_amino_feed_is_protein(self) -> None:
        """The routing error itself, asserted at the resource-type level.

        Rev E's predecessor sent protein where glucose was needed. Since both
        are organic kilograms, a mass balance cannot tell them apart -- only the
        resource type and its elemental composition can.
        """
        request = CulturedMeatReactor().step(None, MissionClock())  # type: ignore[arg-type]
        consumed = {f.resource_type: f for f in request.consumes}

        assert "HydrolysedGlucan" in consumed, "the sugar feed must be a carbohydrate stream"
        assert "AminoAcids" in consumed, "the nitrogen feed must be a protein stream"
        assert (
            constant(_ELEMENTAL, "generic_carbohydrate_nitrogen_fraction") == 0.0
        ), "the sugar stream must carry no nitrogen, or the two feeds are interchangeable"
        assert constant(_ELEMENTAL, "protein_nitrogen_fraction") > 0.0


class TestCellMassBasis:
    """The 28% error. Coefficients apply to cell mass, never to product mass."""

    def test_product_splits_into_cells_and_scaffold(self) -> None:
        m = solve_cultured_meat()
        assert m.cell_mass_wet_kg + m.scaffold_kg == pytest.approx(m.product_wet_kg)
        assert m.cell_mass_wet_kg == pytest.approx(0.55, rel=REV_E_TOLERANCE)
        assert m.scaffold_kg == pytest.approx(0.35, rel=REV_E_TOLERANCE)

    def test_glucose_is_the_cell_mass_coefficient_not_the_product_one(self) -> None:
        m = solve_cultured_meat()
        coefficient = constant(_STOICHIOMETRY, "cultured_cell_glucose_per_kg")

        assert m.glucose_kg == pytest.approx(m.cell_mass_wet_kg * coefficient)
        assert m.glucose_kg != pytest.approx(m.product_wet_kg * coefficient)
        assert m.glucose_kg == pytest.approx(0.71, rel=REV_E_TOLERANCE)

    def test_the_product_mass_basis_reproduces_rev_es_pure_cultured_column(self) -> None:
        """Establishes that the number being guarded against is the Rev E one:
        0.90 kg x 1.30 = 1.17 kg/sol, exactly Rev E section 5's 'Pure cultured'
        glucose row, which sizes the yeast plant at 8.71 rather than 6.80."""
        wrong = constant(_STOICHIOMETRY, "hybrid_meat_output") * constant(
            _STOICHIOMETRY, "cultured_cell_glucose_per_kg"
        )
        assert wrong == pytest.approx(1.17, rel=REV_E_TOLERANCE)
        assert solve_cultured_meat().glucose_kg < 0.7 * wrong

    def test_amino_acids_are_on_the_same_basis(self) -> None:
        m = solve_cultured_meat()
        assert m.amino_acids_kg == pytest.approx(
            m.cell_mass_wet_kg * constant(_STOICHIOMETRY, "cultured_cell_aa_per_kg")
        )

    def test_cells_are_reacted_dry_and_the_water_is_carried_not_dropped(self) -> None:
        """Quoted wet by Rev E; an elemental balance needs the dry mass, and
        the difference is real mass that has to leave with the product."""
        m = solve_cultured_meat()
        dry_fraction = constant(_STOICHIOMETRY, "cultured_cell_dry_matter_fraction")
        assert m.cell_mass_dry_kg == pytest.approx(m.cell_mass_wet_kg * dry_fraction)
        assert m.cell_water_kg == pytest.approx(m.cell_mass_wet_kg - m.cell_mass_dry_kg)
        assert m.cell_water_kg > 0.4, "most of the wet cell mass should be water"


class TestScaffoldPassThrough:
    def test_scaffold_is_consumed_and_re_emitted_inside_the_product(self) -> None:
        """Not metabolized. It is yeast protein arriving in the diet as meat."""
        request = CulturedMeatReactor().step(None, MissionClock())  # type: ignore[arg-type]
        scaffold = next(f for f in request.consumes if f.resource_type == "MeatScaffold")
        product = next(f for f in request.produces if f.resource_type == "HybridMeat")
        assert scaffold.rate < product.rate
        assert scaffold.rate == pytest.approx(
            product.rate * constant(_STOICHIOMETRY, "hybrid_meat_scaffold_fraction")
        )

    def test_the_product_carries_the_scaffolds_nitrogen(self) -> None:
        """If the scaffold were dropped rather than passed through, the
        product's nitrogen fraction would collapse to the cells' alone."""
        m = solve_cultured_meat()
        cells_only = (
            m.cell_mass_dry_kg * constant(_ELEMENTAL, "microbial_biomass_nitrogen_fraction")
        ) / m.product_wet_kg
        assert m.product_composition.nitrogen_fraction > 1.5 * cells_only


class TestStoichiometry:
    def test_step_closes_on_mass_carbon_and_nitrogen(self) -> None:
        check_closure(CulturedMeatReactor().step(None, MissionClock()))  # type: ignore[arg-type]

    @pytest.mark.parametrize("recycle", [0.0, 0.2, 0.5, 0.8, 0.9])
    def test_closes_across_rev_e_section_11s_swept_recycle_range(self, recycle: float) -> None:
        """Rev E section 11 item 4 keeps this a sweep, not a point value:
        "Drives water draw between 45 and 225 L/sol -- the widest uncertainty
        band remaining." """
        reactor = CulturedMeatReactor(medium_recycle_fraction=recycle)
        check_closure(reactor.step(None, MissionClock()))  # type: ignore[arg-type]

    def test_recycling_reduces_fresh_water_but_not_nutrient_metabolism(self) -> None:
        wet, dry = solve_cultured_meat(medium_recycle_fraction=0.0), solve_cultured_meat(
            medium_recycle_fraction=0.9
        )
        assert dry.fresh_medium_liters < wet.fresh_medium_liters
        assert dry.glucose_kg == pytest.approx(wet.glucose_kg)
        assert dry.carbon_dioxide_kg == pytest.approx(wet.carbon_dioxide_kg)

    def test_fresh_medium_at_the_design_recycle_matches_rev_e_section_5(self) -> None:
        assert solve_cultured_meat().fresh_medium_liters == pytest.approx(55.0, rel=REV_E_TOLERANCE)

    def test_surplus_nitrogen_is_emitted_rather_than_dropped(self) -> None:
        """This reactor is a nitrogen SOURCE -- the amino-acid feed carries more
        than the cells retain, and real mammalian culture excretes the rest.
        Dropping it would leave nitrogen in and none out."""
        m = solve_cultured_meat()
        assert m.surplus_nitrogen_kg > 0.0
        request = CulturedMeatReactor().step(None, MissionClock())  # type: ignore[arg-type]
        assert any(f.resource_type == "Nitrogen" for f in request.produces)

    def test_carbon_dioxide_is_consistent_with_the_carbon_oxidised(self) -> None:
        """Rev E section 5 books 1.0 kg CO2/sol against 0.4 kg O2/sol, which are
        not consistent with each other -- oxidising that much carbon needs at
        least ~0.73 kg of O2. This asserts the derived pair is self-consistent,
        and deliberately does not assert Rev E's oxygen figure."""
        m = solve_cultured_meat()
        assert m.carbon_dioxide_kg == pytest.approx(1.0, rel=0.2)
        assert m.oxygen_kg > 0.7, (
            "oxidising ~1.1 kg CO2/sol worth of carbon cannot take Rev E section 5's stated "
            "0.4 kg O2/sol; if this passes at a lower value the balance has stopped being "
            "self-consistent"
        )


class TestOperatingLimits:
    def test_a_fully_closed_medium_loop_is_rejected(self) -> None:
        with pytest.raises(CulturedMeatError, match=r"outside \[0, 1\)"):
            solve_cultured_meat(medium_recycle_fraction=1.0)

    def test_a_negative_recycle_fraction_is_rejected(self) -> None:
        with pytest.raises(CulturedMeatError, match=r"outside \[0, 1\)"):
            solve_cultured_meat(medium_recycle_fraction=-0.1)

    def test_output_rate_is_configurable_and_scales_the_feed(self) -> None:
        half = solve_cultured_meat(product_wet_kg_per_sol=0.45)
        assert half.glucose_kg == pytest.approx(0.5 * solve_cultured_meat().glucose_kg)
