"""Mass, carbon and nitrogen closure checking for reactor `FlowRequest`s.

Build spec standard 4: "No slack terms to close a balance. If it doesn't
close, say so and stop." `check_closure()` does exactly that -- it raises
`ClosureError` rather than absorbing a mismatch, and it is mandatory before
any reactor's `FlowRequest` is sent to BioSim (build spec section 6's
pseudocode calls it in the tick loop before `client.set_*_flows()`).

Every resource is converted to kg (mass), kg-carbon and kg-nitrogen via
`data/elemental_composition.yaml` before consumes and produces are compared
-- `ResourceFlow.rate` alone is not comparable across resources measured in
different units (moles for gases, liters for water, kilograms for solids).
"""

from __future__ import annotations

from dataclasses import dataclass

from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.base import FlowRequest, ResourceFlow

_ELEMENTAL = "elemental_composition.yaml"

PER_FLOW_COMPOSITION = "PER_FLOW_COMPOSITION"
"""Registry sentinel: this resource's composition is a design parameter, so it
must arrive on the `ResourceFlow` as a `Composition` rather than being looked
up from a sourced constant. See `reactors.base.Composition` for why exactly two
resources need it."""

# resource_type -> (molar_mass_yaml_key or None, carbon_fraction_key, nitrogen_fraction_key)
# resource_type strings match client.py's REST-parsed casing (confirmed live
# against tests/fixtures/state_tick0.json's "type" values), since a Reactor
# reads its ceilings/actuals from `SimulationState`, which uses that casing.
# MARSBAR-internal types (everything BioSim has no name for) are contracted in
# `reactors/base.py`'s `ResourceFlow.resource_type` docstring -- that table and
# this registry must agree, and the registry is what enforces it.
_RESOURCE_REGISTRY: dict[str, tuple[str | None, str, str]] = {
    "CO2": ("co2_molar_mass", "co2_carbon_fraction", "co2_nitrogen_fraction"),
    "O2": ("o2_molar_mass", "o2_carbon_fraction", "o2_nitrogen_fraction"),
    "H2": ("h2_molar_mass", "h2_carbon_fraction", "h2_nitrogen_fraction"),
    "Nitrogen": (
        "nitrogen_gas_molar_mass",
        "nitrogen_gas_carbon_fraction",
        "nitrogen_gas_nitrogen_fraction",
    ),
    "Methane": ("methane_molar_mass", "methane_carbon_fraction", "methane_nitrogen_fraction"),
    "DryWaste": (None, "dry_waste_carbon_fraction", "dry_waste_nitrogen_fraction"),
    "Food": (None, "food_carbon_fraction", "food_nitrogen_fraction"),
    "Biomass": (
        None,
        "microbial_biomass_carbon_fraction",
        "microbial_biomass_nitrogen_fraction",
    ),
    "FermentableSubstrate": (
        None,
        "generic_carbohydrate_carbon_fraction",
        "generic_carbohydrate_nitrogen_fraction",
    ),
    "PotableWater": (None, "water_carbon_fraction", "water_nitrogen_fraction"),
    "GreyWater": (None, "water_carbon_fraction", "water_nitrogen_fraction"),
    "DirtyWater": (None, "water_carbon_fraction", "water_nitrogen_fraction"),
    # ---- Rev E internal streams. See reactors/base.py for the REST mapping. ----
    "Methanol": ("methanol_molar_mass", "methanol_carbon_fraction", "methanol_nitrogen_fraction"),
    "Ammonia": ("ammonia_molar_mass", "ammonia_carbon_fraction", "ammonia_nitrogen_fraction"),
    # Hexose released by the beta-glucanase/mannanase hold (Rev E section 2.3).
    # Free glucose and mannose are C6H12O6, whose 0.40002 carbon fraction is the
    # generic CH2O unit exactly -- not an approximation, the same number.
    "HydrolysedGlucan": (
        None,
        "generic_carbohydrate_carbon_fraction",
        "generic_carbohydrate_nitrogen_fraction",
    ),
    # The four protein streams share one composition and are kept as four types
    # so that fractionation's routing is checkable: a test can assert that every
    # stream leaving the split is consumed by the module Rev E sends it to, and
    # a single merged "Protein" type would make that assertion vacuous.
    "ProteinIsolate": (None, "protein_carbon_fraction", "protein_nitrogen_fraction"),
    "AminoAcids": (None, "protein_carbon_fraction", "protein_nitrogen_fraction"),
    "ProteinHydrolysate": (None, "protein_carbon_fraction", "protein_nitrogen_fraction"),
    "MeatScaffold": (None, "protein_carbon_fraction", "protein_nitrogen_fraction"),
    # Unconverted cell wall -- still (C6H10O5)n, not free hexose.
    "Fibre": (None, "glucan_carbon_fraction", "glucan_nitrogen_fraction"),
    # Ash, protein sulfur and nucleic-acid phosphorus. Carries no C and no N, so
    # it is invisible to every elemental balance and visible only to the mass
    # balance -- which is exactly why it needs a resource type of its own rather
    # than being folded into a stream that has one.
    "MineralNutrients": (
        None,
        "mineral_nutrient_carbon_fraction",
        "mineral_nutrient_nitrogen_fraction",
    ),
    "YeastBiomass": (None, PER_FLOW_COMPOSITION, PER_FLOW_COMPOSITION),
    "MineralResidue": (None, PER_FLOW_COMPOSITION, PER_FLOW_COMPOSITION),
    "HybridMeat": (None, PER_FLOW_COMPOSITION, PER_FLOW_COMPOSITION),
}
"""Every resource type a reactor's `FlowRequest` can carry, except `Power`
(energy, not matter -- deliberately excluded from a mass/carbon/N ledger,
not an oversight) and `Air` (a reactor never consumes/produces atmosphere
directly; it goes through a store, per CLAUDE.md guardrail 13)."""

