"""`Reactor` ABC and the `FlowRequest` a reactor's `step()` returns.

A `FlowRequest` is deliberately not yet a REST call -- `balance.py` checks
every one for mass/carbon/nitrogen closure before `scenario.py` (build spec
step 4's tick loop, not yet built) ever writes it to BioSim.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal

from marsbar_biosim.client import SimulationState
from marsbar_biosim.clock import MissionClock

Unit = Literal["kg", "mol", "L", "W"]
"""The units MARSBAR's reactors traffic in. `elemental_composition.yaml` and
`balance.py` key off the first three.

`"W"` is the odd one out and only ever appears on a `"Power"` flow.
`balance.check_closure()` drops those before converting anything, because
energy is not matter and does not belong in a mass/carbon/nitrogen ledger.
Power is still carried on the `FlowRequest` rather than passed separately
because BioSim's power ledger is what the submission's per-subsystem power
breakdown is generated from (build spec 7.8, which is scored), and a reactor
whose draw never reaches its Injector's `powerConsumer` is invisible there."""


@dataclass(frozen=True)
class Composition:
    """Carbon and nitrogen mass fractions supplied per-flow, for a resource
    whose composition is a *design parameter* rather than a fixed property.

    Exactly two resources need this, and both for the same reason: Rev E
    section 2.2 makes the methylotroph's lipid fraction a swept control knob,
    so `"YeastBiomass"` and the `"MineralResidue"` that carries its ash,
    nucleic acid and unextracted lipid both change composition as it moves.
    A static `elemental_composition.yaml` entry would not, and the mismatch
    would show up as a closure failure at one end of the sweep and as nothing
    at all at the other.

    `balance.py` requires this on those two resource types and rejects it on
    every other, so a flow cannot quietly override a sourced constant.
    """

    carbon_fraction: float
    nitrogen_fraction: float


@dataclass(frozen=True)
class ResourceFlow:
    """One resource, one per-tick rate, in the unit `balance.py` needs to
    convert it -- not necessarily the unit BioSim's REST API uses for that
    resource (gases are moles over REST; `units` here is whatever this
    reactor's stoichiometry naturally produces, and `balance.py` is where
    unit conversion actually happens before a closure check)."""

    resource_type: str
    """Normally matches `client.py`'s `resource_type` strings (e.g. "O2",
    "CO2", "DryWaste", "PotableWater", "GreyWater", "DirtyWater",
    "Nitrogen", "Power") -- the exact BioSim consumer/producer type name.

    MARSBAR-INTERNAL RESOURCE TYPES. BioSim's resource vocabulary is an ECLSS
    vocabulary: it has air, water, power, food, biomass and dry waste, and
    nothing between them. Rev E's architecture moves methanol, hexose, protein
    isolate and mineral residue between unit operations, none of which BioSim
    can name. Rather than proxy each onto the nearest BioSim resource -- which
    is what the superseded `dryWaste`-fed yeast reactor did, and what made its
    numbers uncheckable -- a reactor uses an internal `resource_type` string,
    and the REST boundary maps it to a BioSim consumer or producer.

    THIS DOCSTRING IS THE CONTRACT. `balance.py`'s `_RESOURCE_REGISTRY` is the
    enforcement: an unregistered type is a loud `UnknownResourceError`, never a
    silently skipped term in a closure sum.

    | internal type          | elemental basis            | REST boundary maps to |
    |------------------------|----------------------------|-----------------------|
    | `Biomass`              | generic CH1.8O0.5N0.2      | `food` producer       |
    | `YeastBiomass`         | per-flow `Composition`     | (fractionated first)  |
    | `Methanol`             | CH3OH                      | (internal; no BioSim  |
    |                        |                            |  store -- see below)  |
    | `FermentableSubstrate` | generic carbohydrate CH2O  | `food`/`dryWaste`     |
    | `HydrolysedGlucan`     | hexose, same CH2O basis    | `food` producer       |
    | `ProteinIsolate`       | average protein            | `food` producer       |
    | `AminoAcids`           | average protein            | (internal transfer)   |
    | `ProteinHydrolysate`   | average protein            | (internal transfer)   |
    | `MeatScaffold`         | average protein            | (internal transfer)   |
    | `Fibre`                | (C6H10O5)n glucan          | `food` producer       |
    | `MineralResidue`       | per-flow `Composition`     | `dryWaste` producer   |
    | `HybridMeat`           | per-flow `Composition`     | `food` producer       |
    | `Ammonia`              | NH3                        | `nitrogen` consumer   |

    Three of these carry a caveat worth stating where it will be read:

    * `Biomass` vs `Food`. A reactor's synthesized cell mass uses `"Biomass"`
      even though it reaches BioSim as a `food` producer. Keying it to generic
      dietary "Food" composition would check a freshly-synthesized cell mass
      against a mixed-diet macronutrient assumption that has nothing to do with
      it, and pass or fail for the wrong reason.

    * `Methanol` has no BioSim store at all, and none can be added after
      `/start` (CLAUDE.md guardrail 5). It is produced and consumed within one
      tick by `methanol_plant.py` and `methylotroph_scp.py` respectively, so
      the Python layer owns the inventory. Rev E section 8.2's 2.6 kg/sol
      contingency stockpile is therefore a Python-side number that BioSim's
      mass ledger never sees -- state that in the writeup rather than letting a
      reader assume the simulator is tracking it.

    * `Ammonia` maps to BioSim's `nitrogen` consumer on a mass-of-N basis,
      which is a mass-only simplification and stays flagged. Real methylotroph
      growth takes reduced nitrogen (NH4+, per Rev E section 2's reaction);
      BioSim inventories elemental N2 and nothing in it fixes nitrogen
      (CLAUDE.md guardrail 8). The chemistry here is right and the resource
      label BioSim accepts for it is not -- the Python-side nitrogen ledger in
      `balance.py` is what accounts for the difference. This is deliberately
      *not* resolved by switching the reaction to N2: doing so would change the
      fermenter's oxygen demand by ~3% while hiding the modelling gap.
    """

    rate: float
    units: Unit
    composition: Composition | None = None
    """Set only on the resource types whose composition is a design parameter
    -- see `Composition`. `balance.py` rejects it elsewhere."""


@dataclass(frozen=True)
class FlowRequest:
    """What a reactor wants to consume and produce this tick, before
    `balance.check_closure()` has verified it and before anything has been
    sent over REST."""

    reactor_name: str
    consumes: tuple[ResourceFlow, ...]
    produces: tuple[ResourceFlow, ...]


class Reactor(ABC):
    """Build spec section 6: `step(state) -> FlowRequest`, mass/carbon
    balance mandatory before the request is used for anything."""

    name: str

    @abstractmethod
    def step(self, state: SimulationState, clock: MissionClock) -> FlowRequest:
        """Compute this tick's desired consumes/produces from current state.

        Must not mutate `state` or perform I/O -- `balance.check_closure()`
        runs on the returned `FlowRequest` before any REST call happens, and
        a reactor that already wrote to BioSim by the time an imbalance is
        caught would defeat the point of checking at all.
        """
        raise NotImplementedError
