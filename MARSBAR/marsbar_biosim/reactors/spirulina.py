"""Spirulina (*Arthrospira platensis*) photobioreactor: CO2 + H2O + N + light
-> biomass + O2, photoautotrophic.

    "Sized to the food and micronutrient duty, NOT to air revitalization.
    Fixing all crew CO2 would need 8.3 kg dry/sol -- 17x the nucleic-acid
    ceiling, with nowhere for the biomass to go. O2 is booked as a credit,
    not a design duty."                                   -- Rev E section 3

Design point: 0.50 kg dry/sol from 1,125 L, Zarrouk medium at pH 9.5-10, 24 h
photoperiod at 200 micromol/m^2/s, 5 cm light path across 22.5 x 1 m^2 flat
panels in two hydraulically independent loops.

SETPOINT FIRST, LIGHT MODEL AS A CHECK -- and that ordering is the point.
`step()` produces `spirulina_output_target`, the Rev E-locked 0.50 kg dry/sol
that section 1's allocation table, section 8.2's carbon table and section 8.3's
oxygen table all depend on. The light-response model is not what sets the rate;
it answers a different question -- *is that rate achievable at this
illumination* -- and `capacity_kg_per_sol()` raises if it is not. That is how a
real PBR is operated: you harvest at a scheduled rate and the light budget
tells you whether the culture can sustain it.

The previous revision had the light model driving output, which is why it
produced 1.92 kg dry/sol at its old operating point and 0.054 at Rev E's --
neither of them Rev E's 0.50, and both silently inconsistent with the habitat
ledgers that were already reading `spirulina_output_target` directly.

REV E SECTION 3 STATES THREE FIGURES THAT CANNOT ALL HOLD: 0.50 kg dry/sol,
0.35 g/L/sol and 1,125 L (0.50 at 0.35 needs 1,428 L). The resolution is in
`spirulina_design_volumetric_productivity`: the volume is independently
confirmed by section 3's own panel geometry (22.5 m^2 x 5 cm = 1.125 m^3) and
the output is corroborated by three downstream tables plus Rev E's locked
footer, so the 0.35 g/L/sol is the outlier and the implied figure is 0.444
g/L/sol -- which lands just under the independently sourced 0.48 g/L/day peak,
so the resolution is coherent rather than merely arithmetic.

Elemental balance for CO2/O2/H2O/N2, same method and biomass formula
(CH1.8O0.5N0.2, Roels 1983) as before -- and unlike the methylotroph, that
generic formula is *correct* here: spirulina is a protein-dominated, low-lipid
biomass, which is what it was derived for. Simpler than a heterotroph's balance
because there is no "substrate carbon lost to CO2" term -- CO2 *is* the carbon
source, so essentially all consumed CO2 carbon becomes biomass carbon.

    n_biomass CO2 + n_H2O H2O + n_N2 N2 -> n_biomass CH1.8O0.5N0.2 + n_O2 O2

Balancing C, H, O and N gives n_CO2 = n_biomass, n_H2O = 0.9 n_biomass,
n_O2 = 1.2 n_biomass, n_N2 = 0.1 n_biomass. The O2:CO2 ratio is 1.2:1, not the
classic 1:1 -- that equation makes glucose (H:C 2, O:C 1), not biomass
(H:C 1.8, O:C 0.5); less H and O per carbon in the product means more net
oxidation, hence more O2 per CO2 fixed. See `spirulina_o2_co2_molar_ratio`.

Two different things are both called "spirulina's water" and are kept separate:
the H2O *consumed* as a photosynthesis reactant above (a small, continuous,
elemental-chemistry flow -- consumed, not produced, the opposite of the
methylotroph's aerobic oxidation) is not the same as *batch effluent*, the
periodic Zarrouk medium replacement. Mario's call, 2026-08-06: that effluent
routes to `DirtyWaterStore` rather than an isolated recycle, because the medium
runs pH 9.5-10 and is not directly recoverable as grey water, and keeping it in
the larger loop (WaterRS processes DirtyWaterStore) was preferred. Rev E
section 3 agrees -- "bleed 75 L at pH 10 -> neutralize -> WaterRS". The
destination is encoded here; the batch-turnover rate still is not, because no
sourced medium-replacement schedule exists to size a continuous per-tick flow
from and inventing one would be exactly the fabrication this project's
standards exist to prevent.

> Rev E section 3, and it belongs next to the reactor rather than only in a
> nutrition table: spirulina B12 is largely **pseudo-B12 and not bioavailable.
> Do not credit it in the meal plan.**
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


class SpirulinaError(Exception):
    """The requested harvest rate is not achievable at this illumination, or
    the operating point is not physically consistent. Raised rather than
    silently clamped to capacity -- a PBR quietly under-delivering is how the
    habitat ledgers end up carrying a number the culture never produced."""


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


def light_limitation_factor(operating_ppfd: float | None = None) -> float:
    """Fraction of saturated productivity available at this illumination.

    Linear up to `spirulina_ppfd_saturation`, flat above it -- the "simple
    cited productivity model with a stated saturation" the build spec section 6
    asks for. Rev E's 200 micromol/m^2/s operating point is above the 125
    micromol/m^2/s efficiency optimum, so this returns 1.0 at the design point
    and the culture is light-saturated.
    """
    saturation = constant(_STOICHIOMETRY, "spirulina_ppfd_saturation")
    ppfd = (
        constant(_STOICHIOMETRY, "pbr_operating_ppfd") if operating_ppfd is None else operating_ppfd
    )
    if saturation <= 0.0:
        raise SpirulinaError(f"spirulina_ppfd_saturation must be positive, got {saturation!r}")
    return min(1.0, ppfd / saturation)


def capacity_kg_per_sol(operating_ppfd: float | None = None) -> float:
    """Most the culture can produce per sol at this illumination.

    `spirulina_max_productivity` is the light- and CO2-saturated peak from
    PMC9844339 (0.48 g/L/day), scaled by the light term and the culture volume.
    At the design point this gives 0.54 kg/sol against a 0.50 kg/sol setpoint --
    about 8% margin, which is thin enough to be worth reporting and is why this
    is checked rather than assumed.
    """
    productivity = constant(_STOICHIOMETRY, "spirulina_max_productivity")
    volume_liters = constant(_STOICHIOMETRY, "pbr_liquid_culture_volume")
    return productivity * light_limitation_factor(operating_ppfd) * volume_liters / 1000.0


class SpirulinaReactor(Reactor):
    name = "Spirulina_PBR_Reactor"

    def __init__(
        self,
        biomass_kg_per_sol: float | None = None,
        operating_ppfd: float | None = None,
    ) -> None:
        """Both default to Rev E section 3's design point (0.50 kg dry/sol at
        200 micromol/m^2/s).

        Raises `SpirulinaError` if the requested harvest rate exceeds what the
        light budget supports, rather than clamping to capacity: the habitat
        carbon and oxygen ledgers read `spirulina_output_target` directly, so a
        reactor that quietly delivered less would make those ledgers describe a
        culture that does not exist.
        """
        self.biomass_kg_per_sol = (
            constant(_STOICHIOMETRY, "spirulina_output_target")
            if biomass_kg_per_sol is None
            else biomass_kg_per_sol
        )
        self.operating_ppfd = (
            constant(_STOICHIOMETRY, "pbr_operating_ppfd")
            if operating_ppfd is None
            else operating_ppfd
        )
        capacity = capacity_kg_per_sol(self.operating_ppfd)
        if self.biomass_kg_per_sol > capacity:
            raise SpirulinaError(
                f"harvest setpoint {self.biomass_kg_per_sol:.4f} kg dry/sol exceeds the "
                f"{capacity:.4f} kg/sol the culture can make at {self.operating_ppfd:.0f} "
                f"micromol/m^2/s in {constant(_STOICHIOMETRY, 'pbr_liquid_culture_volume'):.0f} L. "
                "Either the PBR is undersized, the illumination is too low, or the setpoint is "
                "wrong -- all three are design questions, none is a runtime condition to clamp"
            )

    @property
    def capacity_margin(self) -> float:
        """Fraction of capacity unused at the setpoint. ~0.08 at the design
        point; a PBR is a slow system and Rev E section 11 item 5 puts
        spirulina scale-up at ~35 sols, so thin margin here is a real
        operational constraint rather than a rounding detail."""
        capacity = capacity_kg_per_sol(self.operating_ppfd)
        return (capacity - self.biomass_kg_per_sol) / capacity

    def step(self, state: SimulationState, clock: MissionClock) -> FlowRequest:
        """Per-tick flows at the Rev E design point.

        `state` is unread: the productivity model does not yet respond to
        measured CO2 or nitrogen levels in `PBR_Environment`. That coupling is
        real -- Rev E section 8.1 feeds the PBR from fermenter off-gas at ~7%
        CO2 rather than from cabin air, an order of magnitude above the 0.7%
        cabin figure -- but it belongs to `control.py`'s CO2 routing policy
        rather than to this reactor's stoichiometry.
        """
        del state
        stoich = _compute_stoichiometry(clock.per_sol_to_per_tick(self.biomass_kg_per_sol))

        return FlowRequest(
            reactor_name=self.name,
            consumes=(
                ResourceFlow("CO2", stoich.co2_kg, "kg"),
                ResourceFlow("Nitrogen", stoich.nitrogen_kg, "kg"),
                # Photosynthesis reactant, not medium effluent -- see the
                # module docstring. Consumed, unlike the methylotroph's
                # oxidation reaction, which produces water instead.
                ResourceFlow("PotableWater", stoich.water_liters, "L"),
                ResourceFlow("Power", constant(_STOICHIOMETRY, "spirulina_power"), "W"),
            ),
            produces=(
                ResourceFlow("Biomass", stoich.biomass_kg, "kg"),
                ResourceFlow("O2", stoich.o2_kg, "kg"),
            ),
        )