_WATER_DENSITY_KEY = "water_density"


class ClosureError(Exception):
    """A `FlowRequest` does not balance within tolerance. Raised, never
    silently absorbed -- build spec standard 4."""


class UnknownResourceError(Exception):
    """A `ResourceFlow.resource_type` isn't in `_RESOURCE_REGISTRY`, or its
    `units` don't match what that resource type is measured in. Fails
    loudly rather than silently skipping a resource in the closure sum."""


@dataclass(frozen=True)
class ClosureTolerances:
    """Every tolerance here needs a justification, not just a number (build
    spec standard 6). Relative, not absolute: `elemental_composition.yaml`'s
    molar masses are sourced to 3-5 decimal places (real IUPAC values, but
    truncated), and propagating several of them through a reactor's
    elemental balance accumulates rounding that scales with the size of the
    flow, not a fixed absolute amount -- confirmed while writing
    yeast_scp.py's tests: a 20 kg-scale request showed an ~0.013 kg (0.045%)
    residual purely from constant rounding, not a stoichiometry bug (traced
    by hand before concluding that; see the reactor's own module docstring
    for the derivation this is checking). `relative` catches a real
    stoichiometric error, which shows up at the percent scale, not the
    rounding scale; `absolute_floor_kg` keeps a near-zero request (e.g. an
    empty store) from dividing by a near-zero magnitude.
    """

    relative: float = 1e-3
    absolute_floor_kg: float = 1e-6

    def limit(self, a: float, b: float) -> float:
        return max(self.absolute_floor_kg, self.relative * max(abs(a), abs(b)))


def _to_kg(flow: ResourceFlow) -> float:
    """Convert one `ResourceFlow` to kilograms."""
    if flow.resource_type not in _RESOURCE_REGISTRY:
        raise UnknownResourceError(
            f"{flow.resource_type!r} is not in balance._RESOURCE_REGISTRY -- "
            "add it with a sourced elemental_composition.yaml entry before "
            "using it in a FlowRequest"
        )
    molar_mass_key = _RESOURCE_REGISTRY[flow.resource_type][0]

    if flow.units == "kg":
        return flow.rate
    if flow.units == "L":
        return flow.rate * constant(_ELEMENTAL, _WATER_DENSITY_KEY)
    if flow.units == "mol":
        if molar_mass_key is None:
            raise UnknownResourceError(
                f"{flow.resource_type!r} has no molar mass -- it isn't a gas, so "
                f"a ResourceFlow for it should use units='kg', not 'mol'"
            )
        grams_per_mole = constant(_ELEMENTAL, molar_mass_key)
        return flow.rate * grams_per_mole / 1000.0
    if flow.units == "W":
        raise UnknownResourceError(
            f"{flow.resource_type!r} is in watts, which is energy, not mass -- only a "
            "'Power' flow may use units='W', and check_closure() drops those before "
            "converting anything. Reaching here means a non-Power flow was given W."
        )
    raise UnknownResourceError(f"unhandled units {flow.units!r} for {flow.resource_type!r}")


