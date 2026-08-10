"""Hybrid cultured meat -- cultured cells grown on an extruded yeast-protein
scaffold (Rev E section 5).

    0.90 kg wet/sol  =  0.55 kg cultured cells  +  0.35 kg scaffold (39%)

Pure cultured meat is prohibitively expensive terrestrially and essentially
nobody is building it; the commercial direction is hybrids. MARSBAR has 1.5
kg/sol of surplus yeast protein and a twin-screw extruder already specified in
Rev E section 7.1, so the scaffold is free hardware. High-moisture extrusion
produces *aligned fibrous* structure, and that anisotropy is what makes a whole
cut read as muscle rather than paste.

THE ONE THING THIS MODULE EXISTS TO GET RIGHT
---------------------------------------------
**The glucose and amino-acid coefficients apply to CELL MASS, not to product
mass.** Applying them to the 0.90 kg product instead of the 0.55 kg of cells
demands 1.17 kg/sol of glucose rather than 0.71, and glucose is the constraint
that sizes the entire yeast plant (Rev E section 2.2: biomass is pinned by the
sugar demand). The error propagates straight back through the fermenter:

                        cell mass basis    product mass basis
    glucose from yeast     0.71 kg/sol         1.17 kg/sol
    yeast plant            6.80 kg dry/sol     8.71 kg dry/sol   (+28%)
    surplus protein        1.52 kg/sol         2.82 kg/sol

That +28% is precisely the error Rev E corrects, and it is invisible at this
module's own boundary -- the meat reactor closes perfectly either way, because
its own mass balance does not care which number it was handed. Only the
fermenter three modules upstream is wrong. `test_cultured_meat.py` asserts the
basis directly rather than relying on the closure check to catch it, because
the closure check cannot.

The feed comes from `fractionation.py`, which is where the cell mass is
computed once and shared, so the three consumers of that number cannot each get
it wrong independently -- which is how it went wrong before.

SCAFFOLD IS A PASS-THROUGH, IN MASS AND IN MACRONUTRIENT TERMS. It is yeast
protein arriving in the diet as meat rather than as isolate. It is not
metabolized by the cells and it must not be counted against the protein budget
twice -- `nutrition/macros.py` counts it once, here, and not again as protein
isolate. Rev E section 5 notes the scaffold "carries its calories through at
~100%", which is what halves the converter penalty relative to a pure product.

WHY THE CELLS ARE MODELLED DRY. Rev E quotes cell mass wet (0.55 kg/sol) and an
elemental balance needs the chemically reactive dry mass. Mammalian cells are
70-80% water; `cultured_cell_dry_matter_fraction` carries 0.20 with the two
independent cross-checks against Rev E that pin it there. Getting this wrong in
the other direction is what makes the reactor look like a 3x better calorie
converter than it is: at 0.55 kg of *dry* biomass the balance emits 0.34 kg
CO2/sol against Rev E's stated 1.0.

    "The cultured-cell fraction is still a ~30% calorie converter -- 0.85 kg of
    nutrient worth 3,400 kcal in, ~1,000 kcal of cells out. The hybrid halves
    that penalty while keeping the same 0.90 kg of finished meat. State the
    converter economics as a deliberate choice; a judge will find it either
    way."                                              -- Rev E section 5

THE CELL FORMULA IS STILL THE GENERIC CH1.8O0.5N0.2, unlike the methylotroph's.
That is deliberate, not an oversight: the generic Roels formula describes a
protein-dominated, low-lipid biomass, which is what mammalian muscle cells are
and what 26%-lipid yeast is not.

NITROGEN RUNS THE OTHER WAY HERE. The amino-acid feed carries more nitrogen
than the cells build into protein, so this reactor is a nitrogen *source*, not a
sink -- real mammalian culture excretes the excess as ammonia. That surplus is
emitted rather than dropped, which is why `marsbar_spec.py` gains a nitrogen
producer on this Injector; dropping it would leave the closure check with
nitrogen in and none out.

`medium_recycle_fraction` remains a swept parameter, not a resolved value
(Rev E section 11 item 4, and the build spec section 6 in the same words):
"Sweep 0.0-0.9. Drives water draw between 45 and 225 L/sol -- the widest
uncertainty band remaining."
"""

