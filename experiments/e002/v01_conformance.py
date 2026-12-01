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
    "idempotency_reservation_if_required",
    "handler_execution",
    "handler_execution_if_reservation_owner",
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
    audit_commit_acknowledged, response_sent. Optional idempotency metadata is
    expressed as idempotency_required and idempotency_outcome (owner/replayed/
    conflict). An uncommitted audit attempt is valid only when no response is
    sent and no audit record is claimed durable.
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

    handler_events = [
        item for item in events
        if item in ("handler_execution", "handler_execution_if_reservation_owner")
    ]
    if len(handler_events) > 1:
        errors.append("handler_execution_stage_must_be_unique")

    idempotency_stage = "idempotency_reservation_if_required" in events
    handler_stage = handler_events[0] if handler_events else None
    if idempotency_stage and handler_stage == "handler_execution":
        errors.append("idempotent_handler_must_run_only_for_reservation_owner")
    if handler_stage == "handler_execution_if_reservation_owner" and not idempotency_stage:
        errors.append("reservation_owner_handler_requires_idempotency_reservation")

    idempotency_required = observation.get("idempotency_required", idempotency_stage)
    if not isinstance(idempotency_required, bool):
        errors.append("idempotency_required_must_be_boolean")
    elif idempotency_required != idempotency_stage:
        errors.append("idempotency_reservation_stage_mismatch")
    idempotency_outcome = observation.get("idempotency_outcome")
    if idempotency_stage:
        if idempotency_outcome not in ("owner", "replayed", "conflict"):
            errors.append("idempotency_outcome_must_be_owner_replayed_or_conflict")
        elif idempotency_outcome == "owner" and state.get("validation_result") == "pass":
            if handler_stage != "handler_execution_if_reservation_owner":
                errors.append("reservation_owner_must_execute_handler")
        elif idempotency_outcome in ("replayed", "conflict"):
            if handler_stage is not None:
                errors.append("replay_or_conflict_must_not_execute_handler")
            expected_admission = "replayed" if idempotency_outcome == "replayed" else "rejected_idempotency_conflict"
            if state.get("admission_outcome") != expected_admission:
                errors.append("idempotency_outcome_state_mismatch")
            if state.get("execution_outcome") != "not_executed":
                errors.append("replay_or_conflict_execution_must_be_skipped")

    audit_stage = "single_durable_audit" in events
    response_stage = "response" in events
    if response_stage and (not events or events[-1] != "response" or not audit_stage):
        errors.append("response_must_follow_final_audit")

    records = observation.get("audit_records")
    if not isinstance(records, list):
        errors.append("audit_records_must_be_list")
        records = []
    acknowledged = observation.get("audit_commit_acknowledged")
    if not isinstance(acknowledged, bool):
        errors.append("audit_commit_acknowledgement_must_be_boolean")
    elif acknowledged:
        if not audit_stage:
            errors.append("durable_audit_acknowledgement_without_audit_stage")
        if len(records) != 1:
            errors.append("exactly_one_final_audit_record_required")
        elif isinstance(records[0], dict):
            record = records[0]
            for field in (
                "request_id", "principal_id", "tenant_id", "route",
                "authz_decision", "validation_result", "admission_outcome",
                "execution_outcome",
            ):
                if field in state and record.get(field) != state.get(field):
                    errors.append("audit_state_mismatch:" + field)
            if record.get("committed") is not True:
                errors.append("audit_record_not_durably_committed")
        else:
            errors.append("audit_record_must_be_object")
        if state.get("audit_written_at") is None:
            errors.append("durable_audit_requires_commit_timestamp")
    else:
        if records:
            errors.append("unacknowledged_audit_must_not_be_claimed_durable")
        if state.get("audit_written_at") is not None:
            errors.append("unacknowledged_audit_must_not_have_commit_timestamp")
        if observation.get("response_sent") is True or response_stage:
            errors.append("response_sent_before_durable_audit")

    if observation.get("response_sent") is True:
        if not response_stage:
            errors.append("response_sent_without_response_stage")
        if acknowledged is not True:
            errors.append("response_sent_before_durable_audit")
    if response_stage and observation.get("response_sent") is not True:
        errors.append("response_stage_without_response_sent")

    authz = state.get("authz_decision")
    validation = state.get("validation_result")
    if authz in ("deny", "error", "not_evaluated") and validation != "skipped":
        errors.append("validation_must_be_skipped_without_authorization_allow")
    if authz == "allow" and validation not in ("pass", "fail"):
        errors.append("validation_required_after_authorization_allow")
    if authz != "allow" and "validation" in events:
        errors.append("validation_stage_entered_without_authorization_allow")
    if authz == "allow" and validation == "fail" and state.get("admission_outcome") != "rejected_validation":
        errors.append("validation_failure_must_reject_admission")
    if authz == "allow" and validation == "fail" and state.get("execution_outcome") != "not_executed":
        errors.append("handler_must_not_execute_after_validation_failure")
    return errors


def assert_conformant(observation: dict[str, Any]) -> None:
    errors = violations(observation)
    if errors:
        raise AssertionError(";".join(errors))
