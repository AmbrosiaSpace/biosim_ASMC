"""MissionClock — the sole owner of Earth-hour <-> Mars-sol time conversion.

BioSim ticks in Earth hours (its `tickLength` XML global). MARSBAR fixes
`tickLength=1` permanently: `Plant.java` never calls `getTickLength()` and instead
hardcodes `/24f` in 14 places, while `CrewPerson.java` honours `getTickLength()` in
8 places. Changing `tickLength` away from 1 would desynchronise crop growth from
crew metabolism with no error raised (see `BioSim_Review_and_Integration_Plan.md`
section 2, `CLAUDE.md` guardrail 1).

Sol-time is instead recovered by rate scaling: every `SimEnvironment`'s
`dayLength` is set to the sol length in hours, and mission duration is expressed
as a whole number of ticks (500 sols x 24.66 h/sol = 12,330 ticks). Per-sol
requirements are divided down to per-tick rates before they reach BioSim.

**No other module in this package may contain the literal `24` or `24.66`** --
every sol/hour/tick conversion routes through this module. Enforced by grep in
`/check` and `/gate`.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import yaml

from marsbar_biosim.units import Hours, Sols, Ticks

_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
_MISSION_CONSTANTS_PATH = _DATA_DIR / "mission_constants.yaml"


def _load_constant_hours(name: str) -> Hours:
    """Read one `value`-bearing entry from `data/mission_constants.yaml`."""
    with _MISSION_CONSTANTS_PATH.open("r", encoding="utf-8") as f:
        constants = cast(dict[str, dict[str, object]], yaml.safe_load(f))
    value = constants[name]["value"]
    if not isinstance(value, (int, float)):
        raise TypeError(f"{name}.value in {_MISSION_CONSTANTS_PATH} is not numeric")
    return Hours(float(value))


def _default_sol_hours() -> Hours:
    return _load_constant_hours("mars_sol_hours")


def _default_tick_hours() -> Hours:
    return _load_constant_hours("tick_hours")


@dataclass(frozen=True)
class MissionClock:
    """Converts between BioSim ticks and mission sols.

    `sol_hours` and `tick_hours` default to the sourced values in
    `data/mission_constants.yaml` (`mars_sol_hours`, `tick_hours`) -- see that
    file for citations. Production code should use the defaults; the
    parameters exist so tests can exercise the conversion math at other scales
    without touching the mission constants themselves.
    """

    sol_hours: Hours = field(default_factory=_default_sol_hours)
    tick_hours: Hours = field(default_factory=_default_tick_hours)

    def __post_init__(self) -> None:
        if self.sol_hours <= 0:
            raise ValueError(f"sol_hours must be positive, got {self.sol_hours}")
        if self.tick_hours <= 0:
            raise ValueError(f"tick_hours must be positive, got {self.tick_hours}")

    @property
    def ticks_per_sol(self) -> float:
        """Number of BioSim ticks in one sol (not necessarily integer)."""
        return self.sol_hours / self.tick_hours

    def tick_to_sol(self, tick: int) -> Sols:
        """Convert an absolute BioSim tick count to elapsed mission sols."""
        return Sols(tick * self.tick_hours / self.sol_hours)

    def sol_to_tick(self, sol: float) -> Ticks:
        """Convert elapsed mission sols to the nearest whole BioSim tick."""
        return Ticks(round(sol * self.sol_hours / self.tick_hours))

    def per_sol_to_per_tick(self, quantity_per_sol: float) -> float:
        """Scale a per-sol requirement down to BioSim's per-tick flow rate.

        E.g. a 3,035 kcal/sol requirement becomes kcal/tick by dividing by
        `ticks_per_sol` before it is sent to BioSim, which only understands
        per-tick flow rates.
        """
        return quantity_per_sol / self.ticks_per_sol

    def per_tick_to_per_sol(self, quantity_per_tick: float) -> float:
        """Scale a BioSim per-tick flow rate back up to a per-sol quantity.

        Inverse of `per_sol_to_per_tick`, used when reporting converts BioSim's
        per-tick ledger back to per-sol figures for the submission.
        """
        return quantity_per_tick * self.ticks_per_sol

    def total_ticks(self, sols: float) -> Ticks:
        """Number of whole ticks a `sols`-long mission runs for."""
        return self.sol_to_tick(sols)

    def ticks(self, sols: float) -> Iterator[Ticks]:
        """Yield successive tick indices for a `sols`-long mission.

        Convenience for `scenario.py`'s tick loop:
        `for tick in clock.ticks(sols=500): ...`
        """
        for t in range(self.total_ticks(sols)):
            yield Ticks(t)
