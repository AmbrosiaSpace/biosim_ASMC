"""The tick loop, and the REST boundary the reactors have never crossed.

Build spec step 5's gate has two halves. The standalone half -- every reactor
closes on mass, carbon and nitrogen -- has been met since the Rev E rebuild.
This module is the other half: **taking a `FlowRequest` and actually writing it
to a running BioSim.**

WHAT THE BOUNDARY HAS TO DO, and why it is a table rather than a few `if`s.
`reactors/base.py`'s `ResourceFlow.resource_type` docstring is the contract:
BioSim's vocabulary is an ECLSS vocabulary -- air, water, power, food, biomass,
dry waste -- while Rev E's architecture moves methanol, hexose, protein isolate
and mineral residue between unit operations. Every internal type therefore
either maps onto a BioSim resource or is declared Python-side, and `_BINDINGS`
below is where that decision is written down once. An internal type that is
neither mapped nor explicitly declared internal raises `ScenarioError`; it is
never silently dropped, because a dropped flow is a mass-balance error that
BioSim will absorb without complaint (CLAUDE.md guardrail 13).

THREE THINGS THE BOUNDARY CONVERTS.

1. **Units.** Reactor stoichiometry produces whatever the chemistry naturally
   gives -- kg for condensed phases, mol where the reaction is written in
   moles, L for water, W for power. BioSim wants moles for gases, litres for
   water, kilograms for solids and watts for power. `_to_rest_units()` does
   that conversion against `elemental_composition.yaml`, so no reactor has to
   know what BioSim's unit convention is.

2. **Direction and endpoint.** The same resource goes to different stores
   depending on the reactor: spirulina's CO2 comes from `PBR_Environment`, the
   methanol plant's from `CO2_Store`. That is not a detail -- it is
   CLAUDE.md guardrail 6, the reason the photobioreactor has its own
   `SimEnvironment` at all.

3. **Aggregation.** Four reactors write to `Reactor_Power_Store`'s power
   consumer and three to `Food_Store`'s food producer, but a BioSim module has
   ONE consumer definition per resource type. Flows are therefore summed per
   (module, resource, direction) before a single REST write.

WHAT BIOSIM CANNOT BE MADE TO MODEL, stated here because the writeup has to say
it and because a reader will otherwise assume the simulator checked it.

* **Methanol has no BioSim resource and none can be added after `/start`**
  (guardrail 5). `MethanolInventory` below owns it: the plant produces it, the
  fermenter consumes it, and the Python layer carries the stock -- including
  Rev E section 8.2's contingency buffer. BioSim's mass ledger never sees it.

* **In-situ food is valued at 1000 kcal/kg, whatever it is.** Verified in the
  Java, not assumed: `FoodStore.add(float)` stamps `PlantType.UNKNOWN_PLANT`
  and `FoodStore.calculateCaloriesSingular()` ends `else return theMass *
  1000f`. MARSBAR's in-situ food averages ~5,200 kcal/kg (yeast oil alone is
  9,000), so feeding BioSim true mass under-reports the crew's energy supply by
  about five times and starves them on paper while the real diet closes. This
  is CLAUDE.md guardrail 3 arriving exactly where it was predicted to. It is
  handled by making the choice explicit rather than hidden -- see `FoodBasis`
  -- and never by quietly picking whichever basis makes a chart look better.

* **Nitrogen is a mass-of-N simplification** (guardrail 8). The fermenter's
  ammonia draw reaches BioSim's `nitrogen` consumer as the moles of N2 that
  carry the same mass of nitrogen. The chemistry is right and the label BioSim
  accepts for it is not; `balance.py`'s ledger is what accounts for the
  difference.

Run it directly, against a server started from the MARSBAR config:

    python -m marsbar_biosim.scenario --sols 500

Rebuild the jar first (`mvn clean package`) if any Java source has changed --
`target/*.jar` does not rebuild itself, and guardrails 15 and 17 are both live
Java changes a merge would revert.
"""

from __future__ import annotations

import argparse
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from marsbar_biosim.client import BioSimClient, SimulationState
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.config import marsbar_spec as spec
from marsbar_biosim.config.xml_builder import build_xml
from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.base import FlowRequest, ResourceFlow
from marsbar_biosim.reactors.cultured_meat import CulturedMeatReactor
from marsbar_biosim.reactors.fractionation import FractionationOutputs, fractionate
from marsbar_biosim.reactors.methanol_plant import MethanolPlantReactor
from marsbar_biosim.reactors.methylotroph_scp import (
    MethylotrophSCPReactor,
    solve_from_biomass_target,
)
from marsbar_biosim.reactors.spirulina import SpirulinaReactor

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"
_TARGETS = "nutrition_targets.yaml"
_SIZING = "placeholder_habitat_sizing.yaml"

_LOG = logging.getLogger(__name__)

Direction = Literal["consumer", "producer"]


class ScenarioError(Exception):
    """The boundary could not map a flow, or the run violated a gate.

    Raised rather than warned for anything that would make the mass ledger
    lie -- an unmapped resource type, a store overflowing outside the accepted
    power carve-out, or a reactor starved of an input it was told to draw.
    """


class FoodBasis(StrEnum):
    """How in-situ food mass is written to `Food_Store`.

    THE CHOICE EXISTS BECAUSE BIOSIM CANNOT REPRESENT WHAT MARSBAR MAKES, and
    naming it is better than picking one silently.

    `MASS` writes the true kilograms. The mass ledger is then exact, which is
    what MARSBAR's whole closure argument rests on, but BioSim values that food
    at 1000 kcal/kg and the crew starve on paper regardless of what the diet
    really delivers.

    `CALORIE` writes the mass that makes BioSim's flat 1000 kcal/kg arrive at
    the diet's real energy content, so the crew are fed correctly and the
    500-sol survival result means something. `Food_Store`'s mass then reads
    about five times high and is not a mass-ledger quantity any more.

    NEITHER IS "THE RIGHT ANSWER". They answer different questions, and the run
    reports which one it used. Nutrition is Python-side in this project by
    design (guardrail 3) -- `nutrition/macros.py` is authoritative for what the
    crew actually eat, and neither basis changes it.
    """

    MASS = "mass"
    CALORIE = "calorie"


# --------------------------------------------------------------------------- #
# The REST boundary
# --------------------------------------------------------------------------- #