def _fractions(flow: ResourceFlow) -> tuple[float, float]:
    """This flow's (carbon, nitrogen) mass fractions.

    Sourced from `elemental_composition.yaml` for every resource whose
    composition is a physical property, and from the flow itself for the two
    whose composition is a design parameter. The two cases are mutually
    exclusive and both are enforced: supplying a `Composition` on a resource
    with a sourced constant would let a caller override that constant without
    a data-file change, and omitting one where the registry demands it would
    leave the closure check with no composition at all.
    """
    _, carbon_key, nitrogen_key = _RESOURCE_REGISTRY[flow.resource_type]

    if carbon_key is PER_FLOW_COMPOSITION:
        if flow.composition is None:
            raise UnknownResourceError(
                f"{flow.resource_type!r} composition is a design parameter (it moves with "
                "the swept lipid fraction), so the ResourceFlow must carry an explicit "
                "reactors.base.Composition -- there is no sourced constant to fall back on"
            )
        return (flow.composition.carbon_fraction, flow.composition.nitrogen_fraction)

    if flow.composition is not None:
        raise UnknownResourceError(
            f"{flow.resource_type!r} has a sourced composition in {_ELEMENTAL} "
            f"({carbon_key}, {nitrogen_key}); passing an explicit Composition would "
            "override a sourced constant from code, which build spec standard 2 forbids"
        )
    return (constant(_ELEMENTAL, carbon_key), constant(_ELEMENTAL, nitrogen_key))


def _to_carbon_kg(flow: ResourceFlow) -> float:
    return _to_kg(flow) * _fractions(flow)[0]


def _to_nitrogen_kg(flow: ResourceFlow) -> float:
    return _to_kg(flow) * _fractions(flow)[1]


def check_closure(request: FlowRequest, tolerances: ClosureTolerances | None = None) -> None:
    """Raise `ClosureError` unless `request`'s consumes and produces balance
    in total mass, carbon and nitrogen, each within `tolerances`.

    `Power` flows are ignored (energy, not matter -- see
    `_RESOURCE_REGISTRY`'s docstring). Everything else must be registered;
    an unrecognized resource type is a loud `UnknownResourceError`, not a
    skipped term, because silently excluding a resource from the sum would
    make an imbalance look like a closure.
    """
    tolerances = tolerances if tolerances is not None else ClosureTolerances()
    consumed = [f for f in request.consumes if f.resource_type != "Power"]
    produced = [f for f in request.produces if f.resource_type != "Power"]

    mass_in = sum(_to_kg(f) for f in consumed)
    mass_out = sum(_to_kg(f) for f in produced)
    carbon_in = sum(_to_carbon_kg(f) for f in consumed)
    carbon_out = sum(_to_carbon_kg(f) for f in produced)
    nitrogen_in = sum(_to_nitrogen_kg(f) for f in consumed)
    nitrogen_out = sum(_to_nitrogen_kg(f) for f in produced)

    errors = []
    if abs(mass_in - mass_out) > tolerances.limit(mass_in, mass_out):
        errors.append(f"mass: {mass_in:.6f} kg in vs {mass_out:.6f} kg out")
    if abs(carbon_in - carbon_out) > tolerances.limit(carbon_in, carbon_out):
        errors.append(f"carbon: {carbon_in:.6f} kg in vs {carbon_out:.6f} kg out")
    if abs(nitrogen_in - nitrogen_out) > tolerances.limit(nitrogen_in, nitrogen_out):
        errors.append(f"nitrogen: {nitrogen_in:.6f} kg in vs {nitrogen_out:.6f} kg out")

    if errors:
        raise ClosureError(
            f"{request.reactor_name} does not close within tolerance: " + "; ".join(errors)
        )


