"""Tests for reactors/base.py: FlowRequest/ResourceFlow are plain, frozen
data; Reactor is abstract and cannot be instantiated directly."""

from __future__ import annotations

import pytest

from marsbar_biosim.reactors.base import FlowRequest, Reactor, ResourceFlow


def test_resource_flow_is_frozen() -> None:
    flow = ResourceFlow("CO2", 1.0, "mol")
    with pytest.raises(AttributeError):
        flow.rate = 2.0  # type: ignore[misc]


def test_flow_request_is_frozen() -> None:
    request = FlowRequest("Test_Reactor", consumes=(), produces=())
    with pytest.raises(AttributeError):
        request.reactor_name = "Other"  # type: ignore[misc]


def test_reactor_cannot_be_instantiated_directly() -> None:
    with pytest.raises(TypeError):
        Reactor()  # type: ignore[abstract]