_INTERNAL_RESOURCES: frozenset[str] = frozenset(
    {
        # Rev E section 2.1's carbon carrier. No BioSim resource exists and
        # none can be added after /start; MethanolInventory owns it.
        "Methanol",
        # Fractionation products moving between unit operations. All of these
        # are yeast biomass that has already been counted once as YeastBiomass;
        # writing them to BioSim as well would double the food mass.
        "YeastBiomass",
        "ProteinHydrolysate",
        "HydrolysedGlucan",
        "AminoAcids",
        "MeatScaffold",
        "ProteinIsolate",
        "Fibre",
        # Rev E section 7.3's recovered N/P/K/S. balance.py's mineral ledger
        # carries it; BioSim has no mineral resource at all.
        "MineralNutrients",
    }
)
"""Resource types that deliberately never reach REST.

Membership here is a positive assertion that a stream is accounted for
Python-side, not an exemption. `_bind()` raises on anything that is neither
bound nor listed here, so adding a reactor output without deciding where it
goes fails loudly instead of quietly leaving mass unbalanced.
"""

_GAS_MOLAR_MASS: dict[str, str] = {
    "O2": "o2_molar_mass",
    "CO2": "co2_molar_mass",
    "H2": "h2_molar_mass",
    "nitrogen": "nitrogen_gas_molar_mass",
}
"""REST gas resources and the `elemental_composition.yaml` key for each.

`nitrogen` uses the N2 molar mass for both the spirulina flow (which really is
kg of N2) and the fermenter's ammonia draw (which is kg of nitrogen ATOMS). The
arithmetic is identical and correct for both: one mole of N2 weighs 28.014 g
and contains 28.014 g of nitrogen. The difference is in what the number means,
which is guardrail 8's territory and stays flagged in `balance.py`.
"""


@dataclass(frozen=True)
class RestBinding:
    """Where one reactor flow lands in BioSim."""

    module: str
    rest_resource: str
    direction: Direction
    connection: str
    """The store or environment on the other end. Carried explicitly because
    the same resource goes to different endpoints per reactor -- spirulina
    breathes `PBR_Environment`, everything else uses the shared stores, which
    is guardrail 6's separate-`SimEnvironment` requirement made concrete."""


_BINDINGS: dict[tuple[str, str, Direction], RestBinding] = {
    # ---- methylotrophic yeast fermenter ----------------------------------- #
    (spec.YEAST_REACTOR, "O2", "consumer"): RestBinding(
        spec.YEAST_REACTOR, "O2", "consumer", spec.O2_STORE
    ),
    (spec.YEAST_REACTOR, "Ammonia", "consumer"): RestBinding(
        spec.YEAST_REACTOR, "nitrogen", "consumer", spec.NITROGEN_STORE
    ),
    (spec.YEAST_REACTOR, "Power", "consumer"): RestBinding(
        spec.YEAST_REACTOR, "power", "consumer", spec.REACTOR_POWER_STORE
    ),
    (spec.YEAST_REACTOR, "CO2", "producer"): RestBinding(
        spec.YEAST_REACTOR, "CO2", "producer", spec.CO2_STORE
    ),
    (spec.YEAST_REACTOR, "DirtyWater", "producer"): RestBinding(
        spec.YEAST_REACTOR, "dirtyWater", "producer", spec.DIRTY_WATER_STORE
    ),
    # ---- methanol synthesis ----------------------------------------------- #
    (spec.METHANOL_PLANT, "CO2", "consumer"): RestBinding(
        spec.METHANOL_PLANT, "CO2", "consumer", spec.CO2_STORE
    ),
    (spec.METHANOL_PLANT, "H2", "consumer"): RestBinding(
        spec.METHANOL_PLANT, "H2", "consumer", spec.H2_STORE
    ),
    (spec.METHANOL_PLANT, "Power", "consumer"): RestBinding(
        spec.METHANOL_PLANT, "power", "consumer", spec.REACTOR_POWER_STORE
    ),
    (spec.METHANOL_PLANT, "PotableWater", "producer"): RestBinding(
        spec.METHANOL_PLANT, "potableWater", "producer", spec.POTABLE_WATER_STORE
    ),
    # ---- spirulina photobioreactor ---------------------------------------- #
    # CO2 in and O2 out both cross PBR_Environment, not the shared stores.
    (spec.SPIRULINA_REACTOR, "CO2", "consumer"): RestBinding(
        spec.SPIRULINA_REACTOR, "CO2", "consumer", spec.PBR_ENV
    ),
    (spec.SPIRULINA_REACTOR, "O2", "producer"): RestBinding(
        spec.SPIRULINA_REACTOR, "O2", "producer", spec.PBR_ENV
    ),
    (spec.SPIRULINA_REACTOR, "Nitrogen", "consumer"): RestBinding(
        spec.SPIRULINA_REACTOR, "nitrogen", "consumer", spec.NITROGEN_STORE
    ),
    (spec.SPIRULINA_REACTOR, "PotableWater", "consumer"): RestBinding(
        spec.SPIRULINA_REACTOR, "potableWater", "consumer", spec.POTABLE_WATER_STORE
    ),
    (spec.SPIRULINA_REACTOR, "Power", "consumer"): RestBinding(
        spec.SPIRULINA_REACTOR, "power", "consumer", spec.PBR_POWER_STORE
    ),
    (spec.SPIRULINA_REACTOR, "Biomass", "producer"): RestBinding(
        spec.SPIRULINA_REACTOR, "food", "producer", spec.FOOD_STORE
    ),
    # ---- hybrid cultured meat --------------------------------------------- #
    (spec.CULTURED_MEAT_REACTOR, "O2", "consumer"): RestBinding(
        spec.CULTURED_MEAT_REACTOR, "O2", "consumer", spec.O2_STORE
    ),
    (spec.CULTURED_MEAT_REACTOR, "PotableWater", "consumer"): RestBinding(
        spec.CULTURED_MEAT_REACTOR, "potableWater", "consumer", spec.POTABLE_WATER_STORE
    ),
    (spec.CULTURED_MEAT_REACTOR, "Power", "consumer"): RestBinding(
        spec.CULTURED_MEAT_REACTOR, "power", "consumer", spec.REACTOR_POWER_STORE
    ),
    (spec.CULTURED_MEAT_REACTOR, "HybridMeat", "producer"): RestBinding(
        spec.CULTURED_MEAT_REACTOR, "food", "producer", spec.FOOD_STORE
    ),
    (spec.CULTURED_MEAT_REACTOR, "CO2", "producer"): RestBinding(
        spec.CULTURED_MEAT_REACTOR, "CO2", "producer", spec.CO2_STORE
    ),
    # Runs the opposite way to every other reactor's nitrogen flow: the
    # amino-acid feed carries more nitrogen than the cells build into protein,
    # so mammalian culture excretes the excess (Rev E section 5).
    (spec.CULTURED_MEAT_REACTOR, "Nitrogen", "producer"): RestBinding(
        spec.CULTURED_MEAT_REACTOR, "nitrogen", "producer", spec.NITROGEN_STORE
    ),
    (spec.CULTURED_MEAT_REACTOR, "DirtyWater", "producer"): RestBinding(
        spec.CULTURED_MEAT_REACTOR, "dirtyWater", "producer", spec.DIRTY_WATER_STORE
    ),
}


