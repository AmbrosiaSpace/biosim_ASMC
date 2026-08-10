"""Thermocatalytic methanol synthesis -- the carbon plant in front of the
fermenter, and the reason the habitat's carbon loop closes at all.

    CO2 + 3H2 -> CH3OH + H2O     Cu/ZnO/Al2O3, ~250 C, 50-80 bar, TRL 8-9

WHY THIS EXISTS. Yeast is a heterotroph: it eats reduced organic carbon, not
CO2, and this one reactor carries 84% of MARSBAR's in-situ calories. Rev E
section 2.1 finds only four possible carbon sources -- Earth (counts against
the <=50% cap, dead end), crop and crew waste (~1.0-1.5 kg/sol, under 10% of
need), spirulina hydrolysate (30% calorie recovery at ~20x the power, worse
than eating it), and CO2 plus electricity, "the only scalable carbon source on
Mars."

WHY METHANOL AND NOT CO2-TO-ACETATE ELECTROREDUCTION. Rev E section 2.1 is
candid that acetate is better on three counts -- no flammable intermediate,
lower O2 demand per carbon (gamma 4 vs 6), no pressure vessel -- and loses on
maturity. Methanol synthesis is TRL 8-9 with a working commercial plant (the
George Olah plant, Carbon Recycling International, Iceland) against TRL 4-5
electrochemistry with unsolved selectivity, and methanol SCP has ICI's Pruteen
at 50,000 t/yr in the 1980s against a pilot. "50,000 t/yr in the 1980s is an
unanswerable precedent where TRL 4 electrochemistry invites a hard question."

NOT A NEW BioSim MODULE, AND THAT IS THE POINT. This is a redirect of the
hydrogen stream that previously went to `CRS`. The `Injector` consuming CO2 and
H2 already had to be declared at zero at `/start` (CLAUDE.md guardrail 5);
turning it on is a REST setpoint change. Rev E section 2.1: "same chemistry as
the Sabatier already aboard -- a redirect of the H2 stream, not a new module."

WHAT THIS MODULE DOES *NOT* MODEL: the electrolyser. That is BioSim's `OGS`,
already in the config and already power-driven, and it is sized by
`ogs_power_setpoint`. But the O2 it co-produces is a consequence of *this*
plant's hydrogen draw, and Rev E section 8.3's headline oxygen result depends
on the connection being visible, so `oxygen_co_production_kg_per_sol()` exposes
it as a typed accessor. It is deliberately kept out of the `FlowRequest`:
putting it there would have this Injector producing oxygen that OGS is
simultaneously producing in BioSim, and the mass ledger would double-count.

    "The methanol plant is also the oxygen plant. Electrolysing 3.46 kg H2/sol
    co-produces 27.7 kg O2/sol against a habitat demand of 27.5. With 2.0 kg
    from photosynthesis the habitat runs a 2.2 kg/sol surplus -- the dedicated
    OGA is deleted. This is the single most valuable integration in the design."
                                                        -- Rev E section 2.1

THE 17% OVERSIZE IS LOAD-BEARING, NOT MARGIN. The plant runs 17% above the
fermenter's substrate need because that is what holds carbon *and* oxygen
closure simultaneously; at the natural size the loop vents 3.6 kg CO2/sol and
oxygen goes ~1.9 kg/sol short. Rev E section 8.2 prices declining that trade at
1,470 kg of water over the mission for the sake of 0.9 kW, and the 2.6 kg/sol
of surplus methanol becomes the startup and contingency carbon reserve the
ConOps otherwise lacks. `test_balance_habitat.py` asserts that both closures go
negative at an oversize of 1.0, which is what documents why it exists.

WHICH REV E FIGURES THIS IMPLEMENTS, because Rev E disagrees with itself.
Sections 2.4 and 8.2 give 25.1 kg CO2/sol and 3.46 kg H2/sol, which are exactly
stoichiometric for 18.3 kg methanol/sol and make the section 8.2 carbon table
close at 26.9 = 26.9. Section 8.1's gas-routing row instead says 30.0 kg
CO2/sol, which corresponds to 21.8 kg methanol/sol -- the Rev D plant, sized
for the 8.70 kg/sol yeast target that Rev E replaced with 6.80. Section 8.1 was
not updated. This module implements sections 2.4/8.2/8.3 and *derives* the
draw from the fermenter's demand times the oversize factor, so nothing here has
to be re-entered if the yeast target moves again.
"""