# =========================================================================== #
# Habitat-scale ledgers -- Rev E sections 7.3, 8.2 and 8.3.
#
# `check_closure()` above checks one reactor's own arithmetic. These check
# something different and, for the submission, more important: whether the
# habitat as a whole is a carbon sink, an oxygen source, and a mineral loop.
# Rev E section 8.2's carbon closure is the headline result of the entire
# architecture, so it is asserted here and tested, rather than being observed
# in a plot after the fact.
#
# These operate on a `HabitatDesignPoint` -- the per-sol design figures the
# reactor models produce -- not on a live `SimulationState`. That is deliberate:
# the closure is a property of the design and has to be checkable without a
# server, and BioSim cannot represent the mineral loop at all. `scenario.py`
# compares a running simulation against this, which is a different check.
# =========================================================================== #

_HABITAT = "habitat_streams.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"


@dataclass(frozen=True)
class HabitatDesignPoint:
    """Everything the habitat ledgers need, in kg/sol.

    Assembled by `habitat_design_point()` from the reactor models rather than
    read from Rev E, so that a reactor whose arithmetic drifts away from Rev E
    shows up here instead of being masked by Rev E's own figures being
    hard-coded on both sides of the comparison.
    """

    fermenter_carbon_dioxide_kg: float
    fermenter_oxygen_kg: float
    cultured_meat_carbon_dioxide_kg: float
    cultured_meat_oxygen_kg: float
    methanol_plant_carbon_dioxide_kg: float
    electrolyser_oxygen_kg: float
    spirulina_biomass_kg: float
    recycled_protein_kg: float
    protein_bleed_kg: float
    residue_kg: float
    residue_carbon_fraction: float
    """The mineralization residue and its carbon content, carried because the
    habitat's only internal carbon source besides the crew and the reactors is
    oxidising it. The fraction moves with the swept lipid fraction, so it
    cannot be looked up from a static constant."""

    @property
    def spirulina_carbon_dioxide_kg(self) -> float:
        """Rev E section 3's 0.9 kg CO2/sol, derived rather than read.

        `spirulina_co2_to_biomass_ratio` x `spirulina_output_target` reproduces
        Rev E's figure to within 1%, which is the check that the ratio and the
        design point describe the same photobioreactor.
        """
        return self.spirulina_biomass_kg * constant(
            _STOICHIOMETRY, "spirulina_co2_to_biomass_ratio"
        )

    @property
    def spirulina_oxygen_kg(self) -> float:
        """Derived through the 1.2:1 molar O2:CO2 ratio, NOT read from Rev E.

        Gives 0.785 kg/sol against the 1.0 Rev E section 8.3 books, a 21% gap
        that is in Rev E's arithmetic rather than in the ratio -- Rev E
        section 3 states the same 1.2:1 itself. Deriving it here means the
        oxygen ledger is consistent with the reactor rather than with the table.
        """
        co2_mol = self.spirulina_carbon_dioxide_kg * 1000.0 / constant(_ELEMENTAL, "co2_molar_mass")
        o2_mol = co2_mol * constant(_STOICHIOMETRY, "spirulina_o2_co2_molar_ratio")
        return o2_mol * constant(_ELEMENTAL, "o2_molar_mass") / 1000.0


