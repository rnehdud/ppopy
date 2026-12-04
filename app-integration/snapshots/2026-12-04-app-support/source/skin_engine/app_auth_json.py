"""Strict JSON decoder for disabled app authentication route contracts."""

from __future__ import annotations

import json
from typing import Any


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate request field")
        value[key] = item
    return value


def _reject_constant(_value: str) -> None:
    raise ValueError("invalid JSON constant")


def parse_auth_json(body: str) -> Any:
    """Reject ambiguous object keys and non-standard JSON constants."""
    return json.loads(
        body,
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
    )
