"""BioSim configuration: typed mission topology -> schema-valid BioSim XML.

BioSim accepts XML **only** at `POST /api/simulation/start`; there is no API to
add a module afterwards (CLAUDE.md guardrail 5). Everything MARSBAR might ever
need therefore has to be declared up front, which makes this package the single
place where the mission's physical topology is decided.

Three modules, in dependency order:

- `spec.py` -- frozen dataclasses describing a mission topology, independent of
  XML.
- `xml_builder.py` -- `build_xml(spec)`, the only code that knows BioSim's
  element names and their schema-mandated ordering.
- `validate.py` -- `validate_against_schema(xml)`, a real XSD check via `lxml`.
- `marsbar_spec.py` -- `build_marsbar_spec(clock)`, MARSBAR's actual topology.
"""

from marsbar_biosim.config.marsbar_spec import build_marsbar_spec
from marsbar_biosim.config.spec import (
    BiomassPSSpec,
    CrewGroupSpec,
    CrewPersonSpec,
    EnvironmentSpec,
    FlowModuleSpec,
    FlowSpec,
    MissionSpec,
    MoleInitialization,
    PercentageInitialization,
    PowerBusSpec,
    ScheduleActivity,
    ShelfSpec,
    StoreSpec,
)
from marsbar_biosim.config.validate import ConfigValidationError, validate_against_schema
from marsbar_biosim.config.xml_builder import (
    ConfigBuildError,
    DuplicateModuleNameError,
    UnknownModuleReferenceError,
    build_xml,
)

__all__ = [
    "BiomassPSSpec",
    "ConfigBuildError",
    "ConfigValidationError",
    "CrewGroupSpec",
    "CrewPersonSpec",
    "DuplicateModuleNameError",
    "EnvironmentSpec",
    "FlowModuleSpec",
    "FlowSpec",
    "MissionSpec",
    "MoleInitialization",
    "PercentageInitialization",
    "PowerBusSpec",
    "ScheduleActivity",
    "ShelfSpec",
    "StoreSpec",
    "UnknownModuleReferenceError",
    "build_marsbar_spec",
    "build_xml",
    "validate_against_schema",
]
