"""Tests for balance.py's check_closure(): the actual step-5 gate ("each
reactor passes closure standalone") is exercised here and in each reactor's
own test module, which calls check_closure() on real step() output."""

from __future__ import annotations

import pytest

from marsbar_biosim.balance import (
    ClosureError,
    ClosureTolerances,
    UnknownResourceError,
    check_closure,
)
from marsbar_biosim.reactors.base import FlowRequest, ResourceFlow


def test_exactly_balanced_request_does_not_raise() -> None:
    # 1 kg dryWaste in, 1 kg food out -- trivially balanced in mass (carbon
    # and nitrogen also happen to match since it's the same resource on
    # both sides of an admittedly contrived example).
    request = FlowRequest(
        "Test",
        consumes=(ResourceFlow("DryWaste", 1.0, "kg"),),
        produces=(ResourceFlow("DryWaste", 1.0, "kg"),),
    )
    check_closure(request)


def test_mass_imbalance_raises_closure_error() -> None:
    request = FlowRequest(
        "Test",
        consumes=(ResourceFlow("DryWaste", 1.0, "kg"),),
        produces=(ResourceFlow("DryWaste", 0.5, "kg"),),
    )
    with pytest.raises(ClosureError, match="mass"):
        check_closure(request)


def test_carbon_imbalance_raises_even_when_mass_matches() -> None:
    # Same total mass (1 kg), but CO2 (27% C) in vs an equal mass of a
    # carbon-free gas out -- mass closes, carbon does not.
    request = FlowRequest(
        "Test",
        consumes=(ResourceFlow("CO2", 1.0, "kg"),),
        produces=(ResourceFlow("O2", 1.0, "kg"),),
    )
    with pytest.raises(ClosureError, match="carbon"):
        check_closure(request)


def test_power_flows_are_excluded_from_the_ledger() -> None:
    # Wildly unbalanced in "mass" (power has none), but Power is not a
    # matter resource -- must not raise.
    request = FlowRequest(
        "Test",
        consumes=(ResourceFlow("Power", 500.0, "kg"),),
        produces=(),
    )
    check_closure(request)


def test_mol_to_kg_conversion_closes_across_units() -> None:
    # 1 mol CO2 (44.009e-3 kg) in, matched exactly in kg on the other side.
    request = FlowRequest(
        "Test",
        consumes=(ResourceFlow("CO2", 1.0, "mol"),),
        produces=(ResourceFlow("CO2", 0.044009, "kg"),),
    )
    check_closure(request)


def test_unknown_resource_type_raises_loudly_not_silently_skipped() -> None:
    request = FlowRequest(
        "Test",
        consumes=(ResourceFlow("Unobtainium", 1.0, "kg"),),
        produces=(),
    )
    with pytest.raises(UnknownResourceError):
        check_closure(request)


def test_solid_resource_with_mol_units_raises() -> None:
    # DryWaste has no molar mass -- using "mol" for it is a reactor bug,
    # not something to quietly reinterpret as kg.
    request = FlowRequest(
        "Test",
        consumes=(ResourceFlow("DryWaste", 1.0, "mol"),),
        produces=(),
    )
    with pytest.raises(UnknownResourceError):
        check_closure(request)


def test_tight_tolerance_catches_a_1_percent_mismatch_loose_tolerance_does_not() -> None:
    request = FlowRequest(
        "Test",
        consumes=(ResourceFlow("DryWaste", 1.0, "kg"),),
        produces=(ResourceFlow("DryWaste", 1.01, "kg"),),
    )
    with pytest.raises(ClosureError):
        check_closure(request, ClosureTolerances(relative=1e-4))
    check_closure(request, ClosureTolerances(relative=0.05))


def test_absolute_floor_guards_a_near_zero_request() -> None:
    # Both sides are ~0 -- relative tolerance alone (0 * anything = 0) would
    # reject any nonzero difference no matter how tiny; the absolute floor
    # is what makes an empty-store tick's all-zero FlowRequest pass cleanly.
    request = FlowRequest(
        "Test",
        consumes=(ResourceFlow("DryWaste", 0.0, "kg"),),
        produces=(ResourceFlow("DryWaste", 1e-9, "kg"),),
    )
    check_closure(request, ClosureTolerances(relative=1e-3, absolute_floor_kg=1e-6))
