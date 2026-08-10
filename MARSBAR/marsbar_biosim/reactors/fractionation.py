"""Splits the methylotroph's dry biomass into the ten streams Rev E section 2.3
routes to four different consumers. A pure function, not a `Reactor`.

WHY THIS IS NOT A REACTOR. Nothing reacts. `Reactor.step()` returns a
`FlowRequest` that `balance.check_closure()` checks for *chemical* closure;
fractionation is a mass split, and the only thing that can go wrong with it is
losing mass. So the contract here is different and narrower: `fractionate()`
asserts that its outputs sum to its input, every time, and raises if they do
not.

THAT ASSERTION IS NOT DEFENSIVE PROGRAMMING -- REV E'S OWN TABLE FAILS IT.
Section 2.3's eight rows sum to 6.64 kg/sol against a 6.80 kg/sol input. The
missing 0.16 is the 10% of lipid the supercritical-CO2 extractor does not
recover (0.177 kg/sol at the design point), which the table simply does not
have a row for. This module routes it to the mineralization residue, which is
where cell debris goes, so the split closes exactly. It is the clearest example
in the whole architecture of how a kilogram goes missing: not through an error,
but through a stream with no destination.

THE FOUR CONSUMERS, and every stream reaches one (Rev E section 2.3):

    oil, protein isolate, hydrolysed glucan (diet share), fibre
        -> nutrition/macros.py            the crew's in-situ diet
    meat scaffold, meat amino acids, hydrolysed glucan (meat share)
        -> reactors/cultured_meat.py      Rev E section 5's hybrid product
    recycled protein hydrolysate
        -> reactors/methylotroph_scp.py   Rev E section 2.5's nitrogen recycle
    protein bleed, ash/NA/unextracted-lipid residue
        -> balance.py's mineral ledger    Rev E section 7.3

A dangling output stream is the class of bug that produced Rev E in the first
place, so `test_fractionation.py` asserts both directions: that the ten
outputs sum to the input, and that each one is named by a consumer.

WHAT SETS THE SPLIT. Protein is demand-driven and the rest is composition-
driven. The scaffold, amino-acid and isolate draws are fixed by Rev E
sections 5 and 2.3 and come out of protein first; whatever protein is left over
is the "surplus hydrolysate" that section 2.5 recycles 75% of. Glucan, lipid,
ash and nucleic acid are simply their mass fractions of the biomass, passed
through the extractor and glucanase conversion efficiencies.
"""

from __future__ import annotations

from dataclasses import dataclass

from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.base import Composition
from marsbar_biosim.reactors.biomass_composition import MacromolecularComposition

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"

_MASS_CLOSURE_TOLERANCE_KG = 1e-9
"""A split is arithmetic, not chemistry: the outputs are computed *from* the
input by multiplication, so anything beyond float rounding is a structural
error -- a stream double-counted or omitted -- and not a modelling
approximation. Hence float noise rather than the relative tolerance
`balance.ClosureTolerances` uses for reactions, where propagated constant
rounding is genuinely present."""


@dataclass(frozen=True)
class DownstreamProteinDemand:
    """Protein leaving the split for a named destination, before the surplus is
    worked out. Rev E sections 2.3 and 5 fix all three."""

    scaffold_kg: float
    amino_acids_kg: float
    isolate_kg: float

    @property
    def total_kg(self) -> float:
        return self.scaffold_kg + self.amino_acids_kg + self.isolate_kg


def cultured_cell_mass_kg_per_sol() -> float:
    """Rev E section 5's cultured *cell* mass -- 0.55 kg/sol, not the 0.90 kg/sol
    of finished product.

    This distinction is the whole point of the Rev E hybrid change and it lives
    here because three separate consumers need it and each of them getting it
    wrong independently is exactly what happened before. Glucose and amino-acid
    coefficients apply to cell mass; applying them to product mass inflates the
    yeast plant by 28%.
    """
    output = constant(_STOICHIOMETRY, "hybrid_meat_output")
    scaffold_fraction = constant(_STOICHIOMETRY, "hybrid_meat_scaffold_fraction")
    return output * (1.0 - scaffold_fraction)


def meat_scaffold_kg_per_sol() -> float:
    """Extruded yeast protein carried into the hybrid product (Rev E section 5).

    Passes through in mass *and* in macronutrient terms -- it is yeast protein
    arriving in the diet as meat rather than as isolate -- so
    `nutrition/macros.py` must not count it against the protein budget twice.
    """
    return constant(_STOICHIOMETRY, "hybrid_meat_output") * constant(
        _STOICHIOMETRY, "hybrid_meat_scaffold_fraction"
    )


def cultured_meat_glucose_demand_kg_per_sol() -> float:
    """Rev E section 5's glucose feed: cell mass x 1.30 kg/kg, = 0.71 kg/sol."""
    return cultured_cell_mass_kg_per_sol() * constant(
        _STOICHIOMETRY, "cultured_cell_glucose_per_kg"
    )


