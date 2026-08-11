"""Tests for reactors/methylotroph_scp.py and reactors/biomass_composition.py.

The real gates here are two independent cross-checks, not the closure check.
`balance.check_closure()` verifies the reactor is self-consistent, which it
would be even if the composition were wrong. What establishes that the model
describes Rev E's organism is:

1. the elemental balance and the degree-of-reduction balance agreeing with
   *each other* on oxygen demand, and
2. both agreeing with Rev E section 2.4's independently hand-derived figures.
"""

from __future__ import annotations

import math

import pytest

from marsbar_biosim.balance import check_closure
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.biomass_composition import (
    MacromolecularComposition,
    amounts_from_formula,
    methylotroph_composition,
    oxygen_from_degree_of_reduction,
)
from marsbar_biosim.reactors.methylotroph_scp import (
    METHANOL_DEGREE_OF_REDUCTION,
    MethylotrophError,
    MethylotrophSCPReactor,
    biomass_yield_on_methanol,
    protein_amounts,
    protein_degree_of_reduction,
    solve_from_biomass_target,
    solve_from_methanol_supply,
)

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"

REV_E_TOLERANCE = 0.07
"""Relative agreement required with a Rev E section 2.4 figure.

JUSTIFIED, not picked. Rev E is a hand-built first-principles estimate with no
vendor data, and its section 2.4 numbers were derived by a different route than
this package's: Rev E worked from mass yields and stated composition, while
`biomass_composition.py` derives an elemental formula from that composition and
closes a full C/H/O/N balance. The two agree to 0.1% on methanol, 2.6% on
oxygen, 3.0% on CO2 and 6.2% on biomass nitrogen. 7% covers the largest of
those with a little room, and is far tighter than the disagreements this suite
exists to surface -- Rev E's own internal inconsistencies run 19% (the section
8.1 CO2 row) to 100% (the section 5 cultured-cell oxygen figure).

Deliberately NOT loose enough to accommodate the generic CH1.8O0.5N0.2 formula,
which would miss Rev E's nitrogen by 99%.
"""


def _rev_e(name: str, derived: float, expected: float) -> None:
    assert derived == pytest.approx(expected, rel=REV_E_TOLERANCE), (
        f"{name}: derived {derived:.4f} vs Rev E section 2.4's {expected}. Disagreement beyond "
        f"{100 * REV_E_TOLERANCE:.0f}% means the composition model and Rev E have diverged -- "
        "report it, do not widen this tolerance"
    )