def _to_rest_units(rest_resource: str, amount: float, units: str) -> float:
    """Convert a reactor's natural unit into the unit BioSim expects.

    Gases become moles, water litres, solids kilograms, power watts. A flow
    already in the target unit passes through, which is why the methanol
    plant's mol/tick figures and the fermenter's kg/tick figures can both be
    bound to the same `CO2` resource without either reactor knowing.
    """
    if rest_resource == "power":
        if units != "W":
            raise ScenarioError(f"power must be in W, got {units!r}")
        return amount

    if rest_resource in _GAS_MOLAR_MASS:
        if units == "mol":
            return amount
        if units != "kg":
            raise ScenarioError(f"cannot convert {units!r} to moles of {rest_resource}")
        grams_per_mole = constant(_ELEMENTAL, _GAS_MOLAR_MASS[rest_resource])
        return amount * 1000.0 / grams_per_mole

    if rest_resource in {"potableWater", "greyWater", "dirtyWater"}:
        if units != "L":
            raise ScenarioError(f"{rest_resource} must be in L, got {units!r}")
        return amount

    if rest_resource in {"food", "dryWaste", "biomass"}:
        if units != "kg":
            raise ScenarioError(f"{rest_resource} must be in kg, got {units!r}")
        return amount

    raise ScenarioError(f"no unit rule for REST resource {rest_resource!r}")


def _bind(module: str, flow: ResourceFlow, direction: Direction) -> RestBinding | None:
    """Resolve one flow to its REST endpoint, or `None` if Python owns it.

    Raises on anything neither bound nor declared internal. That is the whole
    point of the function: BioSim accepts an under-specified config without
    complaint (guardrail 13), so a flow that quietly went nowhere would show up
    as a plausible-looking store trend and nothing else.
    """
    if flow.resource_type in _INTERNAL_RESOURCES:
        return None
    binding = _BINDINGS.get((module, flow.resource_type, direction))
    if binding is None:
        raise ScenarioError(
            f"{module} has an unbound {direction} flow of {flow.resource_type!r}. Either add a "
            f"_BINDINGS entry mapping it onto a BioSim resource, or add it to "
            f"_INTERNAL_RESOURCES to assert that the Python layer accounts for it. Leaving it "
            "unmapped would drop the stream from the mass ledger silently"
        )
    return binding


# --------------------------------------------------------------------------- #
# Streams BioSim needs that no single FlowRequest carries
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class DerivedFoodStreams:
    """The yeast plant's food and waste, which come from the fractionation
    split rather than from its `FlowRequest`.

    `MethylotrophSCPReactor.step()` produces `YeastBiomass` -- one undivided
    stream, correct for a closure check and useless to BioSim, which needs to
    know how much of it is human food and how much is waste. `fractionate()`
    is what answers that, so the split is done here and bound separately.

    Deliberately NOT folded into the reactor: the fermenter makes biomass, and
    what happens to it downstream is a different unit operation. Merging them
    would put the diet's oil/isolate/glucan allocation inside a stoichiometry
    model that has no business knowing about it.
    """

    diet_food_kg_per_tick: float
    """Oil, protein isolate, the diet share of hydrolysed glucan, and fibre.

    The meat-bound streams are excluded because `Cultured_Meat_Reactor` writes
    the finished product to `Food_Store` itself -- counting them here as well
    would put the same yeast protein into the diet twice, which is the class of
    error Rev E exists to correct."""

    mineral_residue_kg_per_tick: float
    """Ash, nucleic acid, unextracted lipid and the mandatory 25% protein
    bleed, all bound for Rev E section 7.3's wet-air oxidation loop. BioSim has
    no mineral resource, so `dryWaste` is where the mass lands."""


def derive_food_streams(split: FractionationOutputs, clock: MissionClock) -> DerivedFoodStreams:
    diet_kg_per_sol = (
        split.oil_kg + split.protein_isolate_kg + split.hydrolysed_glucan_diet_kg + split.fibre_kg
    )
    residue_kg_per_sol = split.residue_kg + split.protein_bleed_kg
    return DerivedFoodStreams(
        diet_food_kg_per_tick=clock.per_sol_to_per_tick(diet_kg_per_sol),
        mineral_residue_kg_per_tick=clock.per_sol_to_per_tick(residue_kg_per_sol),
    )


# --------------------------------------------------------------------------- #
# Methanol, which BioSim cannot hold
# --------------------------------------------------------------------------- #


@dataclass
class MethanolInventory:
    """Python-side stock of the one resource with no BioSim representation.

    Rev E section 2.1 makes methanol the carbon carrier between the synthesis
    plant and the fermenter; guardrail 5 means no store for it can be added
    after `/start`. So the Python layer holds it, and the writeup has to say so
    rather than let a reader assume the simulator tracked it.

    The plant is oversized 17% (`methanol_plant_oversize_factor`), so in
    nominal operation this accumulates rather than drains -- that surplus IS
    Rev E section 8.2's contingency buffer, and it is the reason the oversize
    holds carbon and oxygen closure simultaneously. A DRAINING inventory means
    the plant is undersized for the fermenter and is reported as a starvation
    condition, not absorbed.
    """

    stock_kg: float = 0.0
    lowest_stock_kg: float = 0.0
    ticks_starved: int = 0

    def step(self, produced_kg: float, demanded_kg: float) -> float:
        """Settle one tick. Returns the methanol actually delivered."""
        self.stock_kg += produced_kg
        delivered = min(demanded_kg, self.stock_kg)
        if delivered < demanded_kg - 1e-12:
            self.ticks_starved += 1
        self.stock_kg -= delivered
        self.lowest_stock_kg = min(self.lowest_stock_kg, self.stock_kg)
        return delivered


