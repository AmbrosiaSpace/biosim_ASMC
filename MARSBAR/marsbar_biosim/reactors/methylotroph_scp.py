"""Methylotrophic yeast SCP -- the calorie base, the carbon plant and, through
the electrolyser in front of it, the oxygen plant.

    CH3OH + protein hydrolysate + O2 + NH3 -> biomass + CO2 + H2O + heat

Organism: *Ogataea polymorpha* or *Komagataella phaffii*, >100 g/L DCW on
methanol, industrial workhorses (Rev E section 2). Run as two-phase fed-batch:
phase I at C:N ~10 builds protein to ~80 g/L, phase II at C:N ~55 parks excess
carbon as triacylglycerol and takes lipid from 10% to 26%.

REPLACES THE `dryWaste`-FED YEAST REACTOR ENTIRELY. That design proxied
fermentable carbon from inedible crop biomass. Rev E section 7.2 deletes the
path: the whole net-new waste stream is ~0.26 kg dry/sol, worth ~170 kcal for
1.0 kW -- a 0.8% energy return against the methanol route's ~8%. "Dry waste is
a mineral and CO2 recovery stream, not a feedstock." Crew solid waste is
excluded from any food-grade path regardless, and its carbon is oxidised to CO2
and re-fixed through the methanol plant (Rev E section 7.2's food-safety
boundary, which the ConOps has to state explicitly).

Carbon now arrives as methanol from `methanol_plant.py`, which is a redirect of
the hydrogen stream that used to go to `CRS`, not a new BioSim module.

WHY A HETEROTROPH AT ALL, given it needs a carbon plant in front of it: Rev E
section 1's constraint 2. Photosynthesis under LEDs is ~2% efficient
electric-to-food; fermentation on ISRU carbon is ~14%. That is why the calorie
base is a bioreactor and the grow bay is a vitamin system.

THE STOICHIOMETRY, and why it is derived rather than tabulated
---------------------------------------------------------------
The elemental balance is the same degree-of-reduction method the superseded
reactor used -- only the substrate changed -- but the *biomass* formula is now
derived from Rev E section 2.2's composition rather than assumed, because
Rev E makes the lipid fraction a swept control parameter. See
`biomass_composition.py` for that derivation and for why the generic
CH1.8O0.5N0.2 formula would overstate this organism's nitrogen draw by 99%.

Two substrates, not one, and the second is what makes the numbers work:
Rev E section 2.5 returns 75% of surplus protein hydrolysate to the fermenter
as its nitrogen source. That stream is *carbon* as well as nitrogen -- 0.51 kg
of the 6.80 kg/sol of biomass comes from it -- which is why methanol demand is
15.7 rather than 17.0 kg/sol.

That makes the plant size a fixed point rather than a multiplication: biomass
depends on how much protein is recycled, which depends on how much protein is
surplus, which depends on how much biomass there is. `solve_from_biomass_target`
and `solve_from_methanol_supply` close it algebraically in one step; there is no
iteration and no convergence tolerance to justify.

CROSS-CHECK AGAINST REV E SECTION 2.4, at 6.80 kg dry/sol and 26% lipid:

    quantity            derived   Rev E    delta
    biomass             6.800 kg   6.80     0.0%   (the target, by construction)
    methanol           15.720 kg  15.7     +0.1%
    O2                 14.125 kg  14.5     -2.6%
    CO2                10.667 kg  11.0     -3.0%
    biomass N           0.414 kg   0.39    +6.2%
    NH3 nitrogen makeup 0.232 kg   0.21   +10.6%
    metabolic water    14.244 L   17      -16.2%

The oxygen figure is additionally checked against an *independent* degree-of-
reduction balance, which agrees to machine precision -- see
`test_methylotroph_scp.py`. Two derivations from the same composition agreeing
is what establishes that the composition and the reaction describe one
organism; agreeing with Rev E to a few percent is what establishes that the
model is the one Rev E was estimating.

The two largest gaps are also the two least load-bearing. Rev E section 2.4's
"metabolic water 17 L" is a stream-list figure no Rev E balance table depends
on, where its O2 and CO2 figures drive sections 8.2 and 8.3. The nitrogen
makeup follows from biomass N being 6.2% high, and Rev E section 2.5's split
of that makeup between urine nitrification and shipped ammonium sulfate is
unaffected in proportion.

NITROGEN REMAINS A FLAGGED SIMPLIFICATION AT THE REST BOUNDARY. The reaction
above takes reduced nitrogen, as Rev E specifies (NH4+), and this module
requests `"Ammonia"`. BioSim inventories elemental N2 and nothing in it fixes
nitrogen (CLAUDE.md guardrail 8), so the boundary maps ammonia to a `nitrogen`
consumer on a mass-of-N basis and the Python-side ledger accounts for the
difference. Deliberately not "resolved" by switching the reaction to N2: that
would move the fermenter's oxygen demand ~3% while hiding the modelling gap.
"""

