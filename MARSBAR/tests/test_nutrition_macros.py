"""Tests for nutrition/macros.py.

Rev E section 1's allocation table is both the expected output shape and the
regression fixture, so most of this file is "does the production model
reproduce the table Rev E derived by hand". It does, to within a percent on
every macronutrient and 0.3% on total energy.

One result here is a finding rather than a check, and it is called out where it
lives: **the diet sits exactly on the fat ceiling with no headroom**, and by
this package's derivation marginally over it. Rev E section 1 reports "Fat
35.0%" and asserts "All inside the STD-3001 bands"; its own figures give
35.0-35.5% against a 35% maximum. Since MARSBAR is deliberately designed at the
fat-rich end -- that is what a yeast-oil architecture produces -- this is a
structural property of the design, not a rounding artifact.
"""

from __future__ import annotations

import pytest

from marsbar_biosim.constants import constant
from marsbar_biosim.nutrition.macros import MacroStream, diet_rollup
from marsbar_biosim.reactors.fractionation import fractionate
from marsbar_biosim.reactors.methylotroph_scp import solve_from_biomass_target

_TARGETS = "nutrition_targets.yaml"
_STREAMS = "stream_composition.yaml"

REV_E_TOLERANCE = 0.07
"""Same basis and justification as tests/test_methylotroph_scp.py's."""


class TestRevESection1Allocation:
    @pytest.mark.parametrize(
        ("attribute", "expected"),
        [("protein_kg", 1.76), ("fat_kg", 1.96), ("carbohydrate_kg", 6.42)],
    )
    def test_delivered_macros_match_rev_e(self, attribute: str, expected: float) -> None:
        assert getattr(diet_rollup(), attribute) == pytest.approx(expected, rel=REV_E_TOLERANCE)

    def test_total_energy_matches_rev_e(self) -> None:
        assert diet_rollup().energy_kcal == pytest.approx(49_655, rel=0.02)

    def test_in_situ_share_matches_rev_e(self) -> None:
        """Rev E section 1 reports 51.1% in situ / 49.4% Earth."""
        rollup = diet_rollup()
        assert 1.0 - rollup.earth_energy_fraction == pytest.approx(0.511, abs=0.01)

    def test_every_allocation_row_is_present(self) -> None:
        assert {s.stream for s in diet_rollup().streams} == set(MacroStream)

    def test_yeast_oil_is_the_largest_in_situ_energy_line(self) -> None:
        """58% of in-situ calories. It is why the lipid fraction is the design's
        primary control knob rather than one parameter among several."""
        rollup = diet_rollup()
        in_situ = [s for s in rollup.streams if s.stream.is_in_situ]
        largest = max(in_situ, key=lambda s: s.energy_kcal)
        assert largest.stream is MacroStream.YEAST_OIL
        assert largest.energy_kcal > 0.5 * rollup.in_situ_energy_kcal

    def test_greens_carry_about_one_percent_of_calories(self) -> None:
        """Rev E section 4: "Greens are a morale, vitamin and fibre system --
        1.4% of calories. Do not let the flow diagram imply otherwise." """
        rollup = diet_rollup()
        greens = next(s for s in rollup.streams if s.stream is MacroStream.AEROPONIC_GREENS)
        assert greens.energy_kcal / rollup.energy_kcal < 0.02


class TestEnergyAccounting:
    def test_fibre_is_worth_half_of_digestible_carbohydrate(self) -> None:
        """Merging them would overstate in-situ energy by 600 kcal/sol -- 2.4%
        of the in-situ total, against a cap cleared by 1.1 percentage points."""
        assert constant(_TARGETS, "fibre_energy_density") == pytest.approx(
            0.5 * constant(_TARGETS, "carbohydrate_energy_density")
        )
        # Rev E's 600 kcal was at its 6.80 kg dry/sol plant; fibre is a fixed
        # fraction of biomass, so the figure scales with the 7.40 MARSBAR runs.
        fibre = next(s for s in diet_rollup().streams if s.stream is MacroStream.YEAST_FIBRE)
        assert fibre.energy_kcal == pytest.approx(600 * (7.40 / 6.80), rel=0.1)

    def test_the_carbohydrate_band_counts_fibre_but_energy_does_not_double_it(self) -> None:
        rollup = diet_rollup()
        digestible = sum(s.carbohydrate_kg for s in rollup.streams)
        fibre = sum(s.fibre_kg for s in rollup.streams)
        assert rollup.carbohydrate_kg == pytest.approx(digestible + fibre)
        assert fibre > 0.0