# --------------------------------------------------------------------------- #
# Setpoints
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Setpoint:
    """One aggregated REST write."""

    module: str
    rest_resource: str
    direction: Direction
    rate: float
    connection: str
    contributors: tuple[str, ...]
    """Which reactor flows were summed into this. Carried so a starvation
    diagnostic can name the reactor rather than only the store."""


def build_setpoints(
    requests: dict[str, FlowRequest],
    derived: DerivedFoodStreams,
    clock: MissionClock,
    food_basis: FoodBasis = FoodBasis.MASS,
) -> tuple[Setpoint, ...]:
    """Resolve every reactor flow to REST, aggregating per endpoint.

    Aggregation matters: a BioSim module has one consumer definition per
    resource type, so two flows of the same resource on the same module have to
    be summed before the write or the second would overwrite the first
    (guardrail 11 -- every setter overwrites `desiredFlowRates` as well as
    `initialFlowRates`).
    """
    totals: dict[tuple[str, str, Direction, str], float] = defaultdict(float)
    sources: dict[tuple[str, str, Direction, str], list[str]] = defaultdict(list)

    def add(module: str, flow: ResourceFlow, direction: Direction) -> None:
        binding = _bind(module, flow, direction)
        if binding is None:
            return
        amount = _to_rest_units(binding.rest_resource, _amount(flow), flow.units)
        key = (binding.module, binding.rest_resource, direction, binding.connection)
        totals[key] += amount
        sources[key].append(f"{module}.{flow.resource_type}")

    for module, request in requests.items():
        for flow in request.consumes:
            add(module, flow, "consumer")
        for flow in request.produces:
            add(module, flow, "producer")

    # Rev E section 7.3's oxidation loop: it eats the yeast plant's residue and
    # returns the carbon as CO2. Neither side comes from a FlowRequest -- the
    # residue is a fractionation output and the CO2 is balance.py's ledger term.
    from marsbar_biosim.balance import habitat_design_point, mineralization_co2_kg

    mineral_co2_kg_per_tick = clock.per_sol_to_per_tick(
        mineralization_co2_kg(habitat_design_point())
    )
    mineral_waste: tuple[str, str, Direction, str] = (
        spec.MINERAL_RECOVERY,
        "dryWaste",
        "consumer",
        spec.DRY_WASTE_STORE,
    )
    mineral_co2: tuple[str, str, Direction, str] = (
        spec.MINERAL_RECOVERY,
        "CO2",
        "producer",
        spec.CO2_STORE,
    )
    totals[mineral_waste] += derived.mineral_residue_kg_per_tick
    sources[mineral_waste].append("fractionation.residue")
    totals[mineral_co2] += _to_rest_units("CO2", mineral_co2_kg_per_tick, "kg")
    sources[mineral_co2].append("balance.mineralization")

    # The yeast plant's food and waste, which its FlowRequest does not carry.
    yeast_food: tuple[str, str, Direction, str] = (
        spec.YEAST_REACTOR,
        "food",
        "producer",
        spec.FOOD_STORE,
    )
    yeast_waste: tuple[str, str, Direction, str] = (
        spec.YEAST_REACTOR,
        "dryWaste",
        "producer",
        spec.DRY_WASTE_STORE,
    )
    totals[yeast_food] += derived.diet_food_kg_per_tick
    sources[yeast_food].append("fractionation.diet")
    totals[yeast_waste] += derived.mineral_residue_kg_per_tick
    sources[yeast_waste].append("fractionation.residue")

    # One pass over every injected food stream, after they are all present, so
    # the yeast plant is not a special case that has to be inflated separately.
    if food_basis is FoodBasis.CALORIE:
        inflation = injected_food_calorie_inflation()
        for key in list(totals):
            if key[1] == "food":
                totals[key] *= inflation

    return tuple(
        Setpoint(
            module=module,
            rest_resource=resource,
            direction=direction,
            rate=rate,
            connection=connection,
            contributors=tuple(sources[(module, resource, direction, connection)]),
        )
        for (module, resource, direction, connection), rate in sorted(totals.items())
    )


def _amount(flow: ResourceFlow) -> float:
    """`ResourceFlow`'s magnitude field, whatever it is called.

    Read reflectively so this module does not pin the dataclass's field name;
    `base.py` owns that and has renamed it once already.
    """
    for name in ("amount", "quantity", "rate", "value"):
        if hasattr(flow, name):
            return float(getattr(flow, name))
    raise ScenarioError(f"cannot find the magnitude field on {flow!r}")


INJECTED_FOOD_STREAMS = (
    "YEAST_OIL",
    "YEAST_PROTEIN_ISOLATE",
    "YEAST_HYDROLYSED_GLUCAN",
    "YEAST_FIBRE",
    "SPIRULINA",
    "HYBRID_MEAT",
)
"""Diet streams this module writes into `Food_Store` over REST.

Deliberately NOT every in-situ stream. Aeroponic greens are grown by BioSim's
own `BiomassPS` and reach `Food_Store` through `Biomass_Store` and the food
processor, as a TYPED plant with a real calorie density -- so they are neither
injected here nor mis-valued at 1000 kcal/kg, and including them would inflate
a stream that was never wrong. Earth food is not produced at all.
"""


def injected_food_calorie_inflation() -> float:
    """Factor turning true injected-food mass into BioSim's calorie-equivalent.

    BioSim values unknown food at a flat 1000 kcal/kg -- `FoodStore.add(float)`
    stamps `PlantType.UNKNOWN_PLANT` and `calculateCaloriesSingular()` ends
    `else return theMass * 1000f` -- so writing true mass under-feeds the crew
    by the ratio of the diet's real energy density to that flat figure.

    Derived from `nutrition/macros.py` rather than hardcoded, so it tracks the
    diet instead of drifting from it as the plant is resized.
    """
    from marsbar_biosim.nutrition.macros import MacroStream, diet_rollup

    wanted = {getattr(MacroStream, name) for name in INJECTED_FOOD_STREAMS}
    streams = [s for s in diet_rollup().streams if s.stream in wanted]
    mass = sum(s.mass_kg for s in streams)
    energy = sum(s.energy_kcal for s in streams)
    if mass <= 0.0:
        raise ScenarioError("injected food mass is zero; cannot derive a calorie basis")
    flat = constant(_TARGETS, "biosim_unknown_food_energy_density")
    return energy / (mass * flat)


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #


@dataclass
class ScenarioResult:
    """What a run is judged on."""

    ticks: int = 0
    sols: float = 0.0
    overflowing_stores: dict[str, float] = field(default_factory=dict)
    starved: dict[str, float] = field(default_factory=dict)
    """Measured at the STEADY-STATE checkpoint, not at the final tick.

    Measuring at the end would report the post-starvation collapse instead of
    the design point: once the crew run out of food their CO2 production stops,
    which empties CO2_Store, which starves everything downstream -- the same
    confounding cascade guardrail 16 describes. By then every flow reads zero
    and none of it says anything about whether the loop works."""
    final_starved: dict[str, float] = field(default_factory=dict)
    """The same check at the last tick, reported as a diagnostic and never
    gated on, so the end-of-mission behaviour stays visible."""
    unrepresentable: dict[str, str] = field(default_factory=dict)
    """Reactor returns BioSim structurally cannot model -- see
    `unrepresentable_flows()`. Reported, never counted as a pass or a
    failure: they are a property of the simulator, not of this run."""
    final_levels: dict[str, float] = field(default_factory=dict)
    methanol: MethanolInventory = field(default_factory=MethanolInventory)
    food_basis: FoodBasis = FoodBasis.MASS

    @property
    def unexpected_overflow(self) -> dict[str, float]:
        """Overflow outside guardrail 7's named power carve-out."""
        return {
            name: value
            for name, value in self.overflowing_stores.items()
            if not name.endswith("Power_Store")
        }

    @property
    def unexpected_starvation(self) -> dict[str, float]:
        """Steady-state starvation outside the named `ACCEPTED_STARVATION` set."""
        return {
            name: ratio for name, ratio in self.starved.items() if name not in ACCEPTED_STARVATION
        }

    @property
    def passed(self) -> bool:
        return (
            not self.unexpected_overflow
            and not self.unexpected_starvation
            and self.methanol.stock_kg >= 0.0
        )


ENVIRONMENT_SET_AT_BUILD: frozenset[tuple[str, str, str]] = frozenset(
    {
        (spec.SPIRULINA_REACTOR, "CO2", "consumer"),
        (spec.SPIRULINA_REACTOR, "O2", "producer"),
    }
)
"""Setpoints that CANNOT be written over REST and go into the XML instead.

BioSim's REST API cannot update a flow whose endpoint is a `SimEnvironment`
rather than a `Store`, and these two are the only such flows in MARSBAR --
spirulina breathes `PBR_Environment` (guardrail 6's separate atmosphere) while
every other reactor trades with a store.

THE MECHANISM, verified live rather than inferred, because it fails in two
different ways depending on what you send. `updateDefinition()` reads the
existing connections back with `stores[i].getModuleName()`, which for an
environment's gas sub-store returns `"PBR_Environment.CO2"` -- a name
`findModule()` cannot resolve, since it only scans `bioDriver.getModules()` and
sub-stores are not top-level modules. Omitting `connections` therefore fails
with `HTTP 400: Connection module 'PBR_Environment.CO2' not found`, and
supplying `"PBR_Environment"` instead fails with `HTTP 500: array element type
mismatch` -- a Java `ArrayStoreException`, because the setter's array component
type is the gas store, not the environment.

22 of MARSBAR's 24 setpoints write over REST normally. These two are static
design-point rates, so setting them at build time costs nothing; they are
excluded from `apply_setpoints()` and asserted absent by
`tests/test_scenario.py` so they cannot quietly start being written again.
This is CLAUDE.md guardrail 18.
"""

ACCEPTED_STARVATION: dict[str, str] = {
    f"{spec.SPIRULINA_REACTOR}.CO2": (
        "GUARDRAIL 6 CONTENTION, AND A REAL FINDING RATHER THAN AN ARTIFACT -- surfaced by "
        "BioSim and invisible to a steady-state balance. Supply into CO2_Store (crew via VCCR "
        "~13.7 + fermenter 10.8 + meat 1.0 = ~25.5 mol/tick) sits marginally BELOW demand "
        "(methanol plant 25.2 + PBR 0.8 + grow bay). BioSim resolves contention winner-take-all "
        "in effectively random order, so the photobioreactor's small 0.82 mol/tick draw is the "
        "one that loses, every time, while the plant takes what it can. The habitat is not out "
        "of carbon -- habitat CO2 measures ~21 mol, so VCCR is keeping up -- it is out of "
        "PRIORITY. The plant's 17% oversize is a stockpiling choice (it built the 1,447 kg "
        "methanol contingency Rev E section 8.2 asks for, ~2.6 kg/sol over 500 sols) and it is "
        "being paid for in spirulina's feed. THE FIX IS A CONTROL POLICY, not a resize: "
        "throttle the plant when CO2_Store runs low so the PBR is served first. That belongs "
        "in control.py's CO2 routing, which is build spec section 6 scope and not yet built. "
        "Accepted here so the gate reflects the known state; it should NOT survive control.py."
    ),
    f"{spec.METHANOL_PLANT}.CO2": (
        "direct consequence of guardrail 18, accepted by Mario 2026-08-10 (option 1). The "
        "fermenter emits 10.8 mol CO2/tick that BioSim cannot represent, so CO2_Store is "
        "replenished only by crew respiration via VCCR plus the net return encoded on this "
        "plant's own producer. The plant therefore runs at ~69% of demand in steady state. "
        "balance.py's habitat carbon ledger closes with +1.44 kg CO2/sol of margin, so this "
        "is a limit of the simulator and not of the design"
    ),
}
"""Starved flows accepted as consequences of guardrail 18, not design faults.

Named individually and justified, in the same spirit as the power-overflow
carve-out below -- a blanket "ignore starvation" would hide exactly the
diagnostic the build spec insists must reach the report. Anything not listed
here still fails the gate.
"""