class TestCompositionModel:
    def test_design_composition_is_near_rev_es_section_2_2(self) -> None:
        """Rev E reports "26% lipid / 34% protein". MARSBAR runs 25.05 / 34.95
        since the 2026-08-10 resize -- the lipid fraction came down as part of
        bringing the diet inside its bands, and protein rose to match, since
        the two are locked by the 0.60 invariant. Within a point of Rev E, and
        deliberately so: a large departure would mean the organism model had
        changed rather than the design point."""
        c = methylotroph_composition()
        assert c.lipid == pytest.approx(0.26, abs=0.012)
        assert c.protein == pytest.approx(0.34, abs=0.012)
        assert c.glucan == pytest.approx(0.30)
        assert c.ash == pytest.approx(0.06)
        assert c.nucleic_acid == pytest.approx(0.04)
        assert c.lipid + c.protein + c.glucan + c.ash + c.nucleic_acid == pytest.approx(1.0)

    def test_lipid_fraction_is_derived_from_the_oil_allocation(self) -> None:
        """Rev E section 2.2: "L is what makes oil land exactly on the
        dietary fat budget at that biomass." The trim is derived from the oil
        target rather than read off a stated percentage, which is what keeps
        the two consistent when the plant is resized."""
        oil = constant(_STOICHIOMETRY, "yeast_extracted_oil_target")
        biomass = constant(_STOICHIOMETRY, "yeast_output_target")
        extraction = constant(_STOICHIOMETRY, "lipid_extraction_efficiency")
        assert constant(_STOICHIOMETRY, "yeast_lipid_fraction") == pytest.approx(
            oil / (biomass * extraction), abs=5e-5
        )

    def test_the_derived_trim_makes_extracted_oil_hit_the_target(self) -> None:
        """The end-to-end consequence, through the fractionation split.

        Checked against `extracted_oil_kg`, the extractor's GROSS output, not
        `oil_kg`, which is net of the hybrid-meat binder draw. Comparing the
        diet share would infer a lipid fraction below what the fermenter is
        really running at, by exactly the binder.
        """
        from marsbar_biosim.reactors.fractionation import fractionate

        b = solve_from_biomass_target()
        split = fractionate(b.biomass_kg, b.composition)
        assert split.extracted_oil_kg == pytest.approx(
            constant(_STOICHIOMETRY, "yeast_extracted_oil_target"), rel=1e-3
        )
        assert split.oil_kg < split.extracted_oil_kg

    def test_yaml_protein_fraction_agrees_with_the_invariant_the_code_uses(self) -> None:
        """`yeast_protein_fraction` is carried for readers; the code derives it
        from `0.60 - lipid`. This is what stops the two drifting apart."""
        derived = constant(_STOICHIOMETRY, "yeast_protein_plus_lipid_fraction") - constant(
            _STOICHIOMETRY, "yeast_lipid_fraction"
        )
        assert derived == pytest.approx(constant(_STOICHIOMETRY, "yeast_protein_fraction"))

    @pytest.mark.parametrize("lipid", [0.22, 0.24, 0.26, 0.28, 0.30])
    def test_composition_sums_to_one_across_the_whole_control_band(self, lipid: float) -> None:
        """Sweeping lipid must move protein in step. A sweep that did not would
        silently create or destroy mass in every downstream balance."""
        c = methylotroph_composition(lipid)
        assert c.lipid + c.protein + c.glucan + c.ash + c.nucleic_acid == pytest.approx(1.0)

    def test_a_composition_that_does_not_sum_to_one_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="must sum to 1.0"):
            MacromolecularComposition(
                lipid=0.26, protein=0.34, glucan=0.30, ash=0.06, nucleic_acid=0.10
            )

    def test_derived_nitrogen_content_matches_rev_e_not_the_generic_formula(self) -> None:
        """The single most consequential departure from the superseded model.

        Rev E section 2.5's fermenter nitrogen demand (0.39 kg N/sol at
        6.80 kg dry/sol) implies 5.7% N. The generic CH1.8O0.5N0.2 implies
        11.39%. Using the generic formula would halve the apparent recovery of
        the Rev E section 2.5 protein-recycle loop while every balance closed.
        """
        derived = methylotroph_composition().formula().nitrogen_fraction
        rev_e_implied = 0.39 / 6.80
        generic = constant(_ELEMENTAL, "microbial_biomass_nitrogen_fraction")

        # Compared as a FRACTION, not as an absolute: the plant was resized to
        # 7.00 kg dry/sol on 2026-08-10, so total biomass nitrogen no longer
        # compares with Rev E's 0.39 kg/sol. The composition is what is being
        # checked here. 10% rather than 7% because the design lipid fraction
        # also moved (0.2647 -> 0.2560), which raises protein and with it
        # nitrogen -- a real design change, not model drift.
        assert derived == pytest.approx(rev_e_implied, rel=0.10)
        assert generic > 1.8 * derived, (
            "the generic formula should be nearly double this composition's nitrogen content; "
            "if it is not, one of them has changed and the reason to prefer the derived one "
            "needs re-checking"
        )

    def test_lipid_raises_degree_of_reduction_and_carbon_density(self) -> None:
        """The mechanism behind the whole control band: lipid is both more
        reduced and more carbon-dense than what it displaces."""
        low, high = (methylotroph_composition(x).formula() for x in (0.22, 0.30))
        assert high.degree_of_reduction > low.degree_of_reduction
        assert high.carbon_fraction > low.carbon_fraction


