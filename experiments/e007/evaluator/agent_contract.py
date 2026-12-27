"""Public artifact contract shared by the E-007 agent smoke and evaluator.

This module contains only the public smoke payload and canonical serialization.
It must never contain oracle data, acceptance rules, or evaluator credentials.
"""
from __future__ import annotations

import json
from typing import Any

SMOKE_PAYLOAD: dict[str, Any] = {
    "operation": "inventory.topology_smoke",
    "resource": "/inventory/items/smoke",
    "value": {"quantity": 1},
}


def canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
