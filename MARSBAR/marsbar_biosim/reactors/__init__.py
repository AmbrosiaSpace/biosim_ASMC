"""MARSBAR bioreactor stoichiometry, per Rev E of the production ledger.

Five modules, and the shape of the set is the architecture:

* `methanol_plant.py`  CO2 + 3H2 -> CH3OH + H2O. The carbon plant, and through
  the electrolyser feeding it, the oxygen plant. A redirect of the hydrogen
  stream that used to go to `CRS`, not a new BioSim module.
* `methylotroph_scp.py`  the calorie base -- 84% of in-situ calories -- eating
  that methanol.
* `fractionation.py`  splits its biomass ten ways. Not a `Reactor`: nothing
  reacts, and the only thing that can go wrong is losing mass.
* `cultured_meat.py`  hybrid cultured cells on an extruded yeast-protein
  scaffold, fed entirely from the fractionation split.
* `spirulina.py`  the photobioreactor, sized to the micronutrient duty rather
  than to air revitalization.

Plus `aeroponics_shim.py`, which reads BioSim's own `BiomassPS` and drives
nothing, and `biomass_composition.py`, which derives elemental formulae from
macromolecular composition so the swept lipid fraction moves the whole balance.

Every reactor here is a BioSim `Injector` in XML (`marsbar_biosim.config`),
driven entirely from Python -- the Injector's REST-writable flow rates are
the only thing that changes tick to tick (CLAUDE.md guardrail 4). This
package computes *what* to write; `client.py` is what actually writes it.

Each reactor implements `Reactor.step()` (`base.py`), returning a
`FlowRequest` that `balance.py` checks for mass/carbon/nitrogen closure
before it is ever sent over REST -- no slack terms, per build spec
standard 4: if it doesn't close, `check_closure()` raises rather than
absorbing the difference.

THE `dryWaste`-FED YEAST REACTOR IS GONE, not deprecated. Rev E section 7.2
deletes the feedstock path outright (~0.26 kg dry/sol of net-new waste, ~170
kcal for 1.0 kW), and `YeastSCPReactor` is deliberately not re-exported as an
alias of its replacement: the substrate, organism, composition model and
nitrogen source all changed, so a name that still resolved would let old call
sites keep running against arithmetic that no longer means what they assume.
The BioSim `moduleName` stays `Yeast_SCP_Reactor`, because `moduleName` is
fixed at `/start` (guardrails 5 and 12).
"""

from marsbar_biosim.reactors.base import Composition, FlowRequest, Reactor, ResourceFlow
from marsbar_biosim.reactors.biomass_composition import (
    ElementalFormula,
    MacromolecularComposition,
    methylotroph_composition,
)
from marsbar_biosim.reactors.cultured_meat import CulturedMeatReactor
from marsbar_biosim.reactors.fractionation import (
    FractionationOutputs,
    fractionate,
)
from marsbar_biosim.reactors.methanol_plant import MethanolPlantReactor
from marsbar_biosim.reactors.methylotroph_scp import MethylotrophSCPReactor
from marsbar_biosim.reactors.spirulina import SpirulinaReactor

__all__ = [
    "Composition",
    "CulturedMeatReactor",
    "ElementalFormula",
    "FlowRequest",
    "FractionationOutputs",
    "MacromolecularComposition",
    "MethanolPlantReactor",
    "MethylotrophSCPReactor",
    "Reactor",
    "ResourceFlow",
    "SpirulinaReactor",
    "fractionate",
    "methylotroph_composition",
]
