"""Typed unit tags for MARSBAR.

`NewType`, not `pint`: `MissionClock` already owns every time-unit conversion,
and every `data/*.yaml` entry documents its units explicitly, so a zero-runtime-cost
nominal type is enough to catch unit mix-ups at `mypy --strict` time without adding
a dependency or per-call overhead to a 12,330-tick simulation loop.

Grows as later modules need it (reactors, nutrition, balance add `Kilograms`,
`Moles`, `Liters`, `Watts`, `Kcal`, etc.) rather than being populated speculatively.
"""

from typing import NewType

Hours = NewType("Hours", float)
"""Wall-clock hours, e.g. the length of a sol or a BioSim tick."""

Ticks = NewType("Ticks", int)
"""BioSim simulation tick count (whole ticks only — BioSim advances one at a time)."""

Sols = NewType("Sols", float)
"""Mars sols elapsed, possibly fractional."""