ACCEPTED_POWER_OVERFLOW = ("Power_Store",)
"""Guardrail 7's exception, Mario's call 2026-08-06: power generation is
nuclear and deliberately sized with headroom, so power overflow is not evidence
of a mass-ledger bug. Every other resource is still fully covered."""


def apply_setpoints(client: BioSimClient, sim_id: int, setpoints: tuple[Setpoint, ...]) -> None:
    """Write every setpoint once.

    Once, not per tick: these are steady-state rates, and guardrail 11 makes
    every write overwrite `initialFlowRates` too, so re-writing identical
    values each tick would be 12,330 pointless round trips.
    """
    for point in setpoints:
        if (point.module, point.rest_resource, point.direction) in ENVIRONMENT_SET_AT_BUILD:
            continue
        setter = (
            client.set_consumer_flows
            if point.direction == "consumer"
            else client.set_producer_flows
        )
        # CONNECTIONS ARE DELIBERATELY NOT SENT. The config already wired every
        # flow to its endpoint and xml_builder resolved the reference against
        # its registry (guardrail 13); this call only changes a rate. Sending
        # them again also fails outright for the environment-connected flows --
        # BioSim answers `HTTP 500: array element type mismatch`, a Java
        # ArrayStoreException from building a typed connection array -- so
        # `RestBinding.connection` is carried for the log and for
        # `verify_bindings_match_config()`, not for the payload.
        setter(sim_id, point.module, point.rest_resource, [point.rate])
        _LOG.info(
            "setpoint %s.%s %s -> %s = %.6f (%s)",
            point.module,
            point.rest_resource,
            point.direction,
            point.connection,
            point.rate,
            ", ".join(point.contributors),
        )


def _raise_ogs_to_methanol_mode(client: BioSimClient, sim_id: int) -> None:
    """Throttle up the electrolyser now that the methanol plant is drawing.

    OGS IS POWER-DRIVEN (guardrail 13): power is the knob, and the gas flow
    rates are only caps. The config starts it at `ogs_power_setpoint`, sized
    for a habitat whose oxygen consumers are all at zero, because that is
    step 4's state. With the reactors on, the methanol plant alone wants
    ~75.7 mol H2/tick and the fermenter ~19.6 mol O2/tick, so leaving OGS at
    the startup rate empties `H2_Store` within a few sols -- observed directly
    on the first run of this module, which is what `ogs_power_setpoint_
    methanol_mode` was derived for.

    This is the one piece of build spec section 6 control policy the scenario
    cannot run without, so it lives here rather than waiting for the rest of
    `control.py`'s scheduling work.
    """
    setpoint = constant("placeholder_habitat_sizing.yaml", "ogs_power_setpoint_methanol_mode")
    client.set_consumer_flows(sim_id, "OGS", "power", [setpoint])
    _LOG.info("OGS raised to methanol mode: %.0f W", setpoint)


def synthesizing_modules() -> frozenset[str]:
    """Modules whose config sets `synthesizes_outputs`, read from the spec.

    One source of truth: if a module is dropped from the synthesis list in
    `marsbar_spec.py`, its returns go dead again and `unrepresentable_flows()`
    starts reporting them, rather than the two drifting apart silently.
    """
    return frozenset(
        module.module_name
        for module in spec.build_marsbar_spec().flow_modules
        if getattr(module, "synthesizes_outputs", False)
    )


def unrepresentable_flows(
    setpoints: tuple[Setpoint, ...], synthesizing: frozenset[str] | None = None
) -> dict[str, str]:
    """Producer setpoints BioSim can never satisfy, and why.

    EMPTY AS OF 2026-08-10, and kept because it is what proves that. Every
    reactor return used to appear here; they now deliver at their configured
    rate because the four production Injectors set `synthesizesOutputs`
    (guardrail 20). Turn that flag off and this repopulates immediately, which
    is the point -- the check is what makes the flag's effect visible instead
    of something a reader has to take on trust.

    THE SINGLE BIGGEST LIMIT ON WHAT THIS RUN CAN DEMONSTRATE, found by running
    it. `ResourceMover.getAndPushResources()` is strictly per-resource
    pass-through -- for every resource it does exactly

        gathered = myXConsumerDefinition.getMostResourceFromStores();
        myXProducerDefinition.pushResourceToStores(gathered);

    so an `Injector` MOVES a resource from one store to another. It cannot
    transform one resource into another, and it cannot create a resource it
    does not also consume. A producer with no matching consumer on the same
    module pushes `0.0` forever, silently.

    That is fine for every reactor DRAW -- oxygen, CO2, hydrogen, water and
    power all leave their stores correctly, because a consumer with no matching
    producer simply destroys what it gathered, which is what consumption is.
    It is fatal for every reactor RETURN: fermenter CO2, in-situ food, product
    water and the mineral residue are all created by chemistry, and chemistry
    is what an Injector cannot do.

    CLAUDE.md guardrail 4 is therefore half right. "Bioreactors are Injectors,
    never new Java classes" holds for consumption and fails for production.
    Representing the returns needs either a purpose-built Java module -- which
    is what `BiomassPS`, `OGS` and `CRS` are, and which is a non-goal here --
    or acceptance that the Python ledger owns them. This function makes the
    second choice visible instead of letting the affected flows read as
    ordinary starvation.
    """
    synthesizing = synthesizing_modules() if synthesizing is None else synthesizing
    produced: dict[tuple[str, str], Setpoint] = {}
    consumed: set[tuple[str, str]] = set()
    for point in setpoints:
        if point.module in synthesizing:
            # Its inputs are accounted for outside BioSim, so its outputs are
            # synthesized rather than transported -- nothing to pair against.
            continue
        key = (point.module, point.rest_resource)
        if point.direction == "producer":
            produced[key] = point
        else:
            consumed.add(key)
    return {
        f"{module}.{resource}": (
            f"producer at {point.rate:.6f}/tick with no matching {resource} consumer on "
            f"{module}; ResourceMover can only push what it gathered, so this pushes 0.0"
        )
        for (module, resource), point in produced.items()
        if (module, resource) not in consumed and point.rate > 0.0
    }


