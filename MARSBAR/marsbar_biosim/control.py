"""Setpoint policy and the diagnostics that have to reach the report.

Build spec section 6 scopes this module around throttling `OGS` when biological
oxygen suffices, CO2 routing, staggered harvest scheduling and reactor turndown
near store capacity. Rev E adds a policy the build spec could not have
anticipated, because it comes out of a decision made after the spec was
written: **the phase-II C:N setpoint is load-bearing, and drift breaks the
diet.**

WHY A GUARD AND NOT A COMMENT. Rev E section 2.2 and section 10 both flag it,
and section 10's TRL table asks for "alarm limits + online C:N monitoring" as
the mitigation for the one TRL-7 item in the calorie path. The failure mode is
the kind this project's guardrails exist for: nothing fails, nothing raises,
every reactor still closes, and the diet quietly stops meeting its
macronutrient targets several weeks before anyone notices.

    "Control risk: the C:N setpoint is load-bearing. Drift upward in phase II
    cuts sugar output and the diet stops closing; drift downward overshoots
    protein. Band is roughly 0.22-0.30 lipid. Requires an alarm limit in the
    ConOps."                                            -- Rev E section 2.2

TWO CHECKS, NOT ONE, and the second is the real one. `check_lipid_band()`
compares the effective lipid fraction against Rev E's declared limits -- cheap,
and it is what an operator would see on a panel. `check_diet_closure()` runs
the production model and asks whether the diet actually still meets its
targets. The band is a proxy; the diet is the thing. They are reported
separately because they can disagree, and when they do the diet wins.

WHAT THIS MODULE DELIBERATELY DOES NOT DO YET. Harvest and replant scheduling
across staggered shelves, CO2 routing between the grow bay and the PBR, and
`OGS` power throttling are all build spec section 6 scope and all need
`scenario.py`'s tick loop, which does not exist. They are not stubbed here:
a stub that returns "no action" reads to a reviewer as a policy that decided
to do nothing (the same reasoning that keeps BioSim's `Pyrolizer` out of the
config -- CLAUDE.md guardrail 10).

Warnings are typed and returned, never printed and never logged-and-swallowed.
That mirrors how the build spec treats `actualFlowRates < desiredFlowRates`:
"the starvation diagnostic -- surface it; actual < desired must reach the
report, not be absorbed silently."
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from marsbar_biosim.constants import constant
from marsbar_biosim.nutrition.macros import DietRollup, diet_rollup
from marsbar_biosim.reactors.methylotroph_scp import solve_from_methanol_supply

_STOICHIOMETRY = "reactor_stoichiometry.yaml"
_TARGETS = "nutrition_targets.yaml"


class Severity(StrEnum):
    """How a diagnostic should be read.

    `INFO` is not "ignore me" -- it is "this is inside limits but worth seeing
    in the report", which is how a design sitting exactly on a band edge should
    appear.
    """

    INFO = "info"
    WARNING = "warning"
    ALARM = "alarm"


@dataclass(frozen=True)
class ControlWarning:
    """One diagnostic, in a shape the report can render without re-deriving it.

    `measured` and `limit` are carried alongside the message so a table can be
    built from a list of these; `message` explains rather than restating them.
    """

    code: str
    severity: Severity
    message: str
    measured: float
    limit: float

    def describe(self) -> str:
        return (
            f"[{self.severity.value.upper():<7}] {self.code}: {self.message} "
            f"(measured {self.measured:.4f}, limit {self.limit:.4f})"
        )


def effective_lipid_fraction(oil_kg_per_sol: float, biomass_kg_per_sol: float) -> float:
    """Back out the phase-II lipid fraction from what the extractor delivered.

    THE POINT OF MEASURING IT THIS WAY. The lipid fraction is a *state* of the
    fermenter, not a setpoint that can be read back -- Rev E section 2.2 is
    explicit that it is "a nitrogen-limitation state, not a species property".
    What a real plant observes is oil mass out of the scCO2 extractor against
    dry biomass harvested, so that is what this takes, inverted through the
    sourced extraction efficiency. Passing the commanded fraction in instead
    would make the guard check the setpoint against itself.
    """
    if biomass_kg_per_sol <= 0.0:
        raise ValueError(
            f"cannot infer a lipid fraction from {biomass_kg_per_sol!r} kg/sol of biomass"
        )
    extraction = constant(_STOICHIOMETRY, "lipid_extraction_efficiency")
    return oil_kg_per_sol / (extraction * biomass_kg_per_sol)


def check_lipid_band(lipid_fraction: float) -> tuple[ControlWarning, ...]:
    """Rev E section 2.2's alarm limits on the phase-II lipid fraction.

    Returns an empty tuple when inside the band. Emits `INFO` when inside but
    within 10% of an edge, because a design that sits on an edge should say so
    in the report rather than reading as comfortable.
    """
    low = constant(_STOICHIOMETRY, "yeast_lipid_fraction_band_min")
    high = constant(_STOICHIOMETRY, "yeast_lipid_fraction_band_max")
    warnings: list[ControlWarning] = []

    if lipid_fraction > high:
        warnings.append(
            ControlWarning(
                code="LIPID_HIGH",
                severity=Severity.ALARM,
                message=(
                    "phase-II lipid fraction is above Rev E section 2.2's band. Lipid is more "
                    "carbon-dense and more reduced than the biomass it displaces, so a fixed "
                    "methanol supply yields less dry mass -- and glucan is a fixed 30% of "
                    "whatever mass there is, so hydrolysed-glucan output falls below the diet "
                    "requirement. Lower the phase-II C:N setpoint"
                ),
                measured=lipid_fraction,
                limit=high,
            )
        )
    elif lipid_fraction < low:
        warnings.append(
            ControlWarning(
                code="LIPID_LOW",
                severity=Severity.ALARM,
                message=(
                    "phase-II lipid fraction is below Rev E section 2.2's band. Extracted oil "
                    "falls short of the dietary fat budget and protein overshoots, pushing the "
                    "diet toward the carbohydrate-heavy composition Rev E section 1 avoids "
                    "precisely because it would need ~90 m2 of staple crop. Raise the phase-II "
                    "C:N setpoint"
                ),
                measured=lipid_fraction,
                limit=low,
            )
        )
    else:
        span = high - low
        for edge, code in ((high, "LIPID_NEAR_HIGH"), (low, "LIPID_NEAR_LOW")):
            if abs(lipid_fraction - edge) <= 0.10 * span:
                warnings.append(
                    ControlWarning(
                        code=code,
                        severity=Severity.INFO,
                        message=(
                            "phase-II lipid fraction is inside Rev E section 2.2's band but "
                            "within 10% of its edge. The design point is deliberately close to "
                            "the edges -- 26% lipid is the trim that lands oil exactly on the "
                            "dietary fat budget -- so this is expected, and it is also why "
                            "Rev E section 10 asks for online C:N monitoring rather than "
                            "periodic sampling"
                        ),
                        measured=lipid_fraction,
                        limit=edge,
                    )
                )
    return tuple(warnings)


def check_diet_closure(rollup: DietRollup) -> tuple[ControlWarning, ...]:
    """Does the diet still meet Rev E section 1's targets and the cap?

    The check the band is a proxy for. A macro shortfall is a `WARNING` rather
    than an `ALARM` because the Earth reserve absorbs it for a while -- Rev E
    section 6 sizes that reserve as the contingency buffer and asks the ConOps
    to quantify days-of-cover. A breach of the <=50% Earth-calorie cap is an
    `ALARM`, because that is a challenge constraint rather than a margin.
    """
    warnings: list[ControlWarning] = []
    for nutrient, delivered, target in rollup.shortfalls():
        warnings.append(
            ControlWarning(
                code=f"DIET_{nutrient.upper()}_SHORT",
                severity=Severity.WARNING,
                message=(
                    f"delivered {nutrient} is below Rev E section 1's target. The Earth reserve "
                    "absorbs this for a bounded time; days-of-cover is a ConOps figure, not a "
                    "reason to leave it uncorrected"
                ),
                measured=delivered,
                limit=target,
            )
        )
    for check in rollup.band_checks():
        if not check.in_band:
            warnings.append(
                ControlWarning(
                    code=f"BAND_{check.nutrient.upper()}",
                    severity=Severity.WARNING,
                    message=(
                        f"{check.nutrient} is outside the BVAD Table 4-59 percent-energy band "
                        "(see data/nutrition_targets.yaml -- these bands are NOT in "
                        "NASA-STD-3001, contrary to Rev E section 1's attribution, and the real "
                        "fat band is 30-35% rather than the 25-35% Rev E states)"
                    ),
                    measured=check.fraction,
                    limit=check.minimum if check.fraction < check.minimum else check.maximum,
                )
            )
    cap = constant(_TARGETS, "earth_calorie_cap_fraction")
    if not rollup.meets_earth_calorie_cap:
        warnings.append(
            ControlWarning(
                code="EARTH_CALORIE_CAP",
                severity=Severity.ALARM,
                message=(
                    "Earth-supplied calories exceed the challenge's <=50% cap. This is a "
                    "constraint, not a margin: Rev E section 2.3 notes that losing the "
                    "beta-glucanase step alone drops in-situ to ~42% and breaches it"
                ),
                measured=rollup.earth_energy_fraction,
                limit=cap,
            )
        )
    return tuple(warnings)


@dataclass(frozen=True)
class LipidExcursion:
    """One point on the lipid sweep: what the plant makes, and whether the
    diet survives it."""

    lipid_fraction: float
    biomass_kg_per_sol: float
    hydrolysed_glucan_diet_kg: float
    oil_kg_per_sol: float
    warnings: tuple[ControlWarning, ...]

    @property
    def diet_closes(self) -> bool:
        return not any(w.severity is not Severity.INFO for w in self.warnings)


def evaluate_lipid_excursion(
    lipid_fraction: float, methanol_kg_per_sol: float | None = None
) -> LipidExcursion:
    """What happens to the diet if phase-II drifts to `lipid_fraction`.

    HOLDS THE METHANOL SUPPLY FIXED, which is the whole point. A C:N excursion
    does not resize a plant that is already built -- the fermenters, the
    methanol tanks and the electrolyser exist. What moves is the composition of
    what comes out of a fixed carbon supply, and therefore the dry mass, and
    therefore the cell-wall glucan that the sugar budget depends on. Sweeping
    through `solve_from_biomass_target` instead would hold biomass constant and
    hide the mechanism entirely.

    `methanol_kg_per_sol` defaults to the design point's demand, so a sweep is
    "the same plant, run off-spec" rather than "a differently-sized plant".
    """
    from marsbar_biosim.reactors.fractionation import fractionate
    from marsbar_biosim.reactors.methylotroph_scp import solve_from_biomass_target

    supply = (
        solve_from_biomass_target().methanol_kg
        if methanol_kg_per_sol is None
        else methanol_kg_per_sol
    )
    fermenter = solve_from_methanol_supply(supply, lipid_fraction)
    split = fractionate(fermenter.biomass_kg, fermenter.composition)
    rollup = diet_rollup(lipid_fraction=lipid_fraction, biomass_kg_per_sol=fermenter.biomass_kg)

    measured_lipid = effective_lipid_fraction(split.oil_kg, fermenter.biomass_kg)
    return LipidExcursion(
        lipid_fraction=lipid_fraction,
        biomass_kg_per_sol=fermenter.biomass_kg,
        hydrolysed_glucan_diet_kg=split.hydrolysed_glucan_diet_kg,
        oil_kg_per_sol=split.oil_kg,
        warnings=check_lipid_band(measured_lipid) + check_diet_closure(rollup),
    )


@dataclass(frozen=True)
class DietFeasibility:
    """Whether ANY lipid fraction satisfies both binding dietary limits.

    THE TWO LIMITS PULL IN OPPOSITE DIRECTIONS, which is the structural result
    this type exists to make reproducible:

      * raising the lipid fraction raises extracted oil, and fat's share of
        dietary energy with it, toward the 35% BVAD ceiling;
      * lowering it cuts in-situ calories -- yeast oil is 58% of them -- so the
        Earth allowance has to make up the difference and the <=50%
        Earth-calorie cap closes in.

    So the architecture is critically constrained on two limits at once, with
    no interior optimum and a window measured in fractions of a percent. That
    is a much stronger statement than "the C:N setpoint is load-bearing", and
    it is the reason `control.py` reports a window rather than a single alarm
    threshold.
    """

    lower: float | None
    upper: float | None
    design_point: float

    @property
    def is_feasible(self) -> bool:
        return self.lower is not None and self.upper is not None

    @property
    def design_point_is_inside(self) -> bool:
        return (
            self.is_feasible
            and self.lower is not None
            and self.upper is not None
            and self.lower <= self.design_point <= self.upper
        )

    @property
    def width(self) -> float:
        if self.lower is None or self.upper is None:
            return 0.0
        return self.upper - self.lower

    def describe(self) -> str:
        if not self.is_feasible:
            return (
                "no lipid fraction satisfies both the fat energy band and the Earth-calorie "
                "cap -- the two constraints do not overlap at this production scale"
            )
        assert self.lower is not None and self.upper is not None
        inside = "inside" if self.design_point_is_inside else "OUTSIDE"
        return (
            f"feasible lipid window {self.lower:.4f}-{self.upper:.4f} (width {self.width:.4f}); "
            f"design point {self.design_point:.4f} is {inside} it"
        )


def diet_feasible_lipid_window(step: float = 0.0005) -> DietFeasibility:
    """Scan for lipid fractions where fat is in band AND the Earth cap holds.

    Scanned rather than solved because the two constraints run through the
    whole production model -- the protein-recycle fixed point, the
    fractionation split and eight diet streams -- and an analytic inverse would
    have to be re-derived every time any of those changed. `step` is 0.0005,
    an order of magnitude finer than the window this resolves, so the reported
    bounds are limited by the model rather than by the scan.

    Holds biomass at the Rev E target rather than sweeping at fixed methanol.
    That is deliberate and it is the *design* question rather than the *drift*
    question: "what lipid fraction should this plant be built for", not "what
    happens if C:N wanders". `evaluate_lipid_excursion()` answers the latter.
    """
    low = constant(_STOICHIOMETRY, "yeast_lipid_fraction_band_min")
    high = constant(_STOICHIOMETRY, "yeast_lipid_fraction_band_max")
    fat_max = constant(_TARGETS, "fat_energy_fraction_max")
    fat_min = constant(_TARGETS, "fat_energy_fraction_min")
    cap = constant(_TARGETS, "earth_calorie_cap_fraction")

    feasible: list[float] = []
    steps = int(round((high - low) / step))
    for index in range(steps + 1):
        lipid = low + index * step
        try:
            rollup = diet_rollup(lipid_fraction=lipid)
        except Exception:  # noqa: BLE001 -- an infeasible composition is just not in the window
            continue
        fat = next(c for c in rollup.band_checks() if c.nutrient == "fat").fraction
        if fat_min <= fat <= fat_max and rollup.earth_energy_fraction <= cap:
            feasible.append(lipid)

    return DietFeasibility(
        lower=min(feasible) if feasible else None,
        upper=max(feasible) if feasible else None,
        design_point=constant(_STOICHIOMETRY, "yeast_lipid_fraction"),
    )