from __future__ import annotations

from dataclasses import dataclass

from marsbar_biosim.client import SimulationState
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.base import Composition, FlowRequest, Reactor, ResourceFlow
from marsbar_biosim.reactors.biomass_composition import (
    ElementalAmounts,
    ElementalFormula,
    MacromolecularComposition,
    amounts_from_formula,
    methylotroph_composition,
    solve_aerobic_balance,
)
from marsbar_biosim.reactors.fractionation import downstream_protein_demand

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"

METHANOL_DEGREE_OF_REDUCTION = 6.0
"""Electrons per mol of CH3OH on the standard convention (4 + 4 - 2 x 1 = 6),
the same figure Rev E section 2.1 quotes when it compares methanol against
acetate ("lower O2 demand per carbon, gamma 4 vs 6"). Exact from the formula,
so it is a module constant rather than a data-file entry -- the same treatment
`biomass_composition.py` gives the four atomic weights."""


class MethylotrophError(Exception):
    """The requested operating point is not physically consistent. Raised
    rather than clamped -- build spec standard 4."""


@dataclass(frozen=True)
class MethylotrophBalance:
    """One sol of fermenter operation. Every field kg/sol except where named.

    Per-sol rather than per-tick because Rev E states the whole architecture
    per sol and this is what gets checked against it; `step()` is the only
    place that converts, and it does so through `MissionClock` (guardrail 2).
    """

    biomass_kg: float
    biomass_from_methanol_kg: float
    biomass_from_protein_kg: float
    methanol_kg: float
    recycled_protein_kg: float
    oxygen_kg: float
    carbon_dioxide_kg: float
    ammonia_kg: float
    nitrogen_kg: float
    mineral_nutrients_kg: float
    water_kg: float
    composition: MacromolecularComposition
    formula: ElementalFormula

    @property
    def power_w(self) -> float:
        """Fermenter plus the downstream fractionation train.

        The fractionation train has no BioSim module of its own -- it is a mass
        split -- so its 3.2 kW is attributed here, to the yeast Injector's
        `powerConsumer`. Without that, BioSim's power ledger under-reports the
        food system by ~9% of its total draw, and that ledger is what the
        submission's scored power breakdown is generated from (build spec 7.8).
        """
        return constant(_STOICHIOMETRY, "fermenter_power") + constant(
            _STOICHIOMETRY, "fractionation_train_power"
        )


def _methanol_amounts(mass_kg: float) -> ElementalAmounts:
    """Element moles in `mass_kg` of CH3OH."""
    mol = mass_kg * 1000.0 / constant(_ELEMENTAL, "methanol_molar_mass")
    return ElementalAmounts(
        carbon_mol=mol, hydrogen_mol=4.0 * mol, oxygen_mol=mol, nitrogen_mol=0.0
    )


def protein_amounts(mass_kg: float) -> ElementalAmounts:
    """Element moles in `mass_kg` of average protein.

    Shared with `cultured_meat.py`, whose amino-acid feed is the same stream on
    the other side of the fractionation split.
    """
    grams = mass_kg * 1000.0
    return ElementalAmounts(
        carbon_mol=grams * constant(_ELEMENTAL, "protein_carbon_fraction") / 12.011,
        hydrogen_mol=grams * constant(_ELEMENTAL, "protein_hydrogen_fraction") / 1.008,
        oxygen_mol=grams * constant(_ELEMENTAL, "protein_oxygen_fraction") / 15.999,
        nitrogen_mol=grams * constant(_ELEMENTAL, "protein_nitrogen_fraction") / 14.007,
    )


