"""Tests for control.py -- the C:N guard and the lipid-fraction sweep.

The sweep is the point of this file. Rev E section 2.2 states the control risk
in words ("the C:N setpoint is load-bearing ... band is roughly 0.22-0.30
lipid") and section 10 asks for alarm limits. What the sweep adds is the
quantity: **how far can phase-II actually drift before the diet stops closing.**

The answer is much sharper than Rev E's band implies, and that is the finding:
the two constraints close from opposite directions and their crossing points are
about 0.005 apart, not the 0.08 the stated band spans. Below the design point
extracted oil misses the fat budget; above it, hydrolysed glucan misses the
carbohydrate requirement. Rev E's 0.22-0.30 brackets the mechanism but is not a
safe operating band.
"""

from __future__ import annotations

import pytest

from marsbar_biosim.constants import constant
from marsbar_biosim.control import (
    Severity,
    check_lipid_band,
    diet_feasible_lipid_window,
    diet_feasible_operating_point,
    effective_lipid_fraction,
    evaluate_diet_operating_point,
    evaluate_lipid_excursion,
)
from marsbar_biosim.reactors.fractionation import fractionate
from marsbar_biosim.reactors.methylotroph_scp import solve_from_biomass_target

_STOICHIOMETRY = "reactor_stoichiometry.yaml"
_TARGETS = "nutrition_targets.yaml"

BAND_LOW = 0.22
BAND_HIGH = 0.30
"""Rev E section 2.2's stated C:N control band, restated as literals so a
change to the data file that silently widens the band fails these tests rather
than being absorbed by them. UNCHANGED by the 2026-08-10 resize -- the design
point moved within the band, the band did not move."""

REV_E_BIOMASS = 6.80
REV_E_LIPID = 0.2647
REV_E_ISOLATE = 0.30
"""Rev E's design point, kept as literals rather than read from the data file.

The plant was resized to 7.00 kg dry/sol on 2026-08-10 and the trim and isolate
allocation moved with it, so `constant()` no longer returns these. They are
retained because the tests below document WHY the design point moved -- and a
test that read the current constants for both sides of that comparison would
assert nothing at all."""


class TestBandLimitsComeFromRevE:
    def test_the_data_file_carries_rev_es_band(self) -> None:
        assert constant(_STOICHIOMETRY, "yeast_lipid_fraction_band_min") == BAND_LOW
        assert constant(_STOICHIOMETRY, "yeast_lipid_fraction_band_max") == BAND_HIGH

    def test_the_design_point_is_inside_the_band(self) -> None:
        design = constant(_STOICHIOMETRY, "yeast_lipid_fraction")
        assert BAND_LOW < design < BAND_HIGH

    def test_the_upper_alarm_is_above_the_setpoint(self) -> None:
        """The reconciliation brief proposed an upper alarm at ~0.24, which is
        BELOW the 0.26 nominal setpoint and would therefore fire continuously
        at the design point. An alarm limit that trips at nominal is not an
        alarm limit."""
        assert BAND_HIGH > constant(_STOICHIOMETRY, "yeast_lipid_fraction")


class TestLipidBandGuard:
    def test_no_alarm_at_the_design_point(self) -> None:
        alarms = [
            w
            for w in check_lipid_band(constant(_STOICHIOMETRY, "yeast_lipid_fraction"))
            if w.severity is not Severity.INFO
        ]
        assert alarms == []

    def test_above_the_band_alarms(self) -> None:
        warnings = check_lipid_band(0.34)
        assert [w.code for w in warnings] == ["LIPID_HIGH"]
        assert warnings[0].severity is Severity.ALARM

    def test_below_the_band_alarms(self) -> None:
        warnings = check_lipid_band(0.18)
        assert [w.code for w in warnings] == ["LIPID_LOW"]
        assert warnings[0].severity is Severity.ALARM

    def test_inside_but_near_an_edge_is_info_not_silence(self) -> None:
        """A design sitting on an edge should appear in the report as sitting
        on an edge, not as comfortable."""
        warnings = check_lipid_band(BAND_HIGH - 0.001)
        assert [w.code for w in warnings] == ["LIPID_NEAR_HIGH"]
        assert warnings[0].severity is Severity.INFO

    def test_the_warning_carries_the_measurement_and_the_limit(self) -> None:
        """So the report can build a table from a list of these without
        re-deriving anything."""
        warning = check_lipid_band(0.34)[0]
        assert warning.measured == 0.34
        assert warning.limit == BAND_HIGH
        assert "C:N" in warning.message