def cultured_meat_amino_acid_demand_kg_per_sol() -> float:
    """Rev E section 5's amino-acid feed: cell mass x 0.2625 kg/kg, = 0.14 kg/sol."""
    return cultured_cell_mass_kg_per_sol() * constant(_STOICHIOMETRY, "cultured_cell_aa_per_kg")


def downstream_protein_demand(isolate_kg: float | None = None) -> DownstreamProteinDemand:
    """The three fixed protein draws, in kg/sol.

    `isolate_kg` overrides `protein_isolate_diet_allocation`. It is a parameter
    rather than only a constant for the same reason the lipid fraction is: it
    is a DIET ALLOCATION the design gets to choose, MARSBAR has protein in
    surplus (Rev E section 2.2: "neither targeted nor avoidable"), and moving
    it trades directly against the fat and carbohydrate energy shares. See
    `control.diet_feasible_operating_point()`.

    `methylotroph_scp.py` needs this to solve its protein-recycle fixed point:
    the surplus available to recycle is whatever protein the biomass carries
    *after* these three are met, and the biomass size in turn depends on how
    much is recycled.
    """
    return DownstreamProteinDemand(
        scaffold_kg=meat_scaffold_kg_per_sol(),
        amino_acids_kg=cultured_meat_amino_acid_demand_kg_per_sol(),
        isolate_kg=(
            constant(_STOICHIOMETRY, "protein_isolate_diet_allocation")
            if isolate_kg is None
            else isolate_kg
        ),
    )


class FractionationError(Exception):
    """The split does not close, or a stream went negative. Raised rather than
    trimmed -- build spec standard 4, no slack terms."""


@dataclass(frozen=True)
class FractionationOutputs:
    """Ten streams, in kg/sol, summing exactly to the biomass fed in.

    Rev E section 2.3 lists nine; hydrolysed glucan is split by destination
    here because its two shares go to different consumers and a single figure
    would hide whether the meat plant is being starved of sugar or the diet is.
    """

    oil_kg: float
    protein_isolate_kg: float
    meat_scaffold_kg: float
    meat_amino_acids_kg: float
    recycled_protein_kg: float
    protein_bleed_kg: float
    hydrolysed_glucan_diet_kg: float
    hydrolysed_glucan_meat_kg: float
    fibre_kg: float
    residue_kg: float
    residue: Composition
    """Carbon and nitrogen fractions of the mineralization residue.

    Carried rather than looked up because the residue is a mixture whose
    proportions move with the swept lipid fraction -- ash (no C, no N), nucleic
    acid (both), and the lipid the extractor left behind (carbon-rich, no
    nitrogen). At a higher lipid fraction the unextracted share grows and the
    residue gets more carbon-rich, so no static
    `elemental_composition.yaml` entry could describe it.

    This is what `scenario.py` will attach to the `MineralResidue` flow when it
    maps the split onto the yeast Injector's `dryWaste` producer, and what the
    Rev E section 7.3 mineral ledger needs to know how much carbon it is
    oxidising.
    """

    @property
    def total_kg(self) -> float:
        return (
            self.oil_kg
            + self.protein_isolate_kg
            + self.meat_scaffold_kg
            + self.meat_amino_acids_kg
            + self.recycled_protein_kg
            + self.protein_bleed_kg
            + self.hydrolysed_glucan_diet_kg
            + self.hydrolysed_glucan_meat_kg
            + self.fibre_kg
            + self.residue_kg
        )

    @property
    def hydrolysed_glucan_kg(self) -> float:
        """Both shares. Rev E section 2.3's single 1.73 kg/sol row."""
        return self.hydrolysed_glucan_diet_kg + self.hydrolysed_glucan_meat_kg

    @property
    def surplus_protein_kg(self) -> float:
        """Rev E section 2.3's 1.52 kg/sol row, before the 75/25 recycle/bleed
        split."""
        return self.recycled_protein_kg + self.protein_bleed_kg


def _residue_composition(composition: MacromolecularComposition) -> Composition:
    """Carbon and nitrogen fractions of the mineralization residue.

    Works in per-kg-of-biomass terms throughout, so the biomass mass cancels
    and only the composition matters -- which is why this takes no mass.
    """
    ash = composition.ash
    nucleic_acid = composition.nucleic_acid
    unextracted_lipid = composition.lipid * (
        1.0 - constant(_STOICHIOMETRY, "lipid_extraction_efficiency")
    )
    total = ash + nucleic_acid + unextracted_lipid
    if total <= 0.0:
        return Composition(carbon_fraction=0.0, nitrogen_fraction=0.0)

    return Composition(
        carbon_fraction=(
            nucleic_acid * constant(_ELEMENTAL, "nucleic_acid_carbon_fraction")
            + unextracted_lipid * constant(_ELEMENTAL, "microbial_lipid_carbon_fraction")
        )
        / total,
        nitrogen_fraction=(nucleic_acid * constant(_ELEMENTAL, "nucleic_acid_nitrogen_fraction"))
        / total,
    )


