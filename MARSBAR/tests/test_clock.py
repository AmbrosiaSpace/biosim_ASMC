"""Tests for marsbar_biosim.clock.MissionClock.

Fixed-value tests lock in the mission-critical numbers (500 sols = 12,330
ticks, etc.). Hypothesis round-trip tests exercise the conversion math at
arbitrary sane sol/tick lengths, independent of the project's specific
mission constants.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from hypothesis import assume, given
from hypothesis import strategies as st

from marsbar_biosim.clock import MissionClock

_DATA_DIR = Path(__file__).resolve().parents[1] / "data"

# Sane physical ranges for property tests: sol length anywhere from a fast
# spin (1 h) to a slow one (100 h); tick length from sub-minute to half a sol.
_SOL_HOURS = st.floats(min_value=1.0, max_value=100.0, allow_nan=False, allow_infinity=False)
_TICK_HOURS = st.floats(min_value=0.01, max_value=50.0, allow_nan=False, allow_infinity=False)
_MISSION_SOLS = st.floats(min_value=0.0, max_value=1000.0, allow_nan=False, allow_infinity=False)


def _mission_constant_hours(name: str) -> float:
    """Read a sourced constant straight from the YAML MissionClock loads its
    defaults from, so these tests compare against the source of truth instead
    of duplicating the sol-length literal that MissionClock alone owns."""
    with (_DATA_DIR / "mission_constants.yaml").open("r", encoding="utf-8") as f:
        document = yaml.safe_load(f)
    return float(document[name]["value"])


@st.composite
def _clocks(draw: st.DrawFn) -> MissionClock:
    sol_hours = draw(_SOL_HOURS)
    tick_hours = draw(_TICK_HOURS.filter(lambda h: h <= sol_hours))
    return MissionClock(sol_hours=sol_hours, tick_hours=tick_hours)  # type: ignore[arg-type]


def test_default_sol_hours_matches_mission_constants() -> None:
    assert MissionClock().sol_hours == _mission_constant_hours("mars_sol_hours")


def test_default_tick_hours_matches_mission_constants() -> None:
    assert MissionClock().tick_hours == _mission_constant_hours("tick_hours")


def test_total_ticks_for_full_mission_is_exact() -> None:
    assert MissionClock().total_ticks(500) == 12330


def test_tick_to_sol_of_full_mission_tick_count() -> None:
    assert MissionClock().tick_to_sol(12330) == pytest.approx(500.0)


def test_per_sol_to_per_tick_calorie_requirement() -> None:
    clock = MissionClock()
    assert clock.per_sol_to_per_tick(3035) == pytest.approx(3035 / clock.sol_hours)


def test_per_tick_to_per_sol_is_inverse_of_per_sol_to_per_tick() -> None:
    clock = MissionClock()
    per_tick = clock.per_sol_to_per_tick(3035)
    assert clock.per_tick_to_per_sol(per_tick) == pytest.approx(3035)


def test_ticks_iterator_matches_total_ticks() -> None:
    clock = MissionClock()
    assert list(clock.ticks(sols=500)) == list(range(12330))


def test_non_positive_sol_hours_rejected() -> None:
    with pytest.raises(ValueError):
        MissionClock(sol_hours=0.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MissionClock(sol_hours=-1.0)  # type: ignore[arg-type]


def test_non_positive_tick_hours_rejected() -> None:
    with pytest.raises(ValueError):
        MissionClock(tick_hours=0.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MissionClock(tick_hours=-1.0)  # type: ignore[arg-type]


@given(clock=_clocks(), sols=_MISSION_SOLS)
def test_sol_to_tick_round_trips_through_tick_to_sol(clock: MissionClock, sols: float) -> None:
    tick = clock.sol_to_tick(sols)
    recovered_sols = clock.tick_to_sol(tick)
    # Half a tick is the largest possible rounding error introduced by
    # sol_to_tick's round-to-nearest-tick behaviour.
    half_tick_in_sols = 0.5 * clock.tick_hours / clock.sol_hours
    assert abs(recovered_sols - sols) <= half_tick_in_sols + 1e-9


@given(clock=_clocks(), tick=st.integers(min_value=0, max_value=100_000))
def test_tick_to_sol_round_trips_through_sol_to_tick(clock: MissionClock, tick: int) -> None:
    sols = clock.tick_to_sol(tick)
    assert clock.sol_to_tick(sols) == tick


@given(
    clock=_clocks(),
    quantity=st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
)
def test_per_sol_per_tick_round_trip(clock: MissionClock, quantity: float) -> None:
    per_tick = clock.per_sol_to_per_tick(quantity)
    assert clock.per_tick_to_per_sol(per_tick) == pytest.approx(quantity, abs=1e-6)


@given(clock=_clocks(), sols=st.floats(min_value=0.0, max_value=1000.0, allow_nan=False))
def test_ticks_iterator_matches_total_ticks_property(clock: MissionClock, sols: float) -> None:
    # Cap materialised tick count: some (sol_hours, tick_hours) combinations in
    # _clocks() are physically silly (e.g. a 0.01 h tick) and would build a
    # multi-million-element list, which is a hypothesis performance concern,
    # not a correctness one -- the real project only ever has 12,330 ticks.
    assume(clock.total_ticks(sols) <= 20_000)
    assert list(clock.ticks(sols)) == list(range(clock.total_ticks(sols)))