class TestEffectiveLipidFraction:
    def test_it_inverts_the_extractor_rather_than_reading_the_setpoint(self) -> None:
        """Lipid fraction is a fermenter *state*, not a readable setpoint. What
        a real plant observes is oil out against biomass harvested, so the guard
        has to work from that or it checks the setpoint against itself."""
        fermenter = solve_from_biomass_target()
        split = fractionate(fermenter.biomass_kg, fermenter.composition)
        assert effective_lipid_fraction(split.oil_kg, fermenter.biomass_kg) == pytest.approx(
            fermenter.composition.lipid, rel=1e-9
        )

    def test_zero_biomass_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="cannot infer"):
            effective_lipid_fraction(1.0, 0.0)


class TestLipidSweep:
    """Rev E section 2.2's control risk, quantified."""

    def test_biomass_falls_as_lipid_rises_at_fixed_methanol(self) -> None:
        """THE MECHANISM. Lipid is more reduced and more carbon-dense than the
        protein it displaces, so a fixed carbon supply buys less dry mass. The
        superficial reading -- glucan is a fixed 30%, so sugar cannot move -- is
        wrong for exactly this reason."""
        masses = [evaluate_lipid_excursion(x).biomass_kg_per_sol for x in (0.22, 0.26, 0.30)]
        assert masses[0] > masses[1] > masses[2]

    def test_diet_glucan_falls_and_oil_rises_across_the_band(self) -> None:
        """The two constraints move in opposite directions, which is what makes
        the operating window a window rather than a floor or a ceiling."""
        low, high = evaluate_lipid_excursion(0.22), evaluate_lipid_excursion(0.30)
        assert low.hydrolysed_glucan_diet_kg > high.hydrolysed_glucan_diet_kg
        assert low.oil_kg_per_sol < high.oil_kg_per_sol

    def test_the_diet_fails_at_both_edges_of_rev_es_band(self) -> None:
        """Rev E's band brackets the failure modes: fat at the bottom,
        carbohydrate at the top."""
        assert not evaluate_lipid_excursion(BAND_LOW).diet_closes
        assert not evaluate_lipid_excursion(BAND_HIGH).diet_closes

    def test_the_failure_at_the_low_edge_is_fat(self) -> None:
        codes = {w.code for w in evaluate_lipid_excursion(BAND_LOW).warnings}
        assert "DIET_FAT_SHORT" in codes
        assert "DIET_CARBOHYDRATE_SHORT" not in codes

    def test_the_failure_at_the_high_edge_is_carbohydrate(self) -> None:
        codes = {w.code for w in evaluate_lipid_excursion(BAND_HIGH).warnings}
        assert "DIET_CARBOHYDRATE_SHORT" in codes
        assert "DIET_FAT_SHORT" not in codes

    def test_the_earth_calorie_cap_breaches_below_the_band(self) -> None:
        """A third bound, and an unstated one: less oil means less in-situ
        energy, so the Earth share climbs through the 50% cap."""
        codes = {w.code for w in evaluate_lipid_excursion(0.20).warnings}
        assert "EARTH_CALORIE_CAP" in codes

    def test_outside_the_band_the_guard_alarms_as_well_as_the_diet_failing(self) -> None:
        for lipid in (0.20, 0.32):
            codes = {w.code for w in evaluate_lipid_excursion(lipid).warnings}
            assert codes & {"LIPID_LOW", "LIPID_HIGH"}, lipid

    def test_the_real_operating_window_is_far_narrower_than_the_stated_band(self) -> None:
        """THE HEADLINE CONTROL RESULT, and a disagreement with Rev E worth
        stating as a number rather than a caveat.

        Rev E section 2.2 gives the band as "roughly 0.22-0.30", which reads as
        an eight-point operating range. Sweeping at fixed methanol supply, the
        fat constraint is only satisfied above ~0.265 and the carbohydrate
        constraint only below ~0.264 -- so no lipid fraction satisfies both
        outright, and the design point sits within about a percent of each.
        The plant has essentially no margin on C:N, which is a much stronger
        statement than the band makes and belongs in the ConOps as one.
        """
        fat_target = constant("nutrition_targets.yaml", "fat_target")
        del fat_target  # the assertion below is on the in-situ oil budget

        closing = [
            x / 1000
            for x in range(int(BAND_LOW * 1000), int(BAND_HIGH * 1000) + 1, 2)
            if evaluate_lipid_excursion(x / 1000).diet_closes
        ]
        assert len(closing) <= 3, (
            f"expected the diet to close over at most a sliver of the stated band; it closed at "
            f"{closing}. If this widens, the sharpness of the control risk has changed and the "
            "ConOps statement needs revisiting"
        )