def protein_degree_of_reduction() -> float:
    """gamma per C-mol of average protein, for the electron cross-check."""
    per_c_mol = protein_amounts(1.0).scaled(1.0 / protein_amounts(1.0).carbon_mol)
    return 4.0 + per_c_mol.hydrogen_mol - 2.0 * per_c_mol.oxygen_mol - 3.0 * per_c_mol.nitrogen_mol


def biomass_yield_on_methanol(composition: MacromolecularComposition) -> float:
    """Mass yield (kg dry biomass / kg methanol) at this composition.

    Rev E section 2.1 gives one figure, 0.40 kg/kg, at its design composition.
    That cannot be held constant across a lipid sweep: lipid is both more
    reduced and more carbon-dense than the protein it displaces, so a fixed
    methanol supply buys *less* dry mass at a higher lipid fraction. Holding the
    mass yield constant instead would make the sweep say the opposite of what
    the physics says -- that lipid is free.

    What is held constant is the ENERGETIC yield: the fraction of substrate
    electrons that end up in biomass. That fraction is back-derived from Rev E's
    0.40 kg/kg at Rev E's own design composition, so this function returns
    exactly 0.40 there and departs from it only as the composition departs.

    Over the Rev E section 2.2 control band (0.22-0.30 lipid) the yield moves
    about +-3.5%, which is the mechanism behind the band: at a fixed plant the
    sugar output moves with it, and the diet has no margin.
    """
    design = methylotroph_composition()
    design_formula = design.formula()
    reference_yield = constant(_STOICHIOMETRY, "yeast_biomass_yield_on_methanol")

    methanol_electrons_per_kg = (
        1000.0 / constant(_ELEMENTAL, "methanol_molar_mass") * METHANOL_DEGREE_OF_REDUCTION
    )
    design_electrons_per_kg = design_formula.carbon_mol_per_kg * design_formula.degree_of_reduction
    electron_yield = reference_yield * design_electrons_per_kg / methanol_electrons_per_kg

    formula = composition.formula()
    return (
        electron_yield
        * methanol_electrons_per_kg
        / (formula.carbon_mol_per_kg * formula.degree_of_reduction)
    )


def _recycle_gain() -> float:
    """kg of biomass produced per kg of *surplus* protein, before the fixed
    downstream draws are subtracted. `Y_protein x recycle_fraction`."""
    return constant(_STOICHIOMETRY, "yeast_biomass_yield_on_protein") * constant(
        _STOICHIOMETRY, "protein_recycle_fraction"
    )