from __future__ import annotations

from dataclasses import dataclass

from marsbar_biosim.client import SimulationState
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.constants import constant
from marsbar_biosim.reactors.base import FlowRequest, Reactor, ResourceFlow
from marsbar_biosim.reactors.methylotroph_scp import solve_from_biomass_target

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"


class MethanolPlantError(Exception):
    """The requested operating point is not physically consistent."""


@dataclass(frozen=True)
class MethanolPlantBalance:
    """One sol of synthesis. All masses kg/sol, water in liters/sol."""

    methanol_kg: float
    carbon_dioxide_kg: float
    hydrogen_kg: float
    product_water_liters: float
    fermenter_demand_kg: float
    oversize_factor: float

    @property
    def surplus_methanol_kg(self) -> float:
        """Rev E section 8.2's contingency carbon reserve, 2.6 kg/sol.

        Stockpiled rather than vented, and stored indefinitely -- which is the
        argument for running the plant oversized rather than matching the
        fermenter. BioSim cannot hold it: there is no methanol resource type and
        no module can be added after `/start`, so this inventory is Python-side
        only. The writeup should say so rather than let a reader assume the
        simulator is tracking it.
        """
        return self.methanol_kg - self.fermenter_demand_kg

    @property
    def oxygen_co_production_kg(self) -> float:
        """O2 the electrolyser co-produces making this plant's hydrogen.

        NOT IN THE `FlowRequest`, deliberately -- see the module docstring.
        BioSim's `OGS` is what actually produces this oxygen and pushes it to
        `O2_Store`; this accessor exists so `balance.check_habitat_oxygen()` and
        the report can show *why* the number is what it is, which is Rev E
        section 8.3's entire point.
        """
        return self.hydrogen_kg * constant(_STOICHIOMETRY, "electrolysis_o2_per_h2_mass")

    @property
    def electrolyser_feedwater_liters(self) -> float:
        """Water electrolysed to make this plant's hydrogen, 2H2O -> 2H2 + O2.

        Rev E section 8.4 books 37 L/sol against this draw. Note the product
        water below returns about a quarter of it directly: methanol synthesis
        is not a net water consumer on the scale the electrolyser figure alone
        suggests.
        """
        hydrogen_mol = self.hydrogen_kg * 1000.0 / constant(_ELEMENTAL, "h2_molar_mass")
        return hydrogen_mol * constant(_ELEMENTAL, "water_molar_mass") / 1000.0


def solve_methanol_plant(
    fermenter_methanol_demand_kg_per_sol: float | None = None,
    oversize_factor: float | None = None,
) -> MethanolPlantBalance:
    """Size the plant from the fermenter's methanol demand.

    Both arguments default to the sourced design point -- the demand from
    `methylotroph_scp.solve_from_biomass_target()` at Rev E's locked 6.80 kg
    dry/sol, and the oversize from `methanol_plant_oversize_factor`. The tests
    pass `oversize_factor=1.0` to show both habitat closures failing, which is
    what documents why 1.17 is there.
    """
    demand = (
        solve_from_biomass_target().methanol_kg
        if fermenter_methanol_demand_kg_per_sol is None
        else fermenter_methanol_demand_kg_per_sol
    )
    oversize = (
        constant(_STOICHIOMETRY, "methanol_plant_oversize_factor")
        if oversize_factor is None
        else oversize_factor
    )
    if demand < 0.0:
        raise MethanolPlantError(f"fermenter methanol demand cannot be negative: {demand!r}")
    if oversize < 1.0:
        raise MethanolPlantError(
            f"oversize factor {oversize!r} is below 1.0, which would build a plant smaller than "
            "the fermenter it feeds. Rev E section 8.2's trade is between 1.0 (vent 3.6 kg "
            "CO2/sol, lose 1,470 kg of water over the mission) and 1.17 (close both loops); "
            "below 1.0 is not on it"
        )

    methanol_kg = demand * oversize
    methanol_mol = methanol_kg * 1000.0 / constant(_ELEMENTAL, "methanol_molar_mass")

    # One CO2 and one H2O per methanol; three H2 per CO2 (Rev E section 2.1).
    carbon_dioxide_mol = methanol_mol
    hydrogen_mol = carbon_dioxide_mol * constant(_STOICHIOMETRY, "methanol_synthesis_h2_per_co2")
    water_mol = methanol_mol

    water_kg = water_mol * constant(_ELEMENTAL, "water_molar_mass") / 1000.0
    return MethanolPlantBalance(
        methanol_kg=methanol_kg,
        carbon_dioxide_kg=carbon_dioxide_mol * constant(_ELEMENTAL, "co2_molar_mass") / 1000.0,
        hydrogen_kg=hydrogen_mol * constant(_ELEMENTAL, "h2_molar_mass") / 1000.0,
        product_water_liters=water_kg / constant(_ELEMENTAL, "water_density"),
        fermenter_demand_kg=demand,
        oversize_factor=oversize,
    )