class TestStoichiometry:
    def test_step_closes_on_mass_carbon_and_nitrogen(self) -> None:
        check_closure(MethylotrophSCPReactor().step(None, MissionClock()))  # type: ignore[arg-type]

    def test_elemental_and_degree_of_reduction_balances_agree_on_oxygen(self) -> None:
        """The check that the composition and the reaction describe one organism.

        Two independent routes to the same number: a full C/H/O/N balance, and
        an electron balance that never looks at hydrogen or oxygen counts
        directly. They agree to machine precision, so the tolerance here is
        float noise rather than a modelling allowance.
        """
        b = solve_from_biomass_target()
        f = b.formula

        substrate_electrons = (
            b.methanol_kg * 1000.0 / constant(_ELEMENTAL, "methanol_molar_mass")
        ) * METHANOL_DEGREE_OF_REDUCTION + (
            protein_amounts(b.recycled_protein_kg).carbon_mol * protein_degree_of_reduction()
        )
        biomass_electrons = amounts_from_formula(f, b.biomass_kg).carbon_mol * f.degree_of_reduction
        from_electrons = oxygen_from_degree_of_reduction(
            substrate_electrons, biomass_electrons, 0.0
        )
        from_elements = b.oxygen_kg * 1000.0 / constant(_ELEMENTAL, "o2_molar_mass")

        assert from_electrons == pytest.approx(from_elements, rel=1e-9)

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("biomass_kg", 6.80),
            ("methanol_kg", 15.7),
            ("oxygen_kg", 14.5),
            ("carbon_dioxide_kg", 11.0),
            ("recycled_protein_kg", 1.14),
            ("biomass_from_protein_kg", 0.51),
        ],
    )
    def test_matches_rev_e_section_2_4(self, field: str, expected: float) -> None:
        """Evaluated AT REV E'S design point (6.80 kg dry/sol, 0.2647 lipid,
        0.30 kg/sol isolate), not MARSBAR's 7.40. The question is whether this
        package reproduces Rev E's hand-derived stoichiometry -- it does, within
        2.3% on every field -- and that is independent of how big a plant
        MARSBAR chose to build."""
        _rev_e(field, getattr(solve_from_biomass_target(6.80, 0.2647, 0.30), field), expected)

    def test_biomass_nitrogen_scales_from_rev_es_section_2_5_figure(self) -> None:
        """Rev E's 0.39 kg N/sol was at its own 6.80 kg dry/sol plant. Checked
        at that point, so this is about the composition rather than about how
        big a plant MARSBAR chose; the design-point figure is larger simply
        because the plant is."""
        rev_e = solve_from_biomass_target(6.80, 0.2647, 0.30)
        _rev_e("biomass N", rev_e.biomass_kg * rev_e.formula.nitrogen_fraction, 0.39)
        assert (
            solve_from_biomass_target().biomass_kg
            * solve_from_biomass_target().formula.nitrogen_fraction
            > rev_e.biomass_kg * rev_e.formula.nitrogen_fraction
        )

    def test_yield_on_methanol_returns_the_sourced_value_at_the_design_point(self) -> None:
        """By construction -- the electron yield is back-derived from it. The
        test guards the construction, so a refactor cannot quietly change what
        Rev E's 0.40 kg/kg means."""
        assert biomass_yield_on_methanol(methylotroph_composition()) == pytest.approx(
            constant(_STOICHIOMETRY, "yeast_biomass_yield_on_methanol"), rel=1e-9
        )

    def test_mass_yield_falls_as_lipid_rises(self) -> None:
        """Why a fixed methanol supply buys less dry mass at higher lipid, and
        therefore why sugar output -- 30% of whatever mass there is -- falls."""
        yields = [
            biomass_yield_on_methanol(methylotroph_composition(x)) for x in (0.22, 0.26, 0.30)
        ]
        assert yields[0] > yields[1] > yields[2]

    def test_the_two_solvers_are_inverses(self) -> None:
        """`solve_from_biomass_target` and `solve_from_methanol_supply` close
        the same protein-recycle fixed point from opposite ends."""
        target = solve_from_biomass_target()
        assert solve_from_methanol_supply(target.methanol_kg).biomass_kg == pytest.approx(
            target.biomass_kg, rel=1e-9
        )

    def test_mineral_nutrient_draw_is_the_non_chon_mass(self) -> None:
        """The stream that closes total mass while every elemental balance
        already closed without it."""
        b = solve_from_biomass_target()
        expected = b.biomass_kg * b.composition.non_chon_fraction() - (
            b.recycled_protein_kg * constant(_ELEMENTAL, "protein_sulfur_fraction")
        )
        assert b.mineral_nutrients_kg == pytest.approx(expected, rel=1e-12)
        assert b.mineral_nutrients_kg > 0.4, "should be ~0.45 kg/sol; a near-zero value means "
        "the ash and sulfur terms have been dropped from the composition"

    def test_per_tick_rates_scale_through_the_mission_clock(self) -> None:
        """Guardrail 2: no module outside clock.py converts sol to tick."""
        clock = MissionClock()
        request = MethylotrophSCPReactor().step(None, clock)  # type: ignore[arg-type]
        methanol = next(f for f in request.consumes if f.resource_type == "Methanol")
        assert methanol.rate == pytest.approx(
            solve_from_biomass_target().methanol_kg / clock.ticks_per_sol
        )

    def test_power_includes_the_fractionation_train(self) -> None:
        """Fractionation is a mass split with no BioSim module of its own, so
        its 3.2 kW has to be attributed here or the subsystem is under-reported
        by ~9% in the ledger the scored power breakdown comes from."""
        power = solve_from_biomass_target().power_w
        assert power == pytest.approx(
            constant(_STOICHIOMETRY, "fermenter_power")
            + constant(_STOICHIOMETRY, "fractionation_train_power")
        )
        assert power > constant(_STOICHIOMETRY, "fermenter_power")


class TestOperatingLimits:
    def test_a_lipid_fraction_above_the_protein_invariant_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="negative protein"):
            methylotroph_composition(0.7)

    def test_a_biomass_target_too_small_to_meet_the_fixed_protein_draws_raises(self) -> None:
        """An operating limit, not a coding error: below this the hybrid-meat
        scaffold, amino-acid and isolate demands cannot all be met, so Rev E
        section 2.5's recycle loop has no feed."""
        with pytest.raises(MethylotrophError, match="no surplus to recycle"):
            solve_from_biomass_target(1.0)

    def test_nothing_in_the_balance_is_nan_or_negative(self) -> None:
        b = solve_from_biomass_target()
        for name in (
            "biomass_kg",
            "methanol_kg",
            "oxygen_kg",
            "carbon_dioxide_kg",
            "ammonia_kg",
            "water_kg",
            "mineral_nutrients_kg",
        ):
            value = getattr(b, name)
            assert math.isfinite(value) and value > 0.0, f"{name} is {value!r}"
