"""XSD validation of generated BioSim configuration XML.

**This is the only schema check in the pipeline that reports anything.** BioSim
configures a validating parser and then installs `new DefaultHandler()` as its
error handler (`BiosimInitializer.java:74`), and `DefaultHandler.error()` is an
empty method -- only `fatalError()` (malformed XML) propagates. A config that
violates the schema is therefore accepted by the server without complaint and
runs as whatever partial configuration survived parsing. Validating here, before
`POST /start`, is what turns a silent misconfiguration into an exception.

`lxml` rather than `xmllint`: `xmllint` is not installed on the team's machines
despite being pre-approved in `.claude/settings.json`, whereas `lxml` ships
binary wheels and needs no system toolchain. It also handles the
`xsi:type="EVAActivityType"` substitution that EVA activities depend on.
"""

from __future__ import annotations

import functools
from pathlib import Path

from lxml import etree

_SCHEMA_PATH = Path(__file__).resolve().parents[3] / "etc" / "schema" / "BiosimInitSchema.xsd"
"""`marsbar/marsbar_biosim/config/validate.py` -> repo root -> `etc/schema/`.

Validating against the fork's own schema rather than a vendored copy is
deliberate: upstream `scottbell/biosim` is still active, and a stale duplicate
would pass while the server rejected the same document.
"""


class ConfigValidationError(Exception):
    """Generated XML does not satisfy `etc/schema/BiosimInitSchema.xsd`.

    Distinct from `client.BioSimError`: this is a local, build-time failure
    caught before anything is sent to a server.
    """


def schema_path() -> Path:
    """Absolute path to the BioSim init schema this validator checks against."""
    if not _SCHEMA_PATH.is_file():
        raise ConfigValidationError(
            f"BioSim schema not found at {_SCHEMA_PATH}; expected the upstream Java tree "
            "alongside marsbar/"
        )
    return _SCHEMA_PATH


@functools.lru_cache(maxsize=1)
def _schema() -> etree.XMLSchema:
    """Parse the XSD once. It pulls in ~28 included files, so caching matters
    when a test suite validates many candidate configs."""
    return etree.XMLSchema(etree.parse(str(schema_path())))


def validate_against_schema(xml_text: str) -> None:
    """Raise `ConfigValidationError` unless `xml_text` satisfies the schema.

    Reports *every* violation, not just the first: a config with a misordered
    child sequence usually trips several related assertions, and seeing them
    together is what makes the ordering mistake obvious.
    """
    try:
        document = etree.fromstring(xml_text.encode("utf-8"))
    except etree.XMLSyntaxError as exc:
        raise ConfigValidationError(f"generated XML is not well-formed: {exc}") from exc

    schema = _schema()
    if not schema.validate(document):
        raise ConfigValidationError(
            f"generated XML failed schema validation against {schema_path().name}:\n"
            f"{schema.error_log}"
        )