@dataclass(frozen=True)
class HabitatBalance:
    """One habitat-scale ledger, kept term by term because the aggregate
    closing is not the interesting part -- which term dominates is what the
    submission has to be able to show.

    `produced` and `consumed` always mean what they say. The two ledgers ask
    different questions of them, so each has its own named margin rather than
    one signed residual whose meaning flips between resources:

    * carbon asks *can the habitat absorb everything it emits* -> `sink_margin_kg`
    * oxygen asks *does supply cover demand*                    -> `supply_margin_kg`

    Both are positive when the answer is yes.
    """

    resource: str
    produced: tuple[tuple[str, float], ...]
    consumed: tuple[tuple[str, float], ...]
    tolerance_fraction: float

    @property
    def produced_total_kg(self) -> float:
        return sum(value for _, value in self.produced)

    @property
    def consumed_total_kg(self) -> float:
        return sum(value for _, value in self.consumed)

    @property
    def sink_margin_kg(self) -> float:
        """Consumption capacity beyond production. Carbon's reading: positive
        means nothing has to be vented."""
        return self.consumed_total_kg - self.produced_total_kg

    @property
    def supply_margin_kg(self) -> float:
        """Production beyond consumption. Oxygen's reading: positive means no
        dedicated OGA is needed."""
        return self.produced_total_kg - self.consumed_total_kg

    @property
    def scale_kg(self) -> float:
        return max(self.produced_total_kg, self.consumed_total_kg)

    @property
    def closes(self) -> bool:
        """Within tolerance of balancing either way.

        Note that `closes` is the right test for carbon and the wrong one for
        oxygen: oxygen closing exactly would mean zero margin, which is a design
        failure, not a success. `check_habitat_oxygen`'s docstring says so and
        its test asserts `supply_margin_kg > 0` rather than this.
        """
        return abs(self.sink_margin_kg) <= self.tolerance_fraction * self.scale_kg

    def describe(self) -> str:
        lines = [f"{self.resource} (kg/sol):"]
        lines += [f"  produced  {name:<26} {value:8.3f}" for name, value in self.produced]
        lines += [f"  consumed  {name:<26} {value:8.3f}" for name, value in self.consumed]
        lines.append(
            f"  = produced {self.produced_total_kg:.3f}, consumed "
            f"{self.consumed_total_kg:.3f}, sink margin {self.sink_margin_kg:+.3f}"
        )
        return "\n".join(lines)


HABITAT_CLOSURE_TOLERANCE = 0.05
"""Fraction of the larger side of a habitat ledger that the residual may reach.

JUSTIFICATION, because a tolerance without one is a fudge factor. Three known
sources of disagreement stack here, and 5% covers them with room to spare while
staying far below the effect being measured:

1. Rev E hand-tuned `methanol_plant_oversize_factor` to 1.17 against its own
   11.0 kg CO2/sol fermenter figure. This package derives 10.67 from Rev E
   section 2.2's composition, so the plant is slightly larger than the carbon
   supply strictly needs and the ledger sits in surplus sink capacity rather
   than exactly balanced.
2. The derived fermenter O2 and CO2 sit 2.6% and 3.0% below Rev E's; derived
   spirulina O2 sits 21% below Rev E's section 8.3 figure (Rev E's own 1.2:1
   ratio does not reproduce its own table); derived cultured-cell O2 is 2x
   Rev E's, whose 0.4 kg/sol is not consistent with its own 1.0 kg/sol CO2 --
   oxidising that much carbon takes roughly 0.73 kg of O2 at minimum. These are
   per-term and partly cancel across a ledger.
3. Constant rounding propagated through several molar masses, the same effect
   `ClosureTolerances` documents at the reactor scale.

MEASURED AT THE DESIGN POINT, which is what sets the number rather than the
list above: carbon closes with a sink margin of +1.35% of flux and oxygen runs
a +0.79 kg/sol supply margin (2.8% of demand). 5% leaves roughly 3.5x headroom
on the carbon figure.

WHAT IT IS NOT WIDE ENOUGH TO HIDE, and this is the point. At an oversize
factor of 1.0 the carbon margin is -12.4% of flux and the oxygen margin is
-11.3% of demand. Both are more than twice this tolerance, which is what makes
`test_balance_habitat.py`'s oversize-1.0 assertions a real demonstration of why
the 17% oversize exists rather than a tautology.
"""


