"""Stable D-0015/T02 failure-assertion registry and fail-closed result validation."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

EXPECTED_SUITE_ID = "D-0015/T02/failure-semantics-v1"
SUITE_EXECUTOR_READY = False
EXPECTED_ASSERTION_IDS = (
    "deadline_expiry",
    "overload_backpressure",
    "cancellation_acknowledgement",
    "worker_crash_lease_reclaim",
    "retry_exhaustion",
    "idempotent_replay",
    "outbox_publish_before_ack",
    "inbox_deduplication",
    "tenant_data_integrity",
)


def load_registry(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    registry = json.loads(raw)
    if not isinstance(registry, dict) or isinstance(registry.get("schema_version"), bool) or registry.get("schema_version") != 1:
        raise ValueError("failure_assertion_registry_schema_mismatch")
    if registry.get("suite_id") != EXPECTED_SUITE_ID or registry.get("decision_rule") != "D-0015/T02":
        raise ValueError("failure_assertion_registry_identity_mismatch")
    assertions = registry.get("assertions")
    if not isinstance(assertions, list):
        raise ValueError("failure_assertion_registry_assertions_missing")
    ids = [item.get("id") for item in assertions if isinstance(item, dict)]
    if len(ids) != len(assertions) or tuple(ids) != EXPECTED_ASSERTION_IDS:
        raise ValueError("failure_assertion_registry_id_set_or_order_mismatch")
    if any(not isinstance(item.get("requirement"), str) or not item["requirement"].strip() for item in assertions):
        raise ValueError("failure_assertion_registry_requirement_missing")
    return registry, hashlib.sha256(raw).hexdigest()


def unmeasured_results(registry: dict[str, Any], reason: str) -> list[dict[str, str]]:
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("unmeasured_failure_assertion_reason_required")
    return [
        {"id": item["id"], "status": "unmeasured", "reason": reason}
        for item in registry["assertions"]
    ]


def summarize_results(
    registry: dict[str, Any], expected_sha256: str, results: list[dict[str, Any]]
) -> dict[str, Any]:
    if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("failure_assertion_set_sha256_invalid")
    if not isinstance(results, list):
        raise ValueError("failure_assertion_results_must_be_a_list")
    ids = [item.get("id") for item in results if isinstance(item, dict)]
    expected_ids = [item["id"] for item in registry["assertions"]]
    if len(ids) != len(results) or ids != expected_ids:
        raise ValueError("failure_assertion_results_do_not_match_registered_set")
    allowed = {"pass", "fail", "unmeasured"}
    for result in results:
        status = result.get("status")
        if not isinstance(status, str) or status not in allowed:
            raise ValueError("failure_assertion_result_status_invalid")
        if status in {"pass", "fail"}:
            evidence_ref = result.get("evidence_ref")
            if not isinstance(evidence_ref, str) or not evidence_ref.strip():
                raise ValueError("measured_failure_assertion_requires_evidence_ref")
        if status == "unmeasured":
            reason = result.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("unmeasured_failure_assertion_requires_reason")
    passed = sum(result["status"] == "pass" for result in results)
    failed = sum(result["status"] == "fail" for result in results)
    unmeasured = sum(result["status"] == "unmeasured" for result in results)
    status = "fail" if failed else "unmeasured" if unmeasured else "pass"
    return {
        "failure_assertions_passed": passed,
        "failure_assertions_failed": failed,
        "failure_assertions_unmeasured": unmeasured,
        "failure_assertions_total": len(expected_ids),
        "failure_assertion_set_sha256": expected_sha256,
        "failure_assertion_status": status,
        "failure_assertion_results": results,
    }