def _complete(
    biomass_kg: float,
    composition: MacromolecularComposition,
    isolate_kg: float | None = None,
) -> MethylotrophBalance:
    """Given a biomass rate and a composition, close everything else."""
    demand = downstream_protein_demand(isolate_kg)
    surplus_protein_kg = biomass_kg * composition.protein - demand.total_kg
    if surplus_protein_kg < 0.0:
        raise MethylotrophError(
            f"at {biomass_kg:.4f} kg dry/sol and {composition.protein:.4f} protein fraction the "
            f"plant makes {biomass_kg * composition.protein:.4f} kg of protein, less than the "
            f"{demand.total_kg:.4f} kg the hybrid-meat scaffold, amino-acid and isolate draws "
            "take. There is no surplus to recycle, so Rev E section 2.5's nitrogen loop has no "
            "feed -- an operating limit, not a condition to clamp"
        )

    recycled_protein_kg = surplus_protein_kg * constant(_STOICHIOMETRY, "protein_recycle_fraction")
    biomass_from_protein_kg = recycled_protein_kg * constant(
        _STOICHIOMETRY, "yeast_biomass_yield_on_protein"
    )
    biomass_from_methanol_kg = biomass_kg - biomass_from_protein_kg
    if biomass_from_methanol_kg < 0.0:
        raise MethylotrophError(
            f"recycled protein alone would make {biomass_from_protein_kg:.4f} kg/sol against a "
            f"{biomass_kg:.4f} kg/sol target -- the fixed point has no physical solution here"
        )
    methanol_kg = biomass_from_methanol_kg / biomass_yield_on_methanol(composition)

    formula = composition.formula()
    substrates = _methanol_amounts(methanol_kg) + protein_amounts(recycled_protein_kg)
    biomass = amounts_from_formula(formula, biomass_kg)
    reaction = solve_aerobic_balance(substrates, biomass)

    if reaction.oxygen_mol < 0.0 or reaction.carbon_dioxide_mol < 0.0:
        raise MethylotrophError(
            f"elemental balance is not physically consistent: O2 {reaction.oxygen_mol:.4f} mol, "
            f"CO2 {reaction.carbon_dioxide_mol:.4f} mol. A negative term means the yield is too "
            "high for this substrate/composition pairing -- a data problem in "
            "reactor_stoichiometry.yaml, not a runtime condition to work around"
        )

    ammonia_kg = reaction.ammonia_mol * constant(_ELEMENTAL, "ammonia_molar_mass") / 1000.0
    # Ash, protein sulfur and nucleic-acid phosphorus, net of what the recycled
    # hydrolysate already brings back. Invisible to the C/H/O/N balance above
    # and worth 6.6% of the biomass -- see MacromolecularComposition.
    mineral_nutrients_kg = biomass_kg * composition.non_chon_fraction() - (
        recycled_protein_kg * constant(_ELEMENTAL, "protein_sulfur_fraction")
    )
    if mineral_nutrients_kg < 0.0:
        raise MethylotrophError(
            f"recycled hydrolysate carries more mineral matter ({-mineral_nutrients_kg:.4f} kg/sol "
            "surplus) than the biomass needs -- the mineral loop would have to reject it, which "
            "Rev E section 7.3 does not model"
        )
    return MethylotrophBalance(
        biomass_kg=biomass_kg,
        biomass_from_methanol_kg=biomass_from_methanol_kg,
        biomass_from_protein_kg=biomass_from_protein_kg,
        methanol_kg=methanol_kg,
        recycled_protein_kg=recycled_protein_kg,
        oxygen_kg=reaction.oxygen_mol * constant(_ELEMENTAL, "o2_molar_mass") / 1000.0,
        carbon_dioxide_kg=reaction.carbon_dioxide_mol
        * constant(_ELEMENTAL, "co2_molar_mass")
        / 1000.0,
        ammonia_kg=ammonia_kg,
        nitrogen_kg=ammonia_kg * constant(_ELEMENTAL, "ammonia_nitrogen_fraction"),
        mineral_nutrients_kg=mineral_nutrients_kg,
        water_kg=reaction.water_mol * constant(_ELEMENTAL, "water_molar_mass") / 1000.0,
        composition=composition,
        formula=formula,
    )


def solve_from_biomass_target(
    biomass_kg_per_sol: float | None = None,
    lipid_fraction: float | None = None,
    isolate_kg: float | None = None,
) -> MethylotrophBalance:
    """Size the fermenter to a dry-biomass target (Rev E's locked 6.80 kg/sol).

    The nominal case. Rev E section 2.2 derives the target from the sugar
    demand, so this is the direction the design was specified in.
    """
    composition = methylotroph_composition(lipid_fraction)
    target = (
        constant(_STOICHIOMETRY, "yeast_output_target")
        if biomass_kg_per_sol is None
        else biomass_kg_per_sol
    )
    return _complete(target, composition, isolate_kg)


