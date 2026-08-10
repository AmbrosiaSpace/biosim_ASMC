"""Reads `BiomassPS` (the aeroponic grow bay's native BioSim crop model);
does not drive it.

Unlike the three bioreactors, aeroponic greens are grown by BioSim's own
Modified Energy Cascade model (`Plant.java`, `BiomassPS.java`) -- the most
scientifically credible thing in the upstream codebase (see
`BioSim_Review_and_Integration_Plan.md` section 5). There is nothing for
MARSBAR to compute here; this module only exposes what's already live as
typed accessors for `nutrition/` and `labor.py` (not yet built), rather than
having each of them re-parse `BiomassPSModuleState` themselves.

Not a `Reactor` subclass -- it never returns a `FlowRequest`. `BiomassPS`'s
own consumer/producer flow rates are set in `marsbar_spec.py` (build spec
step 3) and are not something MARSBAR's control logic rewrites per tick the
way a bioreactor Injector's are.
"""

from __future__ import annotations

from dataclasses import dataclass

from marsbar_biosim.client import BiomassPSModuleState, ShelfInfo, SimulationState

GROW_BAY_BIOMASS_PS = "Grow_Bay_Biomass"


@dataclass(frozen=True)
class ShelfSummary:
    """One shelf's state, renamed from `ShelfInfo`'s BioSim-mirroring field
    names to make the two quantities `nutrition/`/`labor.py` actually need
    (harvestable growth so far, and the CO2 this shelf is pulling from the
    grow bay atmosphere) easy to find without re-deriving them."""

    crop_type: str
    crop_area_m2: float
    days_to_canopy_closure: float
    co2_uptake_mol_per_tick: float


def read_shelves(
    state: SimulationState, module_name: str = GROW_BAY_BIOMASS_PS
) -> tuple[ShelfSummary, ...]:
    """Every shelf currently declared on the grow bay's `BiomassPS`."""
    module = state.modules[module_name]
    if not isinstance(module, BiomassPSModuleState):
        raise TypeError(f"{module_name} is not a BiomassPSModuleState: {type(module)}")
    return tuple(_summarize(shelf) for shelf in module.properties.shelves)


def total_co2_uptake(state: SimulationState, module_name: str = GROW_BAY_BIOMASS_PS) -> float:
    """Summed CO2 uptake (mol/tick) across every shelf -- what the grow
    bay's controlled CO2 Injector (build spec 7.3) needs to keep up with."""
    return sum(shelf.co2_uptake_mol_per_tick for shelf in read_shelves(state, module_name))


def _summarize(shelf: ShelfInfo) -> ShelfSummary:
    return ShelfSummary(
        crop_type=shelf.plant_type,
        crop_area_m2=shelf.crop_area_total,
        days_to_canopy_closure=shelf.time_till_canopy_closure,
        co2_uptake_mol_per_tick=shelf.moles_of_co2_inhaled,
    )