def habitat_design_point(
    lipid_fraction: float | None = None,
    methanol_oversize_factor: float | None = None,
    medium_recycle_fraction: float | None = None,
    biomass_kg_per_sol: float | None = None,
    isolate_kg: float | None = None,
) -> HabitatDesignPoint:
    """Assemble the design point from the reactor models.

    Imported inside the function rather than at module scope: `balance.py` is
    what the reactors import to check themselves, so importing them here at
    module scope would make the dependency circular.
    """
    from marsbar_biosim.reactors.cultured_meat import solve_cultured_meat
    from marsbar_biosim.reactors.fractionation import fractionate
    from marsbar_biosim.reactors.methanol_plant import solve_methanol_plant
    from marsbar_biosim.reactors.methylotroph_scp import solve_from_biomass_target

    fermenter = solve_from_biomass_target(biomass_kg_per_sol, lipid_fraction, isolate_kg)
    plant = solve_methanol_plant(fermenter.methanol_kg, methanol_oversize_factor)
    meat = solve_cultured_meat(medium_recycle_fraction=medium_recycle_fraction)
    split = fractionate(fermenter.biomass_kg, fermenter.composition, isolate_kg)

    return HabitatDesignPoint(
        fermenter_carbon_dioxide_kg=fermenter.carbon_dioxide_kg,
        fermenter_oxygen_kg=fermenter.oxygen_kg,
        cultured_meat_carbon_dioxide_kg=meat.carbon_dioxide_kg,
        cultured_meat_oxygen_kg=meat.oxygen_kg,
        methanol_plant_carbon_dioxide_kg=plant.carbon_dioxide_kg,
        electrolyser_oxygen_kg=plant.oxygen_co_production_kg,
        spirulina_biomass_kg=constant(_STOICHIOMETRY, "spirulina_output_target"),
        recycled_protein_kg=split.recycled_protein_kg,
        protein_bleed_kg=split.protein_bleed_kg,
        residue_kg=split.residue_kg,
        residue_carbon_fraction=split.residue.carbon_fraction,
    )


def mineralization_co2_kg(habitat: HabitatDesignPoint) -> float:
    """CO2 released by wet-air oxidising the residue and the protein bleed.

    THE HABITAT'S ONLY INTERNAL CARBON SOURCE BESIDES THE CREW AND THE
    REACTORS, and it was missing from this ledger until 2026-08-11. Without it
    the balance consumed 29.2 kg CO2/sol against 27.7 produced with nothing
    supplying the difference -- which showed up in BioSim exactly as it should,
    as the methanol plant running at 73% of demand and the photobioreactor
    starved outright.

    Rev E section 7.2 states the intent plainly -- "dry waste is a mineral and
    CO2 recovery stream, not a feedstock" -- and the loop was modelled for its
    minerals with its carbon dropped on the floor.
    """
    carbon_kg = (
        habitat.residue_kg * habitat.residue_carbon_fraction
        + habitat.protein_bleed_kg * constant(_HABITAT, "protein_bleed_carbon_fraction")
    )
    oxidised_kg = carbon_kg * constant(_HABITAT, "mineralization_carbon_oxidation_efficiency")
    # Carbon mass -> CO2 mass via the existing sourced mass fraction, rather
    # than a new molar-mass pair that would have to be kept consistent with it.
    return oxidised_kg / constant(_ELEMENTAL, "co2_carbon_fraction")


def check_habitat_carbon(habitat: HabitatDesignPoint) -> HabitatBalance:
    """Rev E section 8.2. Does the habitat's carbon loop close?

    THE HEADLINE RESULT OF THE ARCHITECTURE. Biology alone is a net CO2 *source*
    of about 10 kg/sol -- spirulina and the grow bay absorb 1.8 against 12
    emitted. The system becomes a sink only because the methanol plant is inside
    the boundary, and only because that plant is run 17% above the fermenter's
    substrate need. What it retires is the habitat's carbon vent and, with it,
    the ~6.1 tonnes of water an open-loop Sabatier architecture loses over 500
    sols -- more than the entire Earth food allowance.

    Returns the ledger rather than raising, because both the closing and the
    failing case are results worth reporting: `test_balance_habitat.py` asserts
    closure at the design point AND failure at an oversize of 1.0, and the
    second is what documents why the oversize exists.
    """
    return HabitatBalance(
        resource="CO2",
        produced=(
            ("crew respiration", constant(_HABITAT, "crew_co2_production")),
            ("mineralization", mineralization_co2_kg(habitat)),
            ("yeast fermenter", habitat.fermenter_carbon_dioxide_kg),
            ("cultured cells", habitat.cultured_meat_carbon_dioxide_kg),
        ),
        consumed=(
            ("methanol synthesis", habitat.methanol_plant_carbon_dioxide_kg),
            ("spirulina PBR", habitat.spirulina_carbon_dioxide_kg),
            ("aeroponic greens", constant(_HABITAT, "aeroponics_co2_uptake")),
        ),
        tolerance_fraction=HABITAT_CLOSURE_TOLERANCE,
    )


