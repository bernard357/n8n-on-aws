"""The documentation must not drift from the schema and the rules."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DOCUMENTATION = ROOT / "documentation"
SCHEMA = json.loads((ROOT / "schema" / "n8n-on-aws.v1.json").read_text("utf-8"))
CODE_PATTERN = re.compile(r"""["']((?:S|[TLFCP])\d+)["']""")
# Strings that look like a code but are not one.
NOT_CODES = {"S3", "S256"}


def _objects(node: dict[str, Any]) -> list[dict[str, Any]]:
    """The object schemas that a node can hold: through $ref, unions and arrays."""
    found: list[dict[str, Any]] = []
    pending = [node]
    while pending:
        current = pending.pop()
        if "$ref" in current:
            pending.append(SCHEMA["$defs"][current["$ref"].split("/")[-1]])
        elif "anyOf" in current or "oneOf" in current:
            pending.extend(current.get("anyOf", []) + current.get("oneOf", []))
        elif current.get("type") == "array" and isinstance(current.get("items"), dict):
            pending.append(current["items"])
        elif "properties" in current:
            found.append(current)
    return found


def schema_keys(node: dict[str, Any] | None = None, prefix: str = "") -> set[str]:
    """Every dotted key path of the schema, such as ``database.min_acu``."""
    keys: set[str] = set()
    for obj in _objects(node or SCHEMA):
        for name, prop in obj["properties"].items():
            path = f"{prefix}{name}"
            keys.add(path)
            keys |= schema_keys(prop, f"{path}.")
    return keys


def finding_codes() -> set[str]:
    """Every finding code written as a string literal in the package."""
    codes: set[str] = set()
    for source in (ROOT / "src" / "n8n_on_aws").rglob("*.py"):
        codes |= set(CODE_PATTERN.findall(source.read_text("utf-8")))
    return codes - NOT_CODES


def test_every_schema_key_is_in_the_configuration_reference() -> None:
    page = (DOCUMENTATION / "configuration-reference.md").read_text("utf-8")
    missing = sorted(key for key in schema_keys() if f"`{key}`" not in page)
    assert not missing, f"keys missing from configuration-reference.md: {missing}"


def test_every_finding_code_is_in_the_finding_codes_page() -> None:
    page = (DOCUMENTATION / "finding-codes.md").read_text("utf-8")
    missing = sorted(code for code in finding_codes() if f"`{code}`" not in page)
    assert not missing, f"codes missing from finding-codes.md: {missing}"


def test_the_finding_codes_page_lists_no_code_that_does_not_exist() -> None:
    page = (DOCUMENTATION / "finding-codes.md").read_text("utf-8")
    listed = set(re.findall(r"^\| `((?:S|[TLFCP])\d+)` \|", page, flags=re.M))
    assert not sorted(listed - finding_codes())


def test_the_schema_walk_finds_the_nested_keys() -> None:
    keys = schema_keys()
    assert {"n8n.license.edition", "database.min_acu", "finops.usage.data_gb"} <= keys
