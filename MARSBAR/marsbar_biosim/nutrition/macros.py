"""Per-sol macronutrient rollup, band checking, and the Earth-calorie cap.

Rev E section 1: "Calories alone under-determine the design. MARSBAR is sized
to macros, at the fat-rich end of the bands, because that is what a yeast-oil
architecture produces." This module is where that claim becomes checkable.

WHAT IT ROLLS UP, and where each number comes from:

    stream                      mass from                composition from
    --------------------------  -----------------------  --------------------
    yeast extracted oil         fractionation.py         pure fat
    yeast protein isolate       fractionation.py         pure protein
    yeast hydrolysed glucan     fractionation.py         pure carbohydrate
    yeast residual fibre        fractionation.py         fibre (2 kcal/g)
    spirulina                   reactor_stoichiometry    stream_composition
    hybrid meat                 cultured_meat.py         derived + allocation
    aeroponic greens            stream_composition       stream_composition
    Earth food                  stream_composition       stream_composition

Four of the eight streams get their mass from the reactor models rather than
from Rev E, so a reactor whose arithmetic drifts shows up in the diet instead
of being masked by Rev E's own figures appearing on both sides.

THREE CONSTRAINTS THIS CHECKS, and all three bind somewhere:

1. **Percent-energy bands.** BVAD Table 4-59 -- NOT NASA-STD-3001, which
   contains no macronutrient table at all; see `data/nutrition_targets.yaml`'s
   citation-correction header, which also documents that the real fat band is
   30-35% rather than the 25-35% Rev E states.
2. **The <=50% Earth-calorie cap.** MARSBAR clears it by roughly one
   percentage point, which is why the beta-glucanase step in Rev E section 2.3
   is load-bearing: without it, in-situ falls to ~42% and breaches the cap.
3. **Macronutrient targets.** Rev E section 1's protein 1.76 / fat 1.96 /
   carbohydrate 6.42 kg/sol.

SCAFFOLD IS COUNTED ONCE. The 0.351 kg/sol of extruded yeast protein in the
hybrid meat is the same protein that left the fractionation split -- it arrives
in the diet as meat rather than as isolate. `fractionation.py` routes it to
cultured meat and not to the diet, and this module counts it inside the hybrid
meat row and nowhere else. Counting it in both places would add 0.35 kg/sol to
a 1.76 kg/sol protein budget: a 20% error that would push the diet out of the
STD-3001 protein band while every individual reactor still closed perfectly.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.cultured_meat import solve_cultured_meat
from marsbar_biosim.reactors.fractionation import FractionationOutputs, fractionate
from marsbar_biosim.reactors.methylotroph_scp import solve_from_biomass_target

_STOICHIOMETRY = "reactor_stoichiometry.yaml"
_STREAMS = "stream_composition.yaml"
_TARGETS = "nutrition_targets.yaml"


class MacroStream(StrEnum):
    """The eight rows of Rev E section 1's allocation table.

    A string enum so a rollup can be keyed and printed without a parallel
    name table, and so a typo in a stream name is an `AttributeError` at import
    rather than a silently missing row in a sum.
    """

    YEAST_OIL = "yeast extracted oil"
    YEAST_PROTEIN_ISOLATE = "yeast protein isolate"
    YEAST_HYDROLYSED_GLUCAN = "yeast hydrolysed glucan"
    YEAST_FIBRE = "yeast residual fibre"
    SPIRULINA = "spirulina"
    HYBRID_MEAT = "hybrid meat"
    AEROPONIC_GREENS = "aeroponic greens"
    EARTH_FOOD = "Earth-supplied food"

    @property
    def is_in_situ(self) -> bool:
        return self is not MacroStream.EARTH_FOOD


@dataclass(frozen=True)
class StreamMacros:
    """One production stream's daily contribution, kg/sol.

    `fibre` is separate from `carbohydrate` because it is not worth the same:
    Rev E section 1 credits residual fibre with 2,000 kcal/kg against
    digestible carbohydrate's 4,000. Merging them would overstate in-situ
    energy by 600 kcal/sol -- 2.4% of the in-situ total, against a cap cleared
    by 1.1 percentage points.
    """

    stream: MacroStream
    mass_kg: float
    protein_kg: float
    fat_kg: float
    carbohydrate_kg: float
    fibre_kg: float = 0.0

    @property
    def energy_kcal(self) -> float:
        return (
            self.protein_kg * constant(_TARGETS, "protein_energy_density")
            + self.fat_kg * constant(_TARGETS, "fat_energy_density")
            + self.carbohydrate_kg * constant(_TARGETS, "carbohydrate_energy_density")
            + self.fibre_kg * constant(_TARGETS, "fibre_energy_density")
        )


@dataclass(frozen=True)
class BandCheck:
    """One percent-energy band, and whether the diet is inside it."""

    nutrient: str
    fraction: float
    minimum: float
    maximum: float

    @property
    def in_band(self) -> bool:
        return self.minimum <= self.fraction <= self.maximum

    def describe(self) -> str:
        verdict = "ok" if self.in_band else "OUT OF BAND"
        return (
            f"{self.nutrient:<14}{100 * self.fraction:6.1f}%  "
            f"band {100 * self.minimum:.0f}-{100 * self.maximum:.0f}%  {verdict}"
        )


@dataclass(frozen=True)
class DietRollup:
    """The whole diet, per sol, across all 15 crew."""

    streams: tuple[StreamMacros, ...]

    def _sum(self, attribute: str) -> float:
        return sum(float(getattr(s, attribute)) for s in self.streams)

    @property
    def protein_kg(self) -> float:
        return self._sum("protein_kg")

    @property
    def fat_kg(self) -> float:
        return self._sum("fat_kg")

    @property
    def carbohydrate_kg(self) -> float:
        """Digestible carbohydrate plus fibre.

        Combined for the band check because the BVAD band is on carbohydrate as
        a whole; kept separate for energy, where they differ 2:1.
        """
        return self._sum("carbohydrate_kg") + self._sum("fibre_kg")

    @property
    def energy_kcal(self) -> float:
        return sum(s.energy_kcal for s in self.streams)

    @property
    def in_situ_energy_kcal(self) -> float:
        return sum(s.energy_kcal for s in self.streams if s.stream.is_in_situ)

    @property
    def earth_energy_kcal(self) -> float:
        return self.energy_kcal - self.in_situ_energy_kcal

    @property
    def earth_energy_fraction(self) -> float:
        return self.earth_energy_kcal / self.energy_kcal if self.energy_kcal else 0.0

    @property
    def meets_earth_calorie_cap(self) -> bool:
        """The NASA Deep Space Food Challenge's <=50% constraint.

        A CAP ON CALORIES, NOT ON MASS (build spec 7.12). MARSBAR clears it by
        roughly one percentage point, and Rev E section 2.3 states that removing
        the beta-glucanase step alone drops in-situ to ~42% and breaches it.
        """
        return self.earth_energy_fraction <= constant(_TARGETS, "earth_calorie_cap_fraction")

    def energy_fraction(self, nutrient_kcal: float) -> float:
        return nutrient_kcal / self.energy_kcal if self.energy_kcal else 0.0

    def band_checks(self) -> tuple[BandCheck, ...]:
        """Protein, fat and carbohydrate against BVAD Table 4-59."""
        protein_kcal = self.protein_kg * constant(_TARGETS, "protein_energy_density")
        fat_kcal = self.fat_kg * constant(_TARGETS, "fat_energy_density")
        carbohydrate_kcal = self.energy_kcal - protein_kcal - fat_kcal
        return (
            BandCheck(
                "protein",
                self.energy_fraction(protein_kcal),
                constant(_TARGETS, "protein_energy_fraction_min"),
                constant(_TARGETS, "protein_energy_fraction_max"),
            ),
            BandCheck(
                "fat",
                self.energy_fraction(fat_kcal),
                constant(_TARGETS, "fat_energy_fraction_min"),
                constant(_TARGETS, "fat_energy_fraction_max"),
            ),
            BandCheck(
                "carbohydrate",
                self.energy_fraction(carbohydrate_kcal),
                constant(_TARGETS, "carbohydrate_energy_fraction_min"),
                constant(_TARGETS, "carbohydrate_energy_fraction_max"),
            ),
        )

    def shortfalls(self, tolerance: float = 0.005) -> tuple[tuple[str, float, float], ...]:
        """(nutrient, delivered, target) for every macro meaningfully below its
        design-point target.

        `tolerance` is relative and defaults to 0.5%. JUSTIFIED, not padding:
        the mass targets in `nutrition_targets.yaml` are a chosen point inside
        the percent-energy bands, stated to three significant figures, and the
        production model's own constants carry more uncertainty than that
        (`lipid_extraction_efficiency`, `glucan_hydrolysis_conversion` and the
        stream compositions are all quoted to two). Reporting a 0.05% miss
        against a 3-figure target as a shortfall is reporting the rounding.
        The limits that are genuinely pass/fail -- the BVAD bands, the total
        energy demand and the Earth-calorie cap -- are checked separately and
        without a tolerance.

        Empty when the diet closes. This is what `control.py` surfaces when the
        phase-II lipid fraction drifts: the failure appears here as a macro
        shortfall long before any reactor fails to close.
        """
        out: list[tuple[str, float, float]] = []
        for name, delivered, key in (
            ("protein", self.protein_kg, "protein_target"),
            ("fat", self.fat_kg, "fat_target"),
            ("carbohydrate", self.carbohydrate_kg, "carbohydrate_target"),
        ):
            target = constant(_TARGETS, key)
            if delivered < target * (1.0 - tolerance):
                out.append((name, delivered, target))
        return tuple(out)

    def describe(self) -> str:
        lines = [
            f"{'stream':<26}{'kg/sol':>9}{'protein':>9}{'fat':>8}{'carb':>8}"
            f"{'fibre':>8}{'kcal':>9}"
        ]
        for s in self.streams:
            lines.append(
                f"{s.stream.value:<26}{s.mass_kg:>9.2f}{s.protein_kg:>9.3f}{s.fat_kg:>8.3f}"
                f"{s.carbohydrate_kg:>8.3f}{s.fibre_kg:>8.3f}{s.energy_kcal:>9.0f}"
            )
        lines.append(
            f"{'DELIVERED':<26}{'':>9}{self.protein_kg:>9.3f}{self.fat_kg:>8.3f}"
            f"{self.carbohydrate_kg:>8.3f}{'':>8}{self.energy_kcal:>9.0f}"
        )
        lines += [f"  {check.describe()}" for check in self.band_checks()]
        lines.append(
            f"  Earth calories {100 * self.earth_energy_fraction:.1f}%  cap "
            f"{100 * constant(_TARGETS, 'earth_calorie_cap_fraction'):.0f}%  "
            f"{'ok' if self.meets_earth_calorie_cap else 'BREACHED'}"
        )
        return "\n".join(lines)


def _yeast_streams(split: FractionationOutputs) -> tuple[StreamMacros, ...]:
    """The four yeast fractions the crew actually eat.

    Note what is NOT here: the meat scaffold and amino acids (counted inside
    hybrid meat), the recycled hydrolysate (returned to the fermenter), the
    protein bleed and residue (mineralized), and the meat's share of hydrolysed
    glucan. `fractionate()` routes all ten streams and only these four reach the
    diet directly.
    """
    return (
        StreamMacros(MacroStream.YEAST_OIL, split.oil_kg, 0.0, split.oil_kg, 0.0),
        StreamMacros(
            MacroStream.YEAST_PROTEIN_ISOLATE,
            split.protein_isolate_kg,
            split.protein_isolate_kg,
            0.0,
            0.0,
        ),
        StreamMacros(
            MacroStream.YEAST_HYDROLYSED_GLUCAN,
            split.hydrolysed_glucan_diet_kg,
            0.0,
            0.0,
            split.hydrolysed_glucan_diet_kg,
        ),
        StreamMacros(MacroStream.YEAST_FIBRE, split.fibre_kg, 0.0, 0.0, 0.0, split.fibre_kg),
    )


def diet_rollup(
    lipid_fraction: float | None = None,
    biomass_kg_per_sol: float | None = None,
    isolate_kg: float | None = None,
) -> DietRollup:
    """Roll Rev E section 1's allocation table up from the production models.

    `lipid_fraction` is the swept control parameter; `biomass_kg_per_sol`
    defaults to Rev E's locked 6.80 kg dry/sol. The lipid sweep in the tests
    holds the methanol supply fixed instead and passes the resulting biomass in,
    which is the physically meaningful direction -- a C:N excursion does not
    resize a plant that is already built.
    """
    fermenter = solve_from_biomass_target(biomass_kg_per_sol, lipid_fraction, isolate_kg)
    split = fractionate(fermenter.biomass_kg, fermenter.composition, isolate_kg)
    meat = solve_cultured_meat()

    spirulina_kg = constant(_STOICHIOMETRY, "spirulina_output_target")
    greens_kg = constant(_STREAMS, "aeroponic_production")
    earth_kg = constant(_STREAMS, "earth_food_supply")

    # Scaffold protein plus the protein inside the cultured cells. Derived
    # rather than read from Rev E, and it reproduces Rev E's 0.40 kg/sol row.
    meat_protein_kg = meat.scaffold_kg + meat.cell_mass_dry_kg * constant(
        _STREAMS, "cultured_cell_dry_protein_fraction"
    )

    return DietRollup(
        streams=(
            *_yeast_streams(split),
            StreamMacros(
                MacroStream.SPIRULINA,
                spirulina_kg,
                spirulina_kg * constant(_STREAMS, "spirulina_protein_fraction"),
                spirulina_kg * constant(_STREAMS, "spirulina_fat_fraction"),
                spirulina_kg * constant(_STREAMS, "spirulina_carbohydrate_fraction"),
            ),
            StreamMacros(
                MacroStream.HYBRID_MEAT,
                # Rev E section 5's 0.90 kg/sol product is cultured cells plus
                # extruded scaffold and accounts for neither the binder oil nor
                # its mass, so the binder is added here rather than folded into
                # the product figure -- keeping Rev E's product definition
                # intact while the fat it carries is paid for out of the
                # fractionation split.
                meat.product_wet_kg + split.meat_binder_oil_kg,
                meat_protein_kg,
                split.meat_binder_oil_kg,
                0.0,
            ),
            StreamMacros(
                MacroStream.AEROPONIC_GREENS,
                greens_kg,
                greens_kg * constant(_STREAMS, "aeroponic_protein_fraction"),
                greens_kg * constant(_STREAMS, "aeroponic_fat_fraction"),
                greens_kg * constant(_STREAMS, "aeroponic_carbohydrate_fraction"),
            ),
            StreamMacros(
                MacroStream.EARTH_FOOD,
                earth_kg,
                earth_kg * constant(_STREAMS, "earth_food_protein_fraction"),
                earth_kg * constant(_STREAMS, "earth_food_fat_fraction"),
                earth_kg * constant(_STREAMS, "earth_food_carbohydrate_fraction"),
            ),
        )
    )