def check_habitat_oxygen(habitat: HabitatDesignPoint) -> HabitatBalance:
    """Rev E section 8.3. Does the habitat run an oxygen surplus?

    "The food system consumes more oxygen than the crew do, and also supplies
    all of it. This is the opposite of the intuition the flow diagram creates."

    The supply term that matters is the electrolyser's, and it is a *co-product*
    of the methanol plant's hydrogen draw, not a sized oxygen source -- which is
    why the same 17% oversize that closes carbon also supplies the oxygen
    margin, and why Rev E deletes the dedicated OGA entirely.

    Read this one through `supply_margin_kg`, not `closes`: unlike carbon,
    oxygen balancing exactly would be a design *failure*. Rev E reports a
    +1.2 kg/sol surplus and deletes the dedicated OGA on the strength of it.
    """
    return HabitatBalance(
        resource="O2",
        produced=(
            ("electrolyser co-product", habitat.electrolyser_oxygen_kg),
            ("spirulina", habitat.spirulina_oxygen_kg),
            ("aeroponic greens", constant(_HABITAT, "aeroponics_o2_production")),
        ),
        consumed=(
            ("crew", constant(_HABITAT, "crew_o2_consumption")),
            ("yeast fermenter", habitat.fermenter_oxygen_kg),
            ("cultured cells", habitat.cultured_meat_oxygen_kg),
            ("mineral loop", constant(_HABITAT, "mineral_loop_o2_consumption")),
        ),
        tolerance_fraction=HABITAT_CLOSURE_TOLERANCE,
    )


@dataclass(frozen=True)
class ElementRecovery:
    """One element's recovery, split by the path it takes back.

    THE SPLIT IS THE POINT. Rev E section 7.3 reports nitrogen at 98% recovery
    against 85% for phosphorus, potassium and sulfur, and the difference is
    structural rather than chemical: 46% of fermenter nitrogen returns through
    the section 2.5 protein recycle without ever entering the wet-air oxidation
    loop. Pooling the two paths and applying one recovery rate gets the
    percentage wrong in whichever direction the pooling rounds.
    """

    element: str
    circulating_kg_per_sol: float
    recycle_path_kg_per_sol: float
    oxidation_path_recovered_kg_per_sol: float

    @property
    def oxidation_path_input_kg_per_sol(self) -> float:
        """What is left for the oxidation loop after the recycle path."""
        return self.circulating_kg_per_sol - self.recycle_path_kg_per_sol

    @property
    def recovered_kg_per_sol(self) -> float:
        return self.recycle_path_kg_per_sol + self.oxidation_path_recovered_kg_per_sol

    @property
    def recovery_fraction(self) -> float:
        if self.circulating_kg_per_sol <= 0.0:
            return 0.0
        return self.recovered_kg_per_sol / self.circulating_kg_per_sol

    @property
    def makeup_kg_per_sol(self) -> float:
        """Shipped element mass, in kg of the ELEMENT, not of a salt.

        Rev E section 7.3 quotes makeup as salt mass (ammonium sulfate,
        phosphate, KCl, sulfate). Converting would need a salt-form assumption
        per element that Rev E does not state, and inventing four of them to
        make the numbers look comparable is exactly the kind of fabricated
        precision this project's standards exist to prevent. Reported as
        element mass, which is unambiguous.
        """
        return self.circulating_kg_per_sol - self.recovered_kg_per_sol