class MethanolPlantReactor(Reactor):
    """Rev E section 2.1's carbon plant, as a BioSim `Injector`.

    Consumes CO2 from `CO2_Store` (filled by `VCCR` scrubbing the habitat) and
    H2 from `H2_Store` (filled by `OGS`), and produces methanol -- a
    MARSBAR-internal resource -- plus product water.

    IT IS ALSO THE HABITAT'S ONLY HYDROGEN SINK AT REV E, since
    `crs_power_setpoint` goes to zero. `OGS` produces hydrogen from power and
    water alone and never throttles itself, so if this Injector is closed or
    throttled, `H2_Store` fills monotonically and `Store.add()` then discards
    the excess silently (CLAUDE.md guardrails 7 and 16). `control.py` treats
    the H2 trend as a fault signal for exactly this reason, and
    `h2_store_capacity` is sized for the full-mission zero-sink case rather
    than the steady state.
    """

    name = "Methanol_Plant"

    def __init__(
        self,
        fermenter_methanol_demand_kg_per_sol: float | None = None,
        oversize_factor: float | None = None,
    ) -> None:
        self.balance = solve_methanol_plant(fermenter_methanol_demand_kg_per_sol, oversize_factor)

    def step(self, state: SimulationState, clock: MissionClock) -> FlowRequest:
        """Per-tick flows at the sized operating point.

        `state` is unread this pass. Throttling on `CO2_Store` level is a real
        need -- the plant is the habitat's bulk carbon sink and competes with
        the grow bay and PBR injectors for the same store, resolved
        winner-take-all in random order (CLAUDE.md guardrail 6) -- but it is a
        `control.py` policy decision rather than reactor stoichiometry, and
        putting it here would bury the setpoint policy inside the chemistry.
        """
        del state
        per_tick = clock.per_sol_to_per_tick
        b = self.balance
        co2_molar_mass = constant(_ELEMENTAL, "co2_molar_mass")
        h2_molar_mass = constant(_ELEMENTAL, "h2_molar_mass")

        return FlowRequest(
            reactor_name=self.name,
            consumes=(
                # Gases in moles: that is what BioSim's stores are denominated
                # in, and `balance.py` converts before comparing against the
                # kg-denominated methanol.
                ResourceFlow("CO2", per_tick(b.carbon_dioxide_kg * 1000.0 / co2_molar_mass), "mol"),
                ResourceFlow("H2", per_tick(b.hydrogen_kg * 1000.0 / h2_molar_mass), "mol"),
                ResourceFlow("Power", constant(_STOICHIOMETRY, "methanol_plant_power"), "W"),
            ),
            produces=(
                ResourceFlow("Methanol", per_tick(b.methanol_kg), "kg"),
                # Condensed out of the reactor effluent and returned to the
                # potable loop -- Rev E section 8.4 books it as a return, not a
                # loss, and it is one of the few genuinely clean streams in the
                # water table.
                ResourceFlow("PotableWater", per_tick(b.product_water_liters), "L"),
            ),
        )
