"""Build spec step 4's gate, as a re-runnable script rather than a one-off.

    12,330 ticks. ECLSS ledger closes. Crew starves predictably.
    Zero store overflow.                          -- build spec section 8

Step 4 is the real gate: it proves config, clock and client before any reactor
stoichiometry is layered on. It was run by hand on 2026-08-06 and passed, but
nothing in the repo could repeat it, so a later change to a setpoint could
invalidate the result with no way to notice. That gap is what this closes.

WHY IT HAD TO BE RE-RUN. Three numbers the 2026-08-06 result depended on all
moved during the Rev E reconciliation, and all three are DERIVED rather than
measured:

    ogs_power_setpoint    1,100 -> 2,264 W   (OGS now feeds the methanol plant,
                                              not crew O2 demand)
    crs_power_setpoint      305 -> 0 W       (methanol plant replaces Sabatier
                                              as the hydrogen sink)
    h2_store_capacity   500,000 -> 1,050,000 mol

The interaction between the first two is the dangerous one and is exactly
CLAUDE.md guardrail 16's failure mode pointed in a new direction. `OGS` makes
hydrogen from power and water alone and never throttles itself. Under the
previous config `CRS` was the only sink and had to stay on. Now the methanol
plant is the sink -- but `marsbar_spec.py` declares it at ZERO FLOW, because
step 4 is defined as "reactors off, Injectors declared at zero". So for the
whole of this run there is no hydrogen sink at all, at roughly double the
previous production rate. `h2_store_capacity` is sized for exactly that case;
this script is what confirms the sizing is right rather than merely plausible.

Not a pytest test: it needs a live server, takes ~30 s, and `pytest.ini`
excludes integration by default. Run it directly:

    python -m marsbar_biosim.verify_step4

Rebuild the jar first (`mvn clean package`) if any Java source has changed --
`target/*.jar` does not rebuild itself.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass

from marsbar_biosim.client import BioSimClient, SimulationState, StoreModuleState
from marsbar_biosim.clock import MissionClock
from marsbar_biosim.config.marsbar_spec import build_marsbar_spec
from marsbar_biosim.config.validate import validate_against_schema
from marsbar_biosim.config.xml_builder import build_xml

MISSION_SOLS = 500.0

ACCEPTED_OVERFLOW_STORES = frozenset(
    {
        "General_Power_Store",
        "GrowBay_Power_Store",
        "PBR_Power_Store",
        "Reactor_Power_Store",
    }
)
"""The one carve-out in CLAUDE.md guardrail 7, and it is Mario's explicit call
(2026-08-06), not a convenience.