@dataclass(frozen=True)
class MineralLedger:
    """Rev E section 7.3's N/P/K/S loop.

    BioSim models none of this -- there is no mineral resource type, no urine
    composition and no ash -- so this runs Python-side alongside the nitrogen
    ledger the build spec (7.5) already requires, and the ConOps has to say so.

    Rev E's framing is worth keeping attached to the numbers: every other loop
    in MARSBAR had a return path and minerals did not. They left inside feces,
    inedible biomass, cell debris, fractionation residue and brine, and were
    replaced by shipped salts -- 1,175 kg of them over the mission.
    """

    nitrogen: ElementRecovery
    phosphorus: ElementRecovery
    potassium: ElementRecovery
    sulfur: ElementRecovery

    @property
    def elements(self) -> tuple[ElementRecovery, ...]:
        return (self.nitrogen, self.phosphorus, self.potassium, self.sulfur)

    def describe(self) -> str:
        header = (
            f"{'element':<10}{'circulating':>12}{'via recycle':>12}"
            f"{'via oxidn':>11}{'recovered':>11}{'makeup':>9}"
        )
        lines = [
            header,
            f"{'':<10}{'kg/sol':>12}{'kg/sol':>12}{'kg/sol':>11}{'%':>11}{'kg/sol':>9}",
        ]
        for e in self.elements:
            lines.append(
                f"{e.element:<10}{e.circulating_kg_per_sol:>12.4f}"
                f"{e.recycle_path_kg_per_sol:>12.4f}"
                f"{e.oxidation_path_recovered_kg_per_sol:>11.4f}"
                f"{100 * e.recovery_fraction:>11.1f}{e.makeup_kg_per_sol:>9.4f}"
            )
        return "\n".join(lines)


def check_mineral_loop(habitat: HabitatDesignPoint) -> MineralLedger:
    """Rev E section 7.3, with nitrogen modelled as two paths.

    Nitrogen's recycle path is derived from the fractionation split's actual
    recycled-protein mass rather than read from Rev E, so it moves with the
    lipid fraction; the other three elements have only the oxidation path and
    are `circulating x mineral_recovery_efficiency`.

    WHERE THIS DISAGREES WITH REV E, and it is not a small gap. Rev E section
    7.3 reports 98% nitrogen recovery. Decomposed into its own two paths that
    requires the oxidation path to run at 97%, not the 85% Rev E states and
    which its own phosphorus, potassium and sulfur rows all sit at exactly.
    Applying 85% consistently gives ~91%, and quadruples the shipped nitrogen
    makeup -- roughly 21 kg of nitrogen over the mission against the ~5 kg
    Rev E's 24 kg of ammonium sulfate corresponds to. Reported, not reconciled:
    Rev E gives no basis for nitrogen recovering better than the other three
    through the same reactor.
    """
    recovery = constant(_HABITAT, "mineral_recovery_efficiency")

    def oxidation_only(element: str, circulating_key: str) -> ElementRecovery:
        circulating = constant(_HABITAT, circulating_key)
        return ElementRecovery(
            element=element,
            circulating_kg_per_sol=circulating,
            recycle_path_kg_per_sol=0.0,
            oxidation_path_recovered_kg_per_sol=circulating * recovery,
        )

    nitrogen_circulating = constant(_HABITAT, "mineral_circulating_nitrogen")
    # Rev E section 2.5: surplus protein hydrolysate goes straight back to the
    # fermenter as its nitrogen source -- a hold tank, a pump and a bleed valve,
    # not an oxidation step.
    nitrogen_via_recycle = habitat.recycled_protein_kg * constant(
        _ELEMENTAL, "protein_nitrogen_fraction"
    )
    if nitrogen_via_recycle > nitrogen_circulating:
        raise ClosureError(
            f"the protein recycle returns {nitrogen_via_recycle:.4f} kg N/sol, more than the "
            f"{nitrogen_circulating:.4f} kg N/sol Rev E section 7.3 says circulates. The two "
            "figures come from different Rev E sections and one of them is wrong; this is not "
            "a condition to clamp"
        )

    return MineralLedger(
        nitrogen=ElementRecovery(
            element="N",
            circulating_kg_per_sol=nitrogen_circulating,
            recycle_path_kg_per_sol=nitrogen_via_recycle,
            oxidation_path_recovered_kg_per_sol=(nitrogen_circulating - nitrogen_via_recycle)
            * recovery,
        ),
        phosphorus=oxidation_only("P", "mineral_circulating_phosphorus"),
        potassium=oxidation_only("K", "mineral_circulating_potassium"),
        sulfur=oxidation_only("S", "mineral_circulating_sulfur"),
    )
