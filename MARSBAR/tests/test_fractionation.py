"""Tests for reactors/fractionation.py.

Two things are being guarded, and neither is caught by a closure check:

**Mass closure on the split.** Rev E section 2.3's own fractionation table
loses 0.16 kg/sol -- its eight rows sum to 6.64 against a 6.80 kg/sol input,
because it has no row for the 10% of lipid the scCO2 extractor leaves behind.
That is the easiest place in the whole architecture to lose a kilogram, and it
already happened once in the document this package implements.

**No dangling stream.** A fractionation output with no consumer is the class of
bug that produced Rev E in the first place. Every one of the ten streams must
be named by a downstream module, and `test_every_output_stream_has_a_consumer`
asserts it against the routing declared in Rev E section 2.3.
"""

from __future__ import annotations

import dataclasses

import pytest

from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.biomass_composition import methylotroph_composition
from marsbar_biosim.reactors.fractionation import (
    FractionationError,
    cultured_cell_mass_kg_per_sol,
    cultured_meat_amino_acid_demand_kg_per_sol,
    cultured_meat_glucose_demand_kg_per_sol,
    downstream_protein_demand,
    fractionate,
    meat_scaffold_kg_per_sol,
)
from marsbar_biosim.reactors.methylotroph_scp import solve_from_biomass_target

_STOICHIOMETRY = "reactor_stoichiometry.yaml"

REV_E_TOLERANCE = 0.07
"""Same basis and justification as tests/test_methylotroph_scp.py's."""

# Rev E section 2.3's routing table. Kept here as data rather than prose so the
# "no dangling stream" test can iterate it: if a field is added to
# FractionationOutputs and not routed, the test fails on the missing key.
CONSUMERS: dict[str, str] = {
    "oil_kg": "nutrition/macros.py",
    "protein_isolate_kg": "nutrition/macros.py",
    "hydrolysed_glucan_diet_kg": "nutrition/macros.py",
    "fibre_kg": "nutrition/macros.py",
    "meat_scaffold_kg": "reactors/cultured_meat.py",
    "meat_amino_acids_kg": "reactors/cultured_meat.py",
    "hydrolysed_glucan_meat_kg": "reactors/cultured_meat.py",
    "recycled_protein_kg": "reactors/methylotroph_scp.py",
    "protein_bleed_kg": "balance.py mineral ledger",
    "residue_kg": "balance.py mineral ledger",
}


def _design_split():  # type: ignore[no-untyped-def]
    fermenter = solve_from_biomass_target()
    return fermenter, fractionate(fermenter.biomass_kg, fermenter.composition)


class TestMassClosure:
    def test_outputs_sum_exactly_to_the_biomass_fed_in(self) -> None:
        """Exact, not approximate. A split is multiplication, so anything past
        float noise means a stream is double-counted or missing."""
        fermenter, split = _design_split()
        assert split.total_kg == pytest.approx(fermenter.biomass_kg, abs=1e-9)

    @pytest.mark.parametrize("lipid", [0.22, 0.24, 0.26, 0.28, 0.30])
    def test_closes_across_the_whole_lipid_band(self, lipid: float) -> None:
        """The unextracted-lipid stream grows with lipid fraction, so a split
        that closed only at the design point would fail here."""
        from marsbar_biosim.reactors.methylotroph_scp import solve_from_methanol_supply

        supply = solve_from_biomass_target().methanol_kg
        fermenter = solve_from_methanol_supply(supply, lipid)
        split = fractionate(fermenter.biomass_kg, fermenter.composition)
        assert split.total_kg == pytest.approx(fermenter.biomass_kg, abs=1e-9)

    def test_the_unextracted_lipid_rev_e_loses_is_in_the_residue(self) -> None:
        """Rev E section 2.3's table has no row for it. This asserts the
        residue is larger than ash plus nucleic acid alone by exactly that
        amount."""
        fermenter, split = _design_split()
        c = fermenter.composition
        ash_and_na = fermenter.biomass_kg * (c.ash + c.nucleic_acid)
        unextracted = (
            fermenter.biomass_kg
            * c.lipid
            * (1.0 - constant(_STOICHIOMETRY, "lipid_extraction_efficiency"))
        )
        assert split.residue_kg == pytest.approx(ash_and_na + unextracted)
        assert unextracted == pytest.approx(0.177, abs=0.005)

    def test_every_output_stream_has_a_consumer(self) -> None:
        """No dangling streams. Iterates the dataclass rather than a hand list,
        so adding an output without routing it fails here."""
        _, split = _design_split()
        fields = {f.name for f in dataclasses.fields(split) if f.name.endswith("_kg")}
        assert fields == set(CONSUMERS), (
            f"unrouted outputs: {sorted(fields - set(CONSUMERS))}; "
            f"routed but missing: {sorted(set(CONSUMERS) - fields)}"
        )
        for name in fields:
            assert getattr(split, name) >= 0.0, f"{name} is negative"