def solve_from_methanol_supply(
    methanol_kg_per_sol: float, lipid_fraction: float | None = None
) -> MethylotrophBalance:
    """Size the fermenter to a fixed methanol supply, letting biomass fall out.

    THE DIRECTION THE LIPID SWEEP HAS TO USE. A phase-II C:N excursion does not
    resize the plant -- the fermenters, the methanol tanks and the electrolyser
    are all built. What moves is the composition of what comes out of a fixed
    carbon supply. Sweeping lipid fraction through `solve_from_biomass_target`
    would hold biomass constant and so hide the mechanism entirely.

    Closes the same fixed point algebraically, in the other direction:

        B = B_methanol + g x (B x protein_fraction - fixed_draws)
        B = (B_methanol - g x fixed_draws) / (1 - g x protein_fraction)

    where g = yeast_biomass_yield_on_protein x protein_recycle_fraction.
    """
    composition = methylotroph_composition(lipid_fraction)
    biomass_from_methanol_kg = methanol_kg_per_sol * biomass_yield_on_methanol(composition)

    gain = _recycle_gain()
    denominator = 1.0 - gain * composition.protein
    if denominator <= 0.0:
        raise MethylotrophError(
            "the protein recycle loop does not converge at this composition: recycling "
            f"{gain:.4f} kg of biomass per kg of surplus protein against a protein fraction of "
            f"{composition.protein:.4f} is self-sustaining, which is not physical"
        )
    demand = downstream_protein_demand()
    biomass_kg = (biomass_from_methanol_kg - gain * demand.total_kg) / denominator
    if biomass_kg <= 0.0:
        raise MethylotrophError(
            f"{methanol_kg_per_sol:.4f} kg/sol of methanol cannot sustain the fixed downstream "
            f"protein draws ({demand.total_kg:.4f} kg/sol) -- the plant is below its minimum "
            "viable size"
        )
    return _complete(biomass_kg, composition)


class MethylotrophSCPReactor(Reactor):
    """Rev E section 2's fermenter, as a BioSim `Injector`.

    Exported as `MethylotrophSCPReactor`; there is no `YeastSCPReactor` alias,
    deliberately. The substrate, the organism, the composition model and the
    nitrogen source all changed, so a name that still resolved would let old
    call sites keep working against arithmetic that no longer means what they
    assume.
    """

    name = "Yeast_SCP_Reactor"
    """Unchanged, because it is the `moduleName` in `marsbar_spec.py` and
    `moduleName` is fixed at `/start` (CLAUDE.md guardrails 5 and 12). Renaming
    the Injector would mean rebuilding the config for a cosmetic gain."""

    def __init__(
        self,
        biomass_kg_per_sol: float | None = None,
        lipid_fraction: float | None = None,
    ) -> None:
        """Both default to the sourced Rev E design point (6.80 kg dry/sol at
        26% lipid). `lipid_fraction` is passed explicitly by the sweep and by
        `control.py`'s band check."""
        self.balance = solve_from_biomass_target(biomass_kg_per_sol, lipid_fraction)

    def step(self, state: SimulationState, clock: MissionClock) -> FlowRequest:
        """Per-tick flows at the sized operating point.

        `state` is unread, and that is a real limitation rather than an
        oversight: the substrate is methanol, which has no BioSim store to read
        a level from (there is no such resource type and none can be added after
        `/start`). The Python layer owns that inventory, so throttling on a low
        methanol stock is a `control.py` responsibility working from the
        methanol plant's own output, not something this module can see here.
        """
        del state
        per_tick = clock.per_sol_to_per_tick
        b = self.balance
        composition = Composition(
            carbon_fraction=b.formula.carbon_fraction,
            nitrogen_fraction=b.formula.nitrogen_fraction,
        )

        return FlowRequest(
            reactor_name=self.name,
            consumes=(
                ResourceFlow("Methanol", per_tick(b.methanol_kg), "kg"),
                ResourceFlow("ProteinHydrolysate", per_tick(b.recycled_protein_kg), "kg"),
                ResourceFlow("O2", per_tick(b.oxygen_kg), "kg"),
                ResourceFlow("Ammonia", per_tick(b.ammonia_kg), "kg"),
                ResourceFlow("MineralNutrients", per_tick(b.mineral_nutrients_kg), "kg"),
                ResourceFlow("Power", b.power_w, "W"),
            ),
            produces=(
                ResourceFlow("YeastBiomass", per_tick(b.biomass_kg), "kg", composition=composition),
                ResourceFlow("CO2", per_tick(b.carbon_dioxide_kg), "kg"),
                # Metabolic water. Rev E section 8.4 books the fermenter's
                # spent broth separately at 190 L/sol; that is a process stream
                # carried across ticks by the recycle loop, not a reaction
                # product, so it is not in this balance.
                ResourceFlow("DirtyWater", per_tick(b.water_kg), "L"),
            ),
        )
