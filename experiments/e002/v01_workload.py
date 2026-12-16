"""Deterministic v0.1 workload schedule derived from the registered JSON spec.

This module generates test input only. It does not start or call a runtime.
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

DEFAULT_SPEC = Path(__file__).resolve().parents[2] / "experiments" / "e002" / "v01-rust-go-control-plane.json"
CYCLE_COUNTS = {
    "authorized_read": 6,
    "validate_plan": 2,
    "durable_job_admission": 1,
    "expected_denial": 1,
}
DENIAL_VARIANTS = ("missing_capability", "tenant_mismatch")


def load_spec(path: str | Path = DEFAULT_SPEC) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("workload_spec_must_be_object")
    return value



def plan_request(
    spec: dict[str, Any] | None = None,
    *,
    base_revision: str | None = None,
) -> dict[str, Any]:
    """Build the registered plan_operation request without legacy field aliases."""
    contract = spec if spec is not None else load_spec()
    operation = next(
        (item for item in contract.get("operations", []) if item.get("id") == "plan_operation"),
        None,
    )
    if not isinstance(operation, dict):
        raise ValueError("registered_plan_operation_missing")
    input_names = {
        item.get("name") for item in operation.get("inputs", [])
        if isinstance(item, dict)
    }
    if input_names != {"operation_name", "base_revision"}:
        raise ValueError("registered_plan_operation_inputs_mismatch")
    revision = base_revision if base_revision is not None else contract.get("spec_version")
    if not isinstance(revision, str) or not revision.strip():
        raise ValueError("plan_base_revision_must_be_non_empty_string")
    return {
        "method": operation.get("method"),
        "path": operation.get("path"),
        "body": {
            "operation_name": "items.create",
            "base_revision": revision,
        },
    }

def generate_schedule(
    request_count: int,
    *,
    seed: str,
    spec: dict[str, Any] | None = None,
    base_revision: str | None = None,
) -> list[dict[str, Any]]:
    """Return a seeded schedule with exact per-cycle mix and paired denials.

    A complete cycle is ten requests. The 5,000 measured requests therefore
    produce exactly 3,000/1,000/500/500 requests. Denial variants are balanced
    in every pair of cycles; an odd trailing cycle is still deterministic.
    """
    if type(request_count) is not int or request_count <= 0:
        raise ValueError("request_count_must_be_positive_integer")
    if request_count % 10:
        raise ValueError("request_count_must_be_multiple_of_ten")
    if not isinstance(seed, str) or not seed.strip():
        raise ValueError("seed_must_be_non_empty_string")

    contract = spec if spec is not None else load_spec()
    expected_mix = contract.get("workload_mix_percent")
    if expected_mix != {
        "authorized_read": 60,
        "validate_plan": 20,
        "durable_job_admission": 10,
        "expected_denial": 10,
    }:
        raise ValueError("unsupported_or_mismatched_workload_mix")
    plan = plan_request(contract, base_revision=base_revision)
    schedule_contract = contract.get("deterministic_schedule", {})
    if schedule_contract.get("cycle_counts") != CYCLE_COUNTS:
        raise ValueError("unsupported_or_mismatched_cycle_counts")
    if tuple(schedule_contract.get("expected_denial_variants", ())) != DENIAL_VARIANTS:
        raise ValueError("unsupported_or_mismatched_denial_variants")

    output: list[dict[str, Any]] = []
    cycles = request_count // 10
    for cycle in range(cycles):
        classes = [kind for kind, count in CYCLE_COUNTS.items() for _ in range(count)]
        random.Random(f"{seed}:cycle:{cycle}").shuffle(classes)
        variants = list(DENIAL_VARIANTS)
        random.Random(f"{seed}:denial-pair:{cycle // 2}").shuffle(variants)
        denial_variant = variants[cycle % 2]
        for offset, kind in enumerate(classes):
            item: dict[str, Any] = {
                "sequence": cycle * 10 + offset,
                "cycle": cycle,
                "request_class": kind,
            }
            if kind == "expected_denial":
                item["denial_variant"] = denial_variant
            elif kind == "validate_plan":
                item.update(plan)
            output.append(item)

    counts = Counter(item["request_class"] for item in output)
    expected_counts = {kind: request_count * pct // 100 for kind, pct in expected_mix.items()}
    if dict(counts) != expected_counts:
        raise AssertionError("generated_schedule_does_not_match_registered_mix")
    return output


def write_schedule(path: str | Path, request_count: int, *, seed: str) -> None:
    payload = {
        "spec_id": load_spec()["spec_id"],
        "seed": seed,
        "request_count": request_count,
        "schedule": generate_schedule(request_count, seed=seed),
    }
    Path(path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
