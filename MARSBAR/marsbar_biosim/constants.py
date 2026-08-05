"""Loader for the sourced constants in `marsbar/data/*.yaml`.

Build spec standard 2 puts every physical constant in a YAML entry carrying
`value`, `units` and `source`, where `source` is a real citation or the literal
string `ASSUMPTION` plus a rationale. `tests/test_data_sourcing.py` enforces
that shape across the whole `data/` directory; this module is how code reads it
back.

Nothing here validates the *content* of a source -- that is the reviewer's job
and the test's. What it does guarantee is that a constant cannot be referenced
without existing in a sourced data file, so a number can never enter the code
by being typed into it.

`clock.py` predates this module and keeps its own two-line reader for the two
constants it owns; there is no behavioural difference, and folding it in here
is a tidy-up rather than a fix.
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Any, cast

import yaml

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


class ConstantNotFoundError(KeyError):
    """A constant was requested that no `data/*.yaml` file declares.

    Deliberately fatal rather than defaulted: a silently-defaulted physical
    constant is precisely the failure mode standard 2 exists to prevent.
    """


@functools.cache
def _load_file(filename: str) -> dict[str, dict[str, Any]]:
    path = DATA_DIR / filename
    if not path.is_file():
        raise ConstantNotFoundError(f"no such data file: {path}")
    with path.open("r", encoding="utf-8") as f:
        return cast(dict[str, dict[str, Any]], yaml.safe_load(f))


def constant(filename: str, name: str) -> float:
    """Return the numeric `value` of `name` from `data/<filename>`."""
    document = _load_file(filename)
    if name not in document:
        raise ConstantNotFoundError(f"{filename} has no entry {name!r}")
    value = document[name].get("value")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError(f"{filename}: {name}.value is not numeric (got {value!r})")
    return float(value)


def integer_constant(filename: str, name: str) -> int:
    """Return `name` as an `int`, rejecting a fractional value.

    BioSim types several attributes as `xsd:nonNegativeInteger` -- activity
    `length` and `intensity`, `startTick`, `arrivalDate`. Rounding silently
    would change a schedule's total hours without saying so.
    """
    value = constant(filename, name)
    if value != int(value):
        raise ValueError(f"{filename}: {name}.value must be a whole number, got {value}")
    return int(value)