Power generation is nuclear and deliberately sized with headroom in this
project, so power-store overflow is not evidence of a mass-ledger bug the way
O2, CO2, water or food overflow would be. Every other resource is still fully
covered. Narrow, named, and not a precedent -- which is why this is a frozen
set of four exact module names rather than a substring match on "Power".
"""


@dataclass(frozen=True)
class StoreSnapshot:
    module_name: str
    level: float
    capacity: float
    overflow: float

    @property
    def is_accepted_overflow(self) -> bool:
        return self.module_name in ACCEPTED_OVERFLOW_STORES


def snapshot_stores(state: SimulationState) -> tuple[StoreSnapshot, ...]:
    return tuple(
        StoreSnapshot(
            module_name=name,
            level=module.properties.current_level,
            capacity=module.properties.current_capacity,
            overflow=module.properties.overflow,
        )
        for name, module in sorted(state.modules.items())
        if isinstance(module, StoreModuleState)
    )


@dataclass(frozen=True)
class Step4Result:
    ticks_run: int
    wall_clock_seconds: float
    stores: tuple[StoreSnapshot, ...]
    food_exhausted_tick: int | None

    @property
    def unexpected_overflow(self) -> tuple[StoreSnapshot, ...]:
        return tuple(s for s in self.stores if s.overflow > 0.0 and not s.is_accepted_overflow)

    @property
    def accepted_overflow(self) -> tuple[StoreSnapshot, ...]:
        return tuple(s for s in self.stores if s.overflow > 0.0 and s.is_accepted_overflow)

    @property
    def passed(self) -> bool:
        """Every gate criterion except the ECLSS ledger, which is read from the
        printed store trace rather than asserted numerically here."""
        return not self.unexpected_overflow and self.food_exhausted_tick is not None


def run(host: str, port: int, sample_every: int) -> Step4Result:
    clock = MissionClock()
    total_ticks = clock.total_ticks(MISSION_SOLS)

    spec = build_marsbar_spec(clock)
    xml = build_xml(spec)
    # The only check in the pipeline that catches a malformed config: BioSim
    # accepts invalid XML silently and ignores what it does not understand
    # (CLAUDE.md guardrail 13).
    validate_against_schema(xml)

    client = BioSimClient(base_url=f"http://{host}:{port}")
    sim_id = client.start(xml)

    started = time.monotonic()
    food_exhausted_tick: int | None = None
    for tick in range(total_ticks):
        client.tick(sim_id)
        if tick % sample_every == 0 or tick == total_ticks - 1:
            state = client.get_state(sim_id)
            food = state.modules.get("Food_Store")
            if (
                food_exhausted_tick is None
                and isinstance(food, StoreModuleState)
                and food.properties.current_level <= 0.0
            ):
                food_exhausted_tick = tick
            print(
                f"  tick {tick:>6}/{total_ticks}  sol {clock.tick_to_sol(tick):>6.1f}  "
                f"food {_level(state, 'Food_Store'):>9.1f} kg  "
                f"H2 {_level(state, 'H2_Store'):>10.1f} mol  "
                f"O2 {_level(state, 'O2_Store'):>9.1f} mol  "
                f"CO2 {_level(state, 'CO2_Store'):>8.1f} mol",
                flush=True,
            )

    elapsed = time.monotonic() - started
    return Step4Result(
        ticks_run=total_ticks,
        wall_clock_seconds=elapsed,
        stores=snapshot_stores(client.get_state(sim_id)),
        food_exhausted_tick=food_exhausted_tick,
    )


def _level(state: SimulationState, module_name: str) -> float:
    module = state.modules.get(module_name)
    return module.properties.current_level if isinstance(module, StoreModuleState) else float("nan")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8009)
    parser.add_argument(
        "--sample-every",
        type=int,
        default=500,
        help="ticks between progress samples; the final state is always read",
    )
    args = parser.parse_args(argv)

    print(f"STEP 4 GATE -- {MISSION_SOLS:.0f} sols against {args.host}:{args.port}")
    result = run(args.host, args.port, args.sample_every)

    print(f"\nran {result.ticks_run} ticks in {result.wall_clock_seconds:.1f} s")
    print("\nfinal stores:")
    for store in result.stores:
        flag = ""
        if store.overflow > 0.0:
            flag = "  <- OVERFLOW (accepted)" if store.is_accepted_overflow else "  <- OVERFLOW"
        print(
            f"  {store.module_name:<24}{store.level:>14.1f} /{store.capacity:>12.0f}"
            f"  overflow {store.overflow:>12.1f}{flag}"
        )

    print("\ngate:")
    print(f"  ticks completed          {result.ticks_run == 12330}")
    starve = result.food_exhausted_tick
    print(
        "  crew starves predictably "
        + (f"True  (Food_Store empty by tick {starve})" if starve is not None else "False")
    )
    print(f"  zero unexpected overflow {not result.unexpected_overflow}")
    if result.accepted_overflow:
        names = ", ".join(s.module_name for s in result.accepted_overflow)
        print(f"    accepted power overflow: {names}")
    for store in result.unexpected_overflow:
        print(f"    UNEXPECTED: {store.module_name} overflowed by {store.overflow:.1f}")

    print(f"\nSTEP 4 {'PASS' if result.passed else 'FAIL'}")
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
