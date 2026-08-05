"""Generic enforcement of build spec section 5 standard 2 ("no magic numbers"):
every physical constant in `data/*.yaml` must carry `value`, `units`, and
`source`, where `source` is a real citation or the literal `ASSUMPTION` plus a
stated rationale.

Written against the first `data/*.yaml` file (`mission_constants.yaml`) but
scans the whole directory, so it keeps checking every later file
(`crew_calibration.yaml`, `stream_composition.yaml`, `reactor_params.yaml`, ...)
without modification.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

_DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def _yaml_files() -> list[Path]:
    return sorted(_DATA_DIR.glob("*.yaml"))


@pytest.mark.parametrize("path", _yaml_files(), ids=lambda p: p.name)
def test_every_entry_has_value_units_source(path: Path) -> None:
    with path.open("r", encoding="utf-8") as f:
        document = yaml.safe_load(f)

    assert isinstance(document, dict), f"{path.name}: top level must be a mapping"

    for name, entry in document.items():
        _assert_entry_is_sourced(path, name, entry)


def _assert_entry_is_sourced(path: Path, name: str, entry: Any) -> None:
    assert isinstance(entry, dict), f"{path.name}: entry {name!r} must be a mapping"

    assert "value" in entry, f"{path.name}: entry {name!r} is missing 'value'"
    assert isinstance(
        entry["value"], (int, float)
    ), f"{path.name}: entry {name!r}.value must be numeric"

    assert "units" in entry, f"{path.name}: entry {name!r} is missing 'units'"
    assert (
        isinstance(entry["units"], str) and entry["units"].strip()
    ), f"{path.name}: entry {name!r}.units must be a non-empty string"

    assert "source" in entry, f"{path.name}: entry {name!r} is missing 'source'"
    source = entry["source"]
    assert (
        isinstance(source, str) and source.strip()
    ), f"{path.name}: entry {name!r}.source must be a non-empty string"

    stripped = source.strip()
    if stripped.upper().startswith("ASSUMPTION"):
        rationale = stripped[len("ASSUMPTION") :].lstrip(":").strip()
        assert rationale, f"{path.name}: entry {name!r}.source is 'ASSUMPTION' with no rationale"


def test_at_least_one_data_file_exists() -> None:
    assert _yaml_files(), f"no data/*.yaml files found under {_DATA_DIR}"