from __future__ import annotations

from dataclasses import dataclass

from marsbar_biosim.client import SimulationState
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.base import Composition, FlowRequest, Reactor, ResourceFlow
from marsbar_biosim.reactors.biomass_composition import ElementalAmounts, solve_aerobic_balance
from marsbar_biosim.reactors.fractionation import (
    cultured_meat_amino_acid_demand_kg_per_sol,
    cultured_meat_glucose_demand_kg_per_sol,
)
from marsbar_biosim.reactors.methylotroph_scp import protein_amounts

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"


class CulturedMeatError(Exception):
    """The requested operating point is not physically consistent."""


@dataclass(frozen=True)
class CulturedMeatBalance:
    """One sol of perfusion culture plus forming. Masses kg/sol, water L/sol."""

    product_wet_kg: float
    cell_mass_wet_kg: float
    cell_mass_dry_kg: float
    cell_water_kg: float
    scaffold_kg: float
    glucose_kg: float
    amino_acids_kg: float
    oxygen_kg: float
    carbon_dioxide_kg: float
    metabolic_water_kg: float
    surplus_nitrogen_kg: float
    fresh_medium_liters: float
    spent_medium_liters: float
    medium_recycle_fraction: float

    @property
    def product_composition(self) -> Composition:
        """Carbon and nitrogen fractions of the finished 0.90 kg wet product.

        Three components with three different compositions -- dry cells, the
        water they carry, and yeast-protein scaffold -- so this cannot come from
        a static `elemental_composition.yaml` entry. The scaffold share moves
        with `hybrid_meat_scaffold_fraction`, which Rev E section 11 item 9
        still has open pending a texture panel.
        """
        cell_carbon = self.cell_mass_dry_kg * constant(
            _ELEMENTAL, "microbial_biomass_carbon_fraction"
        )
        cell_nitrogen = self.cell_mass_dry_kg * constant(
            _ELEMENTAL, "microbial_biomass_nitrogen_fraction"
        )
        scaffold_carbon = self.scaffold_kg * constant(_ELEMENTAL, "protein_carbon_fraction")
        scaffold_nitrogen = self.scaffold_kg * constant(_ELEMENTAL, "protein_nitrogen_fraction")
        return Composition(
            carbon_fraction=(cell_carbon + scaffold_carbon) / self.product_wet_kg,
            nitrogen_fraction=(cell_nitrogen + scaffold_nitrogen) / self.product_wet_kg,
        )


def _glucose_amounts(mass_kg: float) -> ElementalAmounts:
    """Element moles in `mass_kg` of hexose, on the CH2O per-carbon unit.

    Free glucose and mannose are C6H12O6, which is exactly (CH2O)6 -- the same
    empirical unit `elemental_composition.yaml` uses for generic carbohydrate,
    not an approximation of it.
    """
    mol = mass_kg * 1000.0 / constant(_ELEMENTAL, "generic_carbohydrate_molar_mass")
    return ElementalAmounts(
        carbon_mol=mol, hydrogen_mol=2.0 * mol, oxygen_mol=mol, nitrogen_mol=0.0
    )


def _cell_amounts(dry_mass_kg: float) -> ElementalAmounts:
    """Element moles in `dry_mass_kg` of cells, on the generic CH1.8O0.5N0.2."""
    mol = dry_mass_kg * 1000.0 / constant(_STOICHIOMETRY, "yeast_biomass_formula")
    return ElementalAmounts(
        carbon_mol=mol,
        hydrogen_mol=1.8 * mol,
        oxygen_mol=0.5 * mol,
        nitrogen_mol=0.2 * mol,
    )