class TestDietFeasibility:
    """The structural result: the fat ceiling and the Earth-calorie cap pull in
    opposite directions, so the architecture is critically constrained on two
    limits at once."""

    def test_the_two_constraints_pull_in_opposite_directions(self) -> None:
        """Raising lipid raises fat's energy share; lowering it cuts in-situ
        calories and pushes the Earth share up. That opposition is what makes
        the feasible set a narrow window rather than a half-line."""
        from marsbar_biosim.nutrition.macros import DietRollup, diet_rollup

        def fat(rollup: DietRollup) -> float:
            return next(c for c in rollup.band_checks() if c.nutrient == "fat").fraction

        low, high = diet_rollup(lipid_fraction=0.23), diet_rollup(lipid_fraction=0.29)
        assert fat(high) > fat(low)
        assert high.earth_energy_fraction < low.earth_energy_fraction

    def test_the_feasible_window_is_narrow_but_non_empty(self) -> None:
        window = diet_feasible_lipid_window()
        assert window.is_feasible, window.describe()
        assert 0.005 < window.width < 0.05, (
            f"expected a window of a couple of percent; got {window.describe()}. A much wider "
            "one means a constraint has been relaxed; a much narrower one means the design has "
            "become infeasible."
        )

    def test_the_current_design_point_sits_inside_the_feasible_window(self) -> None:
        """What the 2026-08-10 resize was for. Rev E's trim sat just ABOVE this
        window -- see `test_rev_es_design_point_was_above_the_window`."""
        window = diet_feasible_lipid_window()
        assert window.design_point_is_inside, window.describe()

    def test_rev_es_design_point_was_above_the_window(self) -> None:
        """The finding that motivated the resize, pinned so the reason survives.

        Rev E's trim (0.2647) followed from its 1.62 kg/sol oil allocation at a
        6.80 kg/sol plant, and that put fat marginally over the BVAD 35%
        ceiling. Evaluated explicitly at Rev E's own numbers rather than via the
        current constants, which no longer hold them.
        """
        point = evaluate_diet_operating_point(REV_E_LIPID, REV_E_ISOLATE, REV_E_BIOMASS)
        assert point is not None
        assert not point.is_feasible, point.describe()
        assert point.fat_fraction > 0.35