def fractionate(
    biomass_kg: float,
    composition: MacromolecularComposition,
    isolate_kg: float | None = None,
) -> FractionationOutputs:
    """Split `biomass_kg` of dry methylotroph biomass per Rev E section 2.3.

    Raises `FractionationError` if the biomass carries less protein than the
    fixed downstream draws require, or if the outputs do not sum to the input.
    The first is a real operating limit rather than a coding error -- it is what
    happens when the phase-II lipid fraction drifts high enough that protein
    (0.60 - L) can no longer cover the scaffold, amino-acid and isolate demands
    at the same time.
    """
    if biomass_kg < 0.0:
        raise FractionationError(f"cannot fractionate negative biomass: {biomass_kg!r}")

    extraction = constant(_STOICHIOMETRY, "lipid_extraction_efficiency")
    conversion = constant(_STOICHIOMETRY, "glucan_hydrolysis_conversion")
    recycle_fraction = constant(_STOICHIOMETRY, "protein_recycle_fraction")
    if not 0.0 <= recycle_fraction < 1.0:
        raise FractionationError(
            f"protein_recycle_fraction is {recycle_fraction!r}. THE BLEED IS NOT OPTIONAL AND "
            "NOT A TUNING PARAMETER. Rev E section 2.5: recycling biomass concentrates ash, "
            "nucleic-acid breakdown products and Maillard compounds from the heat steps, and "
            "without a bleed, inhibition builds over hundreds of cycles -- roughly 150 batch "
            "cycles over this mission. 75/25 is the standard industrial ratio. A value of 1.0 "
            "would close the nitrogen loop perfectly on paper and poison the fermenter in "
            "practice, which is exactly the kind of result this project's standards exist to "
            "stop, so it is rejected rather than warned about"
        )

    lipid_kg = biomass_kg * composition.lipid
    protein_kg = biomass_kg * composition.protein
    glucan_kg = biomass_kg * composition.glucan

    oil_kg = lipid_kg * extraction
    unextracted_lipid_kg = lipid_kg - oil_kg

    demand = downstream_protein_demand(isolate_kg)
    surplus_protein_kg = protein_kg - demand.total_kg
    if surplus_protein_kg < 0.0:
        raise FractionationError(
            f"biomass carries {protein_kg:.4f} kg of protein but the fixed downstream draws "
            f"need {demand.total_kg:.4f} kg (scaffold {demand.scaffold_kg:.4f}, amino acids "
            f"{demand.amino_acids_kg:.4f}, isolate {demand.isolate_kg:.4f}). At a lipid "
            f"fraction of {composition.lipid:.4f} protein is only "
            f"{composition.protein:.4f} of dry mass -- this is the operating limit "
            "Rev E section 2.2's control band exists to keep the plant inside, not a "
            "condition to clamp away"
        )

    hydrolysed_glucan_kg = glucan_kg * conversion
    meat_glucose_kg = cultured_meat_glucose_demand_kg_per_sol()
    hydrolysed_glucan_diet_kg = hydrolysed_glucan_kg - meat_glucose_kg
    if hydrolysed_glucan_diet_kg < 0.0:
        raise FractionationError(
            f"hydrolysis releases {hydrolysed_glucan_kg:.4f} kg of hexose but the hybrid-meat "
            f"medium alone needs {meat_glucose_kg:.4f} kg -- the diet share is negative, which "
            "is not a shortfall but an impossibility. A shortfall (positive but below the "
            "1.01 kg/sol diet requirement) is NOT raised here: nutrition/macros.py and "
            "control.py report that, because it is the operating condition the lipid-fraction "
            "band exists to bound, and raising would hide the sweep it has to be visible in"
        )

    outputs = FractionationOutputs(
        residue=_residue_composition(composition),
        oil_kg=oil_kg,
        protein_isolate_kg=demand.isolate_kg,
        meat_scaffold_kg=demand.scaffold_kg,
        meat_amino_acids_kg=demand.amino_acids_kg,
        recycled_protein_kg=surplus_protein_kg * recycle_fraction,
        protein_bleed_kg=surplus_protein_kg * (1.0 - recycle_fraction),
        hydrolysed_glucan_diet_kg=hydrolysed_glucan_diet_kg,
        hydrolysed_glucan_meat_kg=meat_glucose_kg,
        fibre_kg=glucan_kg - hydrolysed_glucan_kg,
        # Ash and nucleic acid are inert here; the unextracted lipid is the
        # stream Rev E section 2.3's own table has no row for.
        residue_kg=biomass_kg * (composition.ash + composition.nucleic_acid) + unextracted_lipid_kg,
    )

    residual = outputs.total_kg - biomass_kg
    if abs(residual) > _MASS_CLOSURE_TOLERANCE_KG:
        raise FractionationError(
            f"fractionation does not close: {biomass_kg:.9f} kg in vs {outputs.total_kg:.9f} kg "
            f"out, residual {residual:.3e} kg. A split cannot lose mass -- this means a "
            "stream is double-counted or missing, not that a tolerance needs widening"
        )
    return outputs