def solve_cultured_meat(
    product_wet_kg_per_sol: float | None = None,
    medium_recycle_fraction: float | None = None,
) -> CulturedMeatBalance:
    """Close one sol of hybrid-meat production.

    `product_wet_kg_per_sol` is the FINISHED product (Rev E's 0.90 kg/sol). The
    cell mass the nutrient coefficients apply to is derived from it here, once,
    rather than being passed in -- which is the structural reason the
    cell-mass/product-mass confusion cannot recur through this entry point.
    """
    output = (
        constant(_STOICHIOMETRY, "hybrid_meat_output")
        if product_wet_kg_per_sol is None
        else product_wet_kg_per_sol
    )
    recycle = (
        constant(_STOICHIOMETRY, "cultured_meat_medium_recycle_fraction")
        if medium_recycle_fraction is None
        else medium_recycle_fraction
    )
    if not 0.0 <= recycle < 1.0:
        raise CulturedMeatError(
            f"medium recycle fraction {recycle!r} is outside [0, 1). Rev E section 11 item 4 "
            "sweeps 0.0-0.9; a fully closed medium loop (1.0) would need no fresh water at all, "
            "which no perfusion culture achieves"
        )

    scaffold_fraction = constant(_STOICHIOMETRY, "hybrid_meat_scaffold_fraction")
    scale = output / constant(_STOICHIOMETRY, "hybrid_meat_output")
    cell_mass_wet_kg = output * (1.0 - scaffold_fraction)
    scaffold_kg = output * scaffold_fraction
    dry_fraction = constant(_STOICHIOMETRY, "cultured_cell_dry_matter_fraction")
    cell_mass_dry_kg = cell_mass_wet_kg * dry_fraction

    # Scaled off the sourced design point so a non-nominal output rate keeps
    # the same cell-mass basis rather than silently reverting to product mass.
    glucose_kg = cultured_meat_glucose_demand_kg_per_sol() * scale
    amino_acids_kg = cultured_meat_amino_acid_demand_kg_per_sol() * scale

    substrates = _glucose_amounts(glucose_kg) + protein_amounts(amino_acids_kg)
    cells = _cell_amounts(cell_mass_dry_kg)
    reaction = solve_aerobic_balance(substrates, cells)

    if reaction.oxygen_mol < 0.0 or reaction.carbon_dioxide_mol < 0.0:
        raise CulturedMeatError(
            f"elemental balance is not physically consistent: O2 {reaction.oxygen_mol:.4f} mol, "
            f"CO2 {reaction.carbon_dioxide_mol:.4f} mol -- the nutrient coefficients and the "
            "cell dry-matter fraction in reactor_stoichiometry.yaml are inconsistent"
        )
    if reaction.ammonia_mol > 0.0:
        raise CulturedMeatError(
            "the amino-acid feed supplies less nitrogen than the cells retain "
            f"({reaction.ammonia_mol:.4f} mol short). Rev E section 5 feeds amino acids well "
            "above the cells' structural nitrogen need, so a deficit means "
            "cultured_cell_aa_per_kg and cultured_cell_dry_matter_fraction have drifted apart"
        )

    throughput = constant(_STOICHIOMETRY, "cultured_meat_medium_throughput") * scale
    fresh_medium_liters = throughput * (1.0 - recycle)

    metabolic_water_kg = reaction.water_mol * constant(_ELEMENTAL, "water_molar_mass") / 1000.0
    cell_water_kg = cell_mass_wet_kg - cell_mass_dry_kg
    water_density = constant(_ELEMENTAL, "water_density")
    # Fresh medium in, less the water leaving inside the wet product, plus the
    # water the cells' own metabolism made. Nothing is discarded: the product's
    # water is real mass that has to come out of the draw or the balance is
    # short by 0.44 kg/sol.
    spent_medium_liters = (
        fresh_medium_liters - cell_water_kg / water_density + metabolic_water_kg / water_density
    )
    if spent_medium_liters < 0.0:
        raise CulturedMeatError(
            f"fresh medium draw {fresh_medium_liters:.4f} L/sol is less than the water leaving "
            f"inside the product ({cell_water_kg:.4f} kg/sol) -- at a recycle fraction of "
            f"{recycle!r} the loop cannot supply the product's own moisture"
        )

    surplus_nitrogen_kg = -reaction.ammonia_mol * (
        constant(_ELEMENTAL, "ammonia_molar_mass")
        * constant(_ELEMENTAL, "ammonia_nitrogen_fraction")
        / 1000.0
    )
    return CulturedMeatBalance(
        product_wet_kg=output,
        cell_mass_wet_kg=cell_mass_wet_kg,
        cell_mass_dry_kg=cell_mass_dry_kg,
        cell_water_kg=cell_water_kg,
        scaffold_kg=scaffold_kg,
        glucose_kg=glucose_kg,
        amino_acids_kg=amino_acids_kg,
        oxygen_kg=reaction.oxygen_mol * constant(_ELEMENTAL, "o2_molar_mass") / 1000.0,
        carbon_dioxide_kg=reaction.carbon_dioxide_mol
        * constant(_ELEMENTAL, "co2_molar_mass")
        / 1000.0,
        metabolic_water_kg=metabolic_water_kg,
        surplus_nitrogen_kg=surplus_nitrogen_kg,
        fresh_medium_liters=fresh_medium_liters,
        spent_medium_liters=spent_medium_liters,
        medium_recycle_fraction=recycle,
    )