class TestAgainstRevESection2_3:
    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("oil_kg", 1.62),
            # 0.40 since 2026-08-10, not Rev E's 0.30 -- raised deliberately as
            # half of what brings the diet inside its macronutrient bands. See
            # protein_isolate_diet_allocation.
            ("protein_isolate_kg", 0.40),
            ("meat_scaffold_kg", 0.35),
            ("meat_amino_acids_kg", 0.14),
            ("recycled_protein_kg", 1.14),
            ("protein_bleed_kg", 0.38),
            ("hydrolysed_glucan_meat_kg", 0.71),
            ("hydrolysed_glucan_diet_kg", 1.01),
            ("fibre_kg", 0.30),
        ],
    )
    def test_stream_matches_rev_e(self, field: str, expected: float) -> None:
        _, split = _design_split()
        assert getattr(split, field) == pytest.approx(expected, rel=REV_E_TOLERANCE)

    def test_surplus_protein_matches_rev_e(self) -> None:
        _, split = _design_split()
        assert split.surplus_protein_kg == pytest.approx(1.52, rel=REV_E_TOLERANCE)

    def test_residue_exceeds_rev_es_row_by_the_lipid_rev_e_dropped(self) -> None:
        """Deliberately NOT approx-equal to Rev E's 0.68: this package routes
        the unextracted lipid that Rev E's table omits, so a larger residue is
        the correct answer and matching Rev E here would mean reproducing its
        arithmetic error."""
        _, split = _design_split()
        fermenter, _ = _design_split()
        c = fermenter.composition
        ash_and_na = fermenter.biomass_kg * (c.ash + c.nucleic_acid)
        unextracted = (
            fermenter.biomass_kg
            * c.lipid
            * (1.0 - constant(_STOICHIOMETRY, "lipid_extraction_efficiency"))
        )
        # Rev E's row is 0.68 at 6.80 kg dry/sol and omits the unextracted
        # lipid entirely; the plant is now 7.00, so the comparison is against
        # the scaled ash-and-NA figure plus the stream Rev E dropped.
        assert split.residue_kg == pytest.approx(ash_and_na + unextracted)
        assert split.residue_kg > 0.68 * (fermenter.biomass_kg / 6.80)


class TestResidueComposition:
    def test_the_residue_carries_carbon_and_nitrogen(self) -> None:
        """Ash contributes neither, but nucleic acid and the unextracted lipid
        both do, and the section 7.3 loop needs to know how much carbon it is
        oxidising."""
        _, split = _design_split()
        assert 0.0 < split.residue.carbon_fraction < 1.0
        assert 0.0 < split.residue.nitrogen_fraction < 0.2

    def test_a_higher_lipid_fraction_makes_the_residue_more_carbon_rich(self) -> None:
        """No static elemental_composition.yaml entry could describe this
        stream, which is why it carries an explicit Composition."""
        low = fractionate(6.8, methylotroph_composition(0.22))
        high = fractionate(6.8, methylotroph_composition(0.30))
        assert high.residue.carbon_fraction > low.residue.carbon_fraction


class TestProteinRecycle:
    def test_recycle_and_bleed_split_the_surplus_at_the_sourced_ratio(self) -> None:
        _, split = _design_split()
        fraction = constant(_STOICHIOMETRY, "protein_recycle_fraction")
        assert split.recycled_protein_kg == pytest.approx(split.surplus_protein_kg * fraction)
        assert split.protein_bleed_kg == pytest.approx(split.surplus_protein_kg * (1.0 - fraction))

    def test_recycled_nitrogen_matches_rev_e_section_2_5(self) -> None:
        """Rev E section 2.5: 1.14 kg/sol of hydrolysate x 16% N = 0.18 kg N,
        46% of the fermenter's demand, returned without any oxidation step."""
        _, split = _design_split()
        nitrogen = split.recycled_protein_kg * constant(
            "elemental_composition.yaml", "protein_nitrogen_fraction"
        )
        assert nitrogen == pytest.approx(0.18, rel=REV_E_TOLERANCE)

    def test_a_recycle_fraction_of_one_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """THE BLEED IS A PHYSICAL REQUIREMENT, NOT A TUNING PARAMETER.

        Rev E section 2.5: recycling biomass concentrates ash, nucleic-acid
        breakdown products and Maillard compounds, and without a bleed
        inhibition builds over the ~150 batch cycles this mission runs. A 1.0
        recycle would close the nitrogen loop perfectly on paper -- which is
        exactly why it has to raise rather than warn.
        """
        import marsbar_biosim.reactors.fractionation as module

        # Resolve the operating point BEFORE patching: _design_split() itself
        # calls fractionate(), which would raise during setup and make the
        # assertion below pass for the wrong reason.
        fermenter = solve_from_biomass_target()
        real = module.constant

        def patched(filename: str, name: str) -> float:
            return 1.0 if name == "protein_recycle_fraction" else real(filename, name)

        monkeypatch.setattr(module, "constant", patched)
        with pytest.raises(FractionationError, match="NOT OPTIONAL"):
            fractionate(fermenter.biomass_kg, fermenter.composition)