class TestDietOperatingPoint:
    """Can the diet be brought inside ALL FOUR limits, and by which knob?

    Rev E's design point is out of band on fat (35.4% against a 35% ceiling).
    These pin the answer: yes, and it needs both a small lipid reduction and a
    small protein increase -- protein alone reaches exactly one zero-margin
    point and no region.
    """

    def test_the_current_design_point_meets_every_limit(self) -> None:
        """The whole objective of the 2026-08-10 resize: all three macro bands,
        the Earth-calorie cap AND the crew's calorie demand, together."""
        point = evaluate_diet_operating_point(
            constant(_STOICHIOMETRY, "yeast_lipid_fraction"),
            constant(_STOICHIOMETRY, "protein_isolate_diet_allocation"),
        )
        assert point is not None
        assert point.is_feasible, point.describe()
        assert point.energy_delivered_fraction >= 1.0, (
            "being in band and feeding the crew are different questions, and the resize was "
            "required to satisfy both: " + point.describe()
        )

    def test_the_resize_was_the_smallest_that_works(self) -> None:
        """A smaller plant cannot meet the bands and the calorie demand at once.

        6.85 kg dry/sol is infeasible outright and 6.90 clears every limit by
        0.05 pp, which is inside this model's own precision. The chosen 7.00 is
        the smallest clean figure above that; the entry in
        reactor_stoichiometry.yaml records the full curve.
        """
        target = constant(_STOICHIOMETRY, "yeast_output_target")
        assert target == pytest.approx(7.00)

        # Band feasibility alone is NOT the binding test -- 6.85 clears the
        # bands comfortably. What it cannot do is clear them while delivering
        # the crew's calorie demand, which is why the plant had to grow at all.
        # diet_feasible_operating_point() scores bands and the Earth cap only,
        # so the energy check is applied here explicitly.
        demand = constant(_TARGETS, "total_energy_demand")
        feasible_and_fed = [
            point
            for lipid_index in range(151)
            for isolate_index in range(31)
            if (
                point := evaluate_diet_operating_point(
                    0.150 + lipid_index * 0.001,
                    0.20 + isolate_index * 0.02,
                    6.85,
                )
            )
            is not None
            and point.is_feasible
            and point.energy_kcal >= demand
        ]
        assert feasible_and_fed == [], (
            "6.85 kg dry/sol should not be able to meet the bands and the calorie demand at "
            "once; if it now can, the diet model has changed and the minimum plant size needs "
            "re-deriving"
        )

    def test_a_feasible_operating_point_exists_at_rev_es_locked_plant(self) -> None:
        """No hardware change needed -- 6.80 kg dry/sol, two setpoints moved."""
        point = diet_feasible_operating_point()
        assert point is not None and point.is_feasible, (
            point.describe() if point else "no feasible point found"
        )
        assert point.biomass_kg_per_sol == pytest.approx(
            constant(_STOICHIOMETRY, "yeast_output_target")
        )

    def test_the_design_moved_to_less_lipid_and_more_protein(self) -> None:
        """Both knobs, in opposite directions. Lowering the lipid fraction
        moves fat off its ceiling; raising the isolate allocation spends
        surplus protein that was being recycled and bled, adding non-fat
        calories that dilute fat further and displace Earth calories."""
        assert constant(_STOICHIOMETRY, "yeast_lipid_fraction") < REV_E_LIPID
        assert constant(_STOICHIOMETRY, "protein_isolate_diet_allocation") > REV_E_ISOLATE

    def test_protein_alone_reaches_exactly_one_zero_margin_point(self) -> None:
        """THE ANSWER TO "CAN MORE PROTEIN FIX IT". At Rev E's lipid fraction,
        raising the isolate allocation drives protein up toward its 15%
        ceiling and carbohydrate down toward its 50% floor at the same rate it
        pulls fat off its 35% ceiling. All three meet at isolate ~0.425 kg/sol
        -- protein 15.00%, fat 35.00%, carbohydrate 50.00% -- so the diet is
        feasible there and nowhere else on that line, with no margin at all.
        """
        best = max(
            (
                p
                for p in (
                    evaluate_diet_operating_point(REV_E_LIPID, 0.20 + i * 0.005, REV_E_BIOMASS)
                    for i in range(300)
                )
                if p is not None
            ),
            key=lambda p: p.worst_margin,
        )
        assert best.isolate_kg == pytest.approx(0.425, abs=0.01)
        assert abs(best.worst_margin) < 0.001, (
            "protein alone should reach a knife edge, not a region: " + best.describe()
        )

    def test_growing_the_plant_buys_margin_and_closes_the_calorie_gap(self) -> None:
        """Being in band and feeding the crew are different questions. Every
        in-band point at the locked plant under-delivers energy; a larger plant
        fixes both."""
        locked = diet_feasible_operating_point()
        grown = diet_feasible_operating_point(biomass_kg_per_sol=8.0)
        assert locked is not None and grown is not None
        assert grown.worst_margin > locked.worst_margin
        assert locked.energy_delivered_fraction < 1.0
        assert grown.energy_delivered_fraction > 1.0
