"""Runtime-neutral assertions for observations produced by v0.1 adapters.

The harness consumes observations; it never implements candidate behavior.
"""
from __future__ import annotations

from typing import Any

STAGE_ORDER = (
    "bounded_parse",
    "principal_resolution",
    "authorization",
    "validation",
    "handler_execution",
    "single_durable_audit",
    "response",
)

STATE_FIELDS = (
    "request_id",
    "principal_id",
    "tenant_id",
    "route",
    "authz_decision",
    "validation_result",
    "admission_outcome",
    "execution_outcome",
    "audit_written_at",
)


def violations(observation: dict[str, Any]) -> list[str]:
    """Return contract violations for one captured request.

    Required observation shape: state, stage_events, audit_records,
    audit_commit_acknowledged, response_sent. Stage events are stage names in
    the order actually entered; skipped stages must not appear.
    """
    errors: list[str] = []
    if not isinstance(observation, dict):
        return ["observation_must_be_object"]
    state = observation.get("state")
    if not isinstance(state, dict):
        return ["state_must_be_object"]
    missing = [field for field in STATE_FIELDS if field not in state]
    if missing:
        errors.append("state_missing_fields:" + ",".join(missing))

    events = observation.get("stage_events")
    if not isinstance(events, list) or any(not isinstance(item, str) for item in events):
        errors.append("stage_events_must_be_string_list")
        events = []
    positions = [STAGE_ORDER.index(item) for item in events if item in STAGE_ORDER]
    if len(positions) != len(events):
        errors.append("stage_events_contains_unknown_stage")
    if positions != sorted(positions) or len(positions) != len(set(positions)):
        errors.append("request_lifecycle_order_invalid")
    if "response" in events and (
        not events or events[-1] != "response" or "single_durable_audit" not in events
    ):
        errors.append("response_must_follow_final_audit")

    records = observation.get("audit_records")
    if not isinstance(records, list) or len(records) != 1:
        errors.append("exactly_one_final_audit_record_required")
        records = []
    if records and isinstance(records[0], dict):
        record = records[0]
        for field in ("request_id", "principal_id", "tenant_id", "route",
                      "authz_decision", "validation_result", "admission_outcome",
                      "execution_outcome"):
            if field in state and record.get(field) != state.get(field):
                errors.append("audit_state_mismatch:" + field)
        if record.get("committed") is not True:
            errors.append("audit_record_not_durably_committed")
    elif records:
        errors.append("audit_record_must_be_object")

    if observation.get("audit_commit_acknowledged") is not True:
        errors.append("audit_commit_acknowledgement_required_before_response")
    if observation.get("response_sent") is True and "response" not in events:
        errors.append("response_sent_without_response_stage")
    if observation.get("response_sent") is True and observation.get("audit_commit_acknowledged") is not True:
        errors.append("response_sent_before_durable_audit")

    authz = state.get("authz_decision")
    validation = state.get("validation_result")
    if authz in ("deny", "error", "not_evaluated") and validation != "skipped":
        errors.append("validation_must_be_skipped_without_authorization_allow")
    if authz == "allow" and validation not in ("pass", "fail"):
        errors.append("validation_required_after_authorization_allow")
    if authz == "deny" and "validation" in events:
        errors.append("validation_stage_entered_after_authorization_deny")
    if authz == "allow" and validation == "fail" and state.get("admission_outcome") != "rejected_validation":
        errors.append("validation_failure_must_reject_admission")
    if authz == "allow" and validation == "fail" and state.get("execution_outcome") != "not_executed":
        errors.append("handler_must_not_execute_after_validation_failure")
    if state.get("audit_written_at") is None and observation.get("response_sent") is True:
        errors.append("successful_response_without_audit_timestamp")
    return errors


def assert_conformant(observation: dict[str, Any]) -> None:
    errors = violations(observation)
    if errors:
        raise AssertionError(";".join(errors))