class CulturedMeatReactor(Reactor):
    """Rev E section 5's hybrid product, as a BioSim `Injector`.

    Architecturally the designated deferrable subsystem. Total loss costs
    morale food and 6.7% of in-situ calories, both absorbed by the Earth
    reserve -- Rev E section 5 makes that explicit precisely because it converts
    the lowest-TRL element in the architecture (perfusion culture at TRL 4,
    recombinant growth factors at TRL 4) from a liability into a designed
    graceful-degradation path.
    """

    name = "Cultured_Meat_Reactor"

    def __init__(
        self,
        product_wet_kg_per_sol: float | None = None,
        medium_recycle_fraction: float | None = None,
    ) -> None:
        """`medium_recycle_fraction` defaults to Rev E section 5's 0.80 design
        point. Callers running Rev E section 11 item 4's 0.0-0.9 sweep pass it
        explicitly rather than relying on that default."""
        self.balance = solve_cultured_meat(product_wet_kg_per_sol, medium_recycle_fraction)

    def step(self, state: SimulationState, clock: MissionClock) -> FlowRequest:
        """Per-tick flows at the sized operating point.

        `state` is unread: the feed is glucose and amino acids from
        `fractionation.py`, neither of which BioSim has a store for, so there is
        no level to read. Whether the yeast plant is actually delivering them is
        a `control.py` question.
        """
        del state
        per_tick = clock.per_sol_to_per_tick
        b = self.balance

        return FlowRequest(
            reactor_name=self.name,
            consumes=(
                ResourceFlow("HydrolysedGlucan", per_tick(b.glucose_kg), "kg"),
                ResourceFlow("AminoAcids", per_tick(b.amino_acids_kg), "kg"),
                # Extruded yeast protein. Consumed and re-emitted inside
                # HybridMeat unchanged -- see the module docstring on
                # double-counting.
                ResourceFlow("MeatScaffold", per_tick(b.scaffold_kg), "kg"),
                ResourceFlow("O2", per_tick(b.oxygen_kg), "kg"),
                ResourceFlow("PotableWater", per_tick(b.fresh_medium_liters), "L"),
                ResourceFlow("Power", constant(_STOICHIOMETRY, "cultured_meat_power"), "W"),
            ),
            produces=(
                ResourceFlow(
                    "HybridMeat",
                    per_tick(b.product_wet_kg),
                    "kg",
                    composition=b.product_composition,
                ),
                ResourceFlow("CO2", per_tick(b.carbon_dioxide_kg), "kg"),
                # Amino-acid nitrogen the cells did not build into protein.
                # Excreted as ammonia in real culture; carried as elemental N
                # here on the same mass-only simplification the fermenter's
                # ammonia draw uses (CLAUDE.md guardrail 8).
                ResourceFlow("Nitrogen", per_tick(b.surplus_nitrogen_kg), "kg"),
                ResourceFlow("DirtyWater", per_tick(b.spent_medium_liters), "L"),
            ),
        )
