"""Spirulina (Arthrospira platensis) photobioreactor: CO2 + H2O + N2 -> food
(dry biomass) + O2, photoautotrophic.

Light-response productivity model with a stated saturation point (build
spec section 6): productivity scales linearly with PPFD up to
`spirulina_ppfd_saturation`, capped at `spirulina_max_productivity` above
it. `MissionClock` converts that per-sol productivity into a per-tick rate
-- CLAUDE.md guardrail 2, no bare day-length literal here.

Elemental balance for CO2/O2/H2O/N2, same method and biomass formula
(CH1.8O0.5N0.2, Roels 1983) as `yeast_scp.py`, but simpler: there's no
separate "substrate carbon lost to CO2" term because CO2 *is* the carbon
source (photoautotroph, not heterotroph) -- essentially all consumed CO2
carbon becomes biomass carbon.
    n_biomass CO2 + n_H2O H2O + n_N2 N2 -> n_biomass CH1.8O0.5N0.2 + n_O2 O2
Balancing C, H, O, N (worked by hand before writing this):
    n_CO2 = n_biomass                  (1 mol CO2 per mol biomass carbon)
    n_H2O = 0.9 * n_biomass
    n_O2  = 1.2 * n_biomass
    n_N2  = 0.1 * n_biomass
The O2:CO2 molar ratio here is 1.2:1, not the classic 6CO2->6O2 (1:1)
figure -- that equation makes glucose (H:C=2, O:C=1), not biomass
(H:C=1.8, O:C=0.5); less H and O per carbon in the product means more net
oxidation, hence more O2 per CO2 fixed. See
`data/reactor_stoichiometry.yaml`'s `spirulina_o2_co2_molar_ratio` entry.

Two different things are both called "spirulina's water," worth keeping
separate: the H2O *consumed* as a photosynthesis reactant above (a small,
continuous, elemental-chemistry flow -- consumed, not produced, which is
the opposite of `yeast_scp.py`'s aerobic oxidation reaction) is not the
same as *batch effluent* -- periodic Zarrouk medium replacement, which
Mario decided (2026-08-06) routes to `DirtyWaterStore` rather than grey
water, because the medium runs pH ~9.5-10 and isn't directly recoverable
as grey water, and keeping it in the larger system loop (WaterRS processes
DirtyWaterStore) was preferred over an isolated recycle. That decision is
encoded here as the destination `step()` will use, but the batch-turnover
flow itself isn't modeled yet -- there's no sourced medium-replacement
schedule to size a continuous per-tick rate from, and fabricating one would
be exactly the kind of unsourced number this project's standards exist to
prevent. Comes with build spec step 6's sizing pass.
"""

from __future__ import annotations

from dataclasses import dataclass

from marsbar_biosim.client import SimulationState
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.base import FlowRequest, Reactor, ResourceFlow

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"

PBR_ENV = "PBR_Environment"


@dataclass(frozen=True)
class _Stoichiometry:
    biomass_kg: float
    co2_kg: float
    o2_kg: float
    water_liters: float
    nitrogen_kg: float


def _compute_stoichiometry(biomass_kg: float) -> _Stoichiometry:
    biomass_molar_mass = constant(_STOICHIOMETRY, "yeast_biomass_formula")
    co2_molar_mass = constant(_ELEMENTAL, "co2_molar_mass")
    o2_molar_mass = constant(_ELEMENTAL, "o2_molar_mass")
    water_molar_mass = constant(_ELEMENTAL, "water_molar_mass")
    nitrogen_gas_molar_mass = constant(_ELEMENTAL, "nitrogen_gas_molar_mass")

    n_biomass = biomass_kg * 1000.0 / biomass_molar_mass
    n_co2 = n_biomass
    n_h2o = 0.9 * n_biomass
    n_o2 = 1.2 * n_biomass
    n_n2 = 0.1 * n_biomass

    return _Stoichiometry(
        biomass_kg=biomass_kg,
        co2_kg=n_co2 * co2_molar_mass / 1000.0,
        o2_kg=n_o2 * o2_molar_mass / 1000.0,
        water_liters=n_h2o * water_molar_mass / 1000.0 / constant(_ELEMENTAL, "water_density"),
        nitrogen_kg=n_n2 * nitrogen_gas_molar_mass / 1000.0,
    )


def _biomass_kg_per_tick(clock: MissionClock) -> float:
    max_productivity = constant(_STOICHIOMETRY, "spirulina_max_productivity")  # g/L/day
    ppfd_saturation = constant(_STOICHIOMETRY, "spirulina_ppfd_saturation")
    operating_ppfd = constant(_STOICHIOMETRY, "pbr_operating_ppfd")
    volume_liters = constant(_STOICHIOMETRY, "pbr_liquid_culture_volume")

    light_fraction = min(1.0, operating_ppfd / ppfd_saturation)
    productivity_g_per_l_day = max_productivity * light_fraction
    biomass_kg_per_sol = productivity_g_per_l_day * volume_liters / 1000.0
    return clock.per_sol_to_per_tick(biomass_kg_per_sol)


class SpirulinaReactor(Reactor):
    name = "Spirulina_PBR_Reactor"

    def step(self, state: SimulationState, clock: MissionClock) -> FlowRequest:
        del state  # not yet needed -- productivity model doesn't read live CO2/N2 levels this pass
        biomass_kg = _biomass_kg_per_tick(clock)
        stoich = _compute_stoichiometry(biomass_kg)

        return FlowRequest(
            reactor_name=self.name,
            consumes=(
                ResourceFlow("CO2", stoich.co2_kg, "kg"),
                ResourceFlow("Nitrogen", stoich.nitrogen_kg, "kg"),
                # Photosynthesis reactant, not medium effluent -- see module
                # docstring. Consumed, unlike yeast_scp.py's oxidation
                # reaction, which produces water instead.
                ResourceFlow("PotableWater", stoich.water_liters, "L"),
            ),
            produces=(
                ResourceFlow("Biomass", stoich.biomass_kg, "kg"),
                ResourceFlow("O2", stoich.o2_kg, "kg"),
            ),
        )