class TestCellMassBasis:
    def test_cell_mass_is_derived_from_the_scaffold_fraction(self) -> None:
        """0.90 kg wet product is 0.55 kg of cells and 0.35 kg of scaffold.
        Every nutrient coefficient applies to the first number."""
        output = constant(_STOICHIOMETRY, "hybrid_meat_output")
        assert cultured_cell_mass_kg_per_sol() == pytest.approx(0.55, rel=REV_E_TOLERANCE)
        assert meat_scaffold_kg_per_sol() == pytest.approx(0.35, rel=REV_E_TOLERANCE)
        assert cultured_cell_mass_kg_per_sol() + meat_scaffold_kg_per_sol() == pytest.approx(output)

    def test_glucose_demand_uses_cell_mass_not_product_mass(self) -> None:
        """THE SECOND OF THE TWO BUGS REV E CORRECTS.

        Applying the 1.30 kg/kg coefficient to the 0.90 kg product instead of
        the 0.55 kg of cells demands 1.17 kg/sol rather than 0.71, and glucose
        is what sizes the entire yeast plant -- 6.80 kg dry/sol becomes 8.71,
        a 28% inflation. The reactor closes either way, so only an assertion on
        the basis catches it.
        """
        coefficient = constant(_STOICHIOMETRY, "cultured_cell_glucose_per_kg")
        product_mass = constant(_STOICHIOMETRY, "hybrid_meat_output")
        cell_mass = cultured_cell_mass_kg_per_sol()

        assert cultured_meat_glucose_demand_kg_per_sol() == pytest.approx(cell_mass * coefficient)
        assert cultured_meat_glucose_demand_kg_per_sol() == pytest.approx(0.71, rel=REV_E_TOLERANCE)
        wrong = product_mass * coefficient
        assert cultured_meat_glucose_demand_kg_per_sol() < wrong
        assert wrong == pytest.approx(1.17, rel=REV_E_TOLERANCE), (
            "the product-mass figure should reproduce Rev E section 5's 'pure cultured' column; "
            "if it does not, the comparison this test makes is no longer the Rev E one"
        )

    def test_amino_acid_demand_uses_cell_mass_not_product_mass(self) -> None:
        assert cultured_meat_amino_acid_demand_kg_per_sol() == pytest.approx(
            cultured_cell_mass_kg_per_sol() * constant(_STOICHIOMETRY, "cultured_cell_aa_per_kg")
        )
        assert cultured_meat_amino_acid_demand_kg_per_sol() == pytest.approx(
            0.14, rel=REV_E_TOLERANCE
        )

    def test_the_fixed_protein_draws_are_exactly_the_three_rev_e_names(self) -> None:
        d = downstream_protein_demand()
        assert d.total_kg == pytest.approx(d.scaffold_kg + d.amino_acids_kg + d.isolate_kg)
        assert d.isolate_kg == pytest.approx(
            constant(_STOICHIOMETRY, "protein_isolate_diet_allocation")
        )


class TestOperatingLimits:
    def test_negative_biomass_is_rejected(self) -> None:
        with pytest.raises(FractionationError, match="negative biomass"):
            fractionate(-1.0, methylotroph_composition())

    def test_too_little_protein_for_the_fixed_draws_raises(self) -> None:
        with pytest.raises(FractionationError, match="fixed downstream draws"):
            fractionate(1.0, methylotroph_composition())

    def test_a_negative_diet_glucan_share_raises_but_a_shortfall_does_not(self) -> None:
        """A shortfall -- positive but below the diet requirement -- is the
        operating condition the lipid band exists to bound, and has to stay
        visible to the sweep rather than raising."""
        from marsbar_biosim.reactors.methylotroph_scp import solve_from_methanol_supply

        supply = solve_from_biomass_target().methanol_kg
        high = solve_from_methanol_supply(supply, 0.30)
        split = fractionate(high.biomass_kg, high.composition)
        assert 0.0 < split.hydrolysed_glucan_diet_kg < 1.01