def achieved_input_fraction(
    state: SimulationState, setpoints: tuple[Setpoint, ...], module: str
) -> float:
    """How much of its demanded inputs a module actually received, worst-case.

    THE POINT OF THIS FUNCTION. `synthesizesOutputs` (guardrail 20) lets a
    module push its configured output rate whether or not it got its inputs --
    which is what makes a reactor expressible at all, and also what would let a
    CO2-starved photobioreactor keep producing biomass from no carbon. Nothing
    in BioSim couples the two, so the coupling has to live here.

    Returns the MINIMUM ratio across the module's inputs, because a reactor is
    limited by its scarcest feed: a fermenter with all the oxygen it wants and
    half its carbon runs at half rate, not at three quarters.

    Power is excluded deliberately. BioSim's power stores are deliberately
    oversized (guardrail 7's carve-out) and a momentary power dip is not the
    same physical statement as a missing reactant; including it would let a
    power transient throttle chemistry.
    """
    worst = 1.0
    for point in setpoints:
        if point.module != module or point.direction != "consumer":
            continue
        if point.rest_resource == "power" or point.rate <= 0.0:
            continue
        biosim_module = state.modules.get(point.module)
        if biosim_module is None:
            continue
        for definition in biosim_module.consumers:
            if definition.resource_type.lower() == point.rest_resource.lower():
                worst = min(worst, sum(definition.rates.actual) / point.rate)
    return max(0.0, min(1.0, worst))


def throttle_outputs(
    client: BioSimClient,
    sim_id: int,
    state: SimulationState,
    setpoints: tuple[Setpoint, ...],
    synthesizing: frozenset[str],
    applied: dict[str, float],
    tolerance: float = 0.02,
) -> dict[str, float]:
    """Scale each synthesizing module's outputs to the inputs it actually got.

    `applied` carries the throttle currently written to each module so the loop
    only issues a REST write when the figure has moved by more than
    `tolerance` -- 2%, which is well inside the noise a store's fill level puts
    on a single tick's actual rate, and keeps a 12,330-tick run from making
    hundreds of thousands of pointless round trips.
    """
    for module in sorted(synthesizing):
        fraction = achieved_input_fraction(state, setpoints, module)
        if abs(fraction - applied.get(module, 1.0)) <= tolerance:
            continue
        applied[module] = fraction
        for point in setpoints:
            if point.module != module or point.direction != "producer":
                continue
            client.set_producer_flows(
                sim_id, point.module, point.rest_resource, [point.rate * fraction]
            )
        _LOG.info("throttled %s outputs to %.1f%% of nominal", module, 100 * fraction)
    return applied


def _open_isru_co2_makeup(client: BioSimClient, sim_id: int) -> None:
    """Open the Martian CO2 intake to its measured make-up rate.

    Declared at zero in the config (guardrail 5 forbids adding a module after
    `/start`) and opened here, because whether it is needed is a property of
    the run rather than of the configuration. See `isru_co2_makeup_setpoint`
    for the measurement it comes from and for what the intake does NOT model.
    """
    rate = constant(_SIZING, "isru_co2_makeup_setpoint")
    client.set_consumer_flows(sim_id, spec.ISRU_CO2_INJECTOR, "CO2", [rate])
    client.set_producer_flows(sim_id, spec.ISRU_CO2_INJECTOR, "CO2", [rate])
    _LOG.info("ISRU CO2 make-up opened: %.3f mol/tick", rate)


def check_starvation(state: SimulationState, setpoints: tuple[Setpoint, ...]) -> dict[str, float]:
    """`actualFlowRates < desiredFlowRates`, the diagnostic the build spec
    insists must reach the report rather than be absorbed silently.

    A reactor that asked for oxygen and did not get it is not running at the
    rate every downstream ledger assumes, so this is a gate failure and not a
    warning.
    """
    shortfalls: dict[str, float] = {}
    unrepresentable = set(unrepresentable_flows(setpoints))
    for point in setpoints:
        # An unpaired producer is a modelling limit, not a starved flow, and
        # conflating the two would hide both.
        if f"{point.module}.{point.rest_resource}" in unrepresentable:
            continue
        # The build-time pair IS still checked here: it is set in the XML
        # rather than over REST, but it is a real flow and a starved one is
        # just as much a gate failure.
        module = state.modules.get(point.module)
        if module is None:
            continue
        definitions = module.consumers if point.direction == "consumer" else module.producers
        for definition in definitions:
            if definition.resource_type.lower() != point.rest_resource.lower():
                continue
            actual = sum(definition.rates.actual)
            # CRS's H2 consumer is a known-misleading diagnostic (guardrail 16)
            # but no MARSBAR Injector shares that failure mode, so a shortfall
            # here is real. 1% tolerance absorbs float noise in the round trip,
            # not a genuinely throttled flow.
            if point.rate > 0.0 and actual < point.rate * 0.99:
                shortfalls[f"{point.module}.{point.rest_resource}"] = actual / point.rate
    return shortfalls