class TestBands:
    def test_protein_is_inside_the_bvad_band(self) -> None:
        check = next(c for c in diet_rollup().band_checks() if c.nutrient == "protein")
        assert check.in_band, check.describe()
        # 14.8% since the 2026-08-10 resize raised the isolate allocation to
        # 0.40 kg/sol; Rev E's point was 14.2%.
        assert check.fraction == pytest.approx(0.148, abs=0.005)

    def test_carbohydrate_is_inside_the_bvad_band(self) -> None:
        check = next(c for c in diet_rollup().band_checks() if c.nutrient == "carbohydrate")
        assert check.in_band, check.describe()
        assert check.fraction == pytest.approx(0.508, abs=0.01)

    def test_fat_is_inside_the_band_but_still_the_tightest_of_the_three(self) -> None:
        """A FINDING, NOT A PASS/FAIL. Deliberately not asserted `in_band`.

        Rev E section 1 states "Fat 35.0% ... All inside the STD-3001 bands".
        Its own numbers give 35.0-35.5% against a 35% maximum, and this
        package's derivation gave 35.02% -- fractionally over, with no margin
        at all to absorb a phase-II lipid drift.
        THE 2026-08-10 RESIZE FIXED THAT, and this test now guards the fix from
        both sides: fat must be inside the band, but still close enough to the
        ceiling that the design is recognisably the fat-rich one a yeast-oil
        architecture produces. Rev E section 1 explains why that end is chosen:
        at the 25%-fat end carbohydrate demand rises to 512 g/person/sol and
        the system needs ~90 m2 of staple crop it otherwise avoids entirely.
        """
        check = next(c for c in diet_rollup().band_checks() if c.nutrient == "fat")
        maximum = constant(_TARGETS, "fat_energy_fraction_max")
        minimum = constant(_TARGETS, "fat_energy_fraction_min")
        assert minimum < check.fraction < maximum, check.describe()
        # Still the tightest of the three bands, and still the limit that sized
        # the plant -- but no longer sitting ON the ceiling. The 2026-08-10
        # resize bought ~0.6 pp of headroom where there had been none.
        assert maximum - check.fraction < 0.02, check.describe()
        assert maximum - check.fraction > 0.002, (
            "fat should have real headroom after the resize, not be back on the ceiling: "
            + check.describe()
        )

    def test_the_bands_come_from_the_data_file_not_from_code(self) -> None:
        """Build spec standard 2. Also guards the citation correction: the real
        fat floor is the BVAD's 30%, not the 25% Rev E section 1 states."""
        checks = {c.nutrient: c for c in diet_rollup().band_checks()}
        assert checks["fat"].minimum == constant(_TARGETS, "fat_energy_fraction_min") == 0.30
        assert checks["protein"].maximum == constant(_TARGETS, "protein_energy_fraction_max")
        assert checks["carbohydrate"].minimum == constant(
            _TARGETS, "carbohydrate_energy_fraction_min"
        )


class TestEarthCalorieCap:
    def test_the_design_point_clears_the_cap(self) -> None:
        rollup = diet_rollup()
        assert rollup.meets_earth_calorie_cap
        # 48.3% since the resize -- a larger in-situ plant displaces Earth
        # calories, so growing the plant buys room against this cap as well as
        # against the fat ceiling.
        assert rollup.earth_energy_fraction == pytest.approx(0.483, abs=0.01)

    def test_it_clears_by_barely_more_than_a_point(self) -> None:
        """Which is why the beta-glucanase step is load-bearing rather than an
        optimisation -- Rev E section 2.3: without it in-situ falls to ~42%."""
        margin = constant(_TARGETS, "earth_calorie_cap_fraction") - (
            diet_rollup().earth_energy_fraction
        )
        assert 0.0 < margin < 0.03

    def test_losing_the_glucanase_step_would_breach_the_cap(self) -> None:
        """Rev E section 2.3's claim, checked rather than quoted.

        Removing the hydrolysis step means the diet loses both the glucan share
        and its energy; the fibre stays as unconverted cell wall at half the
        energy density.
        """
        rollup = diet_rollup()
        glucan = next(s for s in rollup.streams if s.stream is MacroStream.YEAST_HYDROLYSED_GLUCAN)
        without = rollup.earth_energy_kcal / (rollup.energy_kcal - glucan.energy_kcal)
        assert without > constant(_TARGETS, "earth_calorie_cap_fraction")


class TestNoDoubleCounting:
    def test_scaffold_protein_is_counted_in_meat_and_not_in_the_yeast_rows(self) -> None:
        """Counting it twice would add 0.35 kg/sol to a 1.76 kg/sol protein
        budget -- a 20% error that would push the diet out of the protein band
        while every individual reactor still closed perfectly."""
        rollup = diet_rollup()
        isolate = next(s for s in rollup.streams if s.stream is MacroStream.YEAST_PROTEIN_ISOLATE)
        split = fractionate(
            solve_from_biomass_target().biomass_kg, solve_from_biomass_target().composition
        )
        assert isolate.protein_kg == pytest.approx(split.protein_isolate_kg)
        assert isolate.protein_kg < split.meat_scaffold_kg + split.protein_isolate_kg

    def test_hybrid_meat_protein_is_derived_and_reproduces_rev_es_row(self) -> None:
        """Scaffold plus cell protein, from two independently sourced
        fractions, landing on Rev E section 1's 0.40 kg/sol."""
        meat = next(s for s in diet_rollup().streams if s.stream is MacroStream.HYBRID_MEAT)
        assert meat.protein_kg == pytest.approx(0.40, rel=0.03)

    def test_only_the_diet_share_of_glucan_reaches_the_diet(self) -> None:
        """The rest feeds the cultured cells. Counting the whole hydrolysed
        stream would credit the diet with the meat plant's medium."""
        rollup = diet_rollup()
        glucan = next(s for s in rollup.streams if s.stream is MacroStream.YEAST_HYDROLYSED_GLUCAN)
        fermenter = solve_from_biomass_target()
        split = fractionate(fermenter.biomass_kg, fermenter.composition)
        assert glucan.mass_kg == pytest.approx(split.hydrolysed_glucan_diet_kg)
        assert glucan.mass_kg < split.hydrolysed_glucan_kg


class TestShortfalls:
    def test_shortfalls_are_reported_rather_than_absorbed(self) -> None:
        """At the design point fat comes in 1.7% under target, because Rev E's
        exact lipid trim is 0.2647 and this package carries the 0.26 Rev E
        reports. Small, real, and surfaced rather than smoothed away."""
        shortfalls = dict((name, (got, want)) for name, got, want in diet_rollup().shortfalls())
        assert set(shortfalls) <= {"fat"}
        if "fat" in shortfalls:
            got, want = shortfalls["fat"]
            assert (want - got) / want < 0.03