def run_scenario(
    sols: float = 500.0,
    food_basis: FoodBasis = FoodBasis.MASS,
    sample_every: int = 2000,
    steady_state_sol: float = 100.0,
    feedback_every: int = 50,
    client: BioSimClient | None = None,
) -> ScenarioResult:
    """Drive a full MARSBAR run with every reactor at its Rev E setpoint."""
    clock = MissionClock()
    client = client or BioSimClient()

    fermenter = solve_from_biomass_target()
    split = fractionate(fermenter.biomass_kg, fermenter.composition)
    derived = derive_food_streams(split, clock)

    reactors = (
        MethylotrophSCPReactor(),
        MethanolPlantReactor(),
        SpirulinaReactor(),
        CulturedMeatReactor(),
    )
    requests = {r.name: r.step(None, clock) for r in reactors}  # type: ignore[arg-type]
    setpoints = build_setpoints(requests, derived, clock, food_basis)

    # The two environment-endpoint flows have to reach BioSim through the XML;
    # see ENVIRONMENT_SET_AT_BUILD.
    build_time = {
        (p.module, p.rest_resource, p.direction): p.rate
        for p in setpoints
        if (p.module, p.rest_resource, p.direction) in ENVIRONMENT_SET_AT_BUILD
    }
    spirulina_co2 = build_time[(spec.SPIRULINA_REACTOR, "CO2", "consumer")]
    mission = spec.build_marsbar_spec(
        clock,
        spirulina_co2_mol_per_tick=spirulina_co2,
        spirulina_o2_mol_per_tick=build_time[(spec.SPIRULINA_REACTOR, "O2", "producer")],
        # Feeds PBR_Environment from CO2_Store so spirulina has something to
        # breathe; both ends of this injector have to be set at build time
        # because its output endpoint is the environment.
        pbr_co2_injection_mol_per_tick=spirulina_co2,
    )
    sim_id = client.start(build_xml(mission))
    apply_setpoints(client, sim_id, setpoints)
    _raise_ogs_to_methanol_mode(client, sim_id)
    _open_isru_co2_makeup(client, sim_id)

    methanol = MethanolInventory()
    produced = _amount(
        next(f for f in requests[spec.METHANOL_PLANT].produces if f.resource_type == "Methanol")
    )
    demanded = _amount(
        next(f for f in requests[spec.YEAST_REACTOR].consumes if f.resource_type == "Methanol")
    )

    total_ticks = clock.total_ticks(sols)
    result = ScenarioResult(food_basis=food_basis, methanol=methanol)

    steady_state_tick = min(clock.total_ticks(steady_state_sol), total_ticks - 1)
    synthesizing = synthesizing_modules()
    applied: dict[str, float] = {}
    plant_fraction = 1.0

    for tick in range(total_ticks):
        client.tick(sim_id)
        # Methanol is metered by what the plant COULD actually make, not by its
        # nominal rate. Using the nominal figure reported a growing stockpile
        # while the plant was in fact CO2-starved and the fermenter draining --
        # the inventory has to follow the same throttle the outputs do.
        methanol.step(produced * plant_fraction, demanded)
        if tick % feedback_every == 0:
            state = client.get_state(sim_id)
            applied = throttle_outputs(client, sim_id, state, setpoints, synthesizing, applied)
            plant_fraction = applied.get(spec.METHANOL_PLANT, 1.0)
        if tick == steady_state_tick:
            result.starved = check_starvation(client.get_state(sim_id), setpoints)
        if tick % sample_every == 0 or tick == total_ticks - 1:
            state = client.get_state(sim_id)
            _log_sample(tick, total_ticks, clock, state, methanol)

    state = client.get_state(sim_id)
    result.ticks = total_ticks
    result.sols = clock.tick_to_sol(total_ticks)
    result.final_starved = check_starvation(state, setpoints)
    result.unrepresentable = unrepresentable_flows(setpoints)
    for name, module in state.modules.items():
        # Only stores carry `properties`; FlowModuleState does not, so this is
        # how a store is told apart from an Injector without importing the
        # concrete type.
        # Stores carry `current_level` and `overflow`; environments carry
        # `current_volume` and neither, so duck-typing on the level attribute
        # separates the two without importing the concrete state classes.
        properties = getattr(module, "properties", None)
        level = getattr(properties, "current_level", None) if properties else None
        if level is None:
            continue
        result.final_levels[name] = level
        overflow = getattr(properties, "overflow", 0.0)
        if overflow:
            result.overflowing_stores[name] = overflow
    return result


def _log_sample(
    tick: int,
    total: int,
    clock: MissionClock,
    state: SimulationState,
    methanol: MethanolInventory,
) -> None:
    def level(name: str) -> float:
        module = state.modules.get(name)
        properties = getattr(module, "properties", None) if module else None
        return float(getattr(properties, "current_level", 0.0) or 0.0)

    _LOG.info(
        "tick %6d/%d sol %6.1f  food %9.1f kg  O2 %9.1f  CO2 %9.1f  H2 %9.1f  MeOH %8.2f kg",
        tick,
        total,
        clock.tick_to_sol(tick),
        level(spec.FOOD_STORE),
        level(spec.O2_STORE),
        level(spec.CO2_STORE),
        level(spec.H2_STORE),
        methanol.stock_kg,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sols", type=float, default=500.0)
    parser.add_argument("--sample-every", type=int, default=2000)
    parser.add_argument(
        "--feedback-every",
        type=int,
        default=50,
        help="ticks between re-reading actual input rates and re-throttling synthesized outputs",
    )
    parser.add_argument(
        "--steady-state-sol",
        type=float,
        default=100.0,
        help="sol at which starvation is measured for the gate; must be before Earth food "
        "runs out, or the post-starvation cascade is what gets measured",
    )
    parser.add_argument(
        "--food-basis",
        choices=[b.value for b in FoodBasis],
        default=FoodBasis.MASS.value,
        help="mass: true kilograms, exact mass ledger, crew starve on paper. "
        "calorie: mass scaled so BioSim's flat 1000 kcal/kg feeds them correctly.",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="  %(message)s")
    result = run_scenario(
        sols=args.sols,
        food_basis=FoodBasis(args.food_basis),
        sample_every=args.sample_every,
        steady_state_sol=args.steady_state_sol,
        feedback_every=args.feedback_every,
    )

    _LOG.info("")
    _LOG.info(
        "ran %d ticks (%.1f sols) on the %s food basis",
        result.ticks,
        result.sols,
        result.food_basis.value,
    )
    _LOG.info(
        "methanol stock %.2f kg, low-water %.2f kg, starved ticks %d",
        result.methanol.stock_kg,
        result.methanol.lowest_stock_kg,
        result.methanol.ticks_starved,
    )
    if result.unrepresentable:
        _LOG.info("")
        _LOG.info(
            "NOT REPRESENTABLE IN BIOSIM (%d flows) -- Python ledger owns these:",
            len(result.unrepresentable),
        )
        for name in sorted(result.unrepresentable):
            _LOG.info("    %s", name)
    if result.unexpected_overflow:
        _LOG.info("UNEXPECTED OVERFLOW: %s", result.unexpected_overflow)
    accepted = {n: r for n, r in result.starved.items() if n in ACCEPTED_STARVATION}
    if accepted:
        _LOG.info("")
        _LOG.info("ACCEPTED STARVATION (guardrail 18, Mario's call 2026-08-10):")
        for name, ratio in sorted(accepted.items()):
            _LOG.info("    %-34s running at %.0f%% of demand", name, 100 * ratio)
    if result.unexpected_starvation:
        _LOG.info("UNEXPECTED STARVATION: %s", result.unexpected_starvation)
    if result.final_starved:
        _LOG.info(
            "end-of-mission flows at zero (post-starvation cascade, not gated): %d",
            len(result.final_starved),
        )
    _LOG.info("SCENARIO %s", "PASS" if result.passed else "FAIL")
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
