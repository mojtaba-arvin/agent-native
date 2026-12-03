"""Runtime-neutral assertions for observations produced by v0.1 adapters.

The harness consumes observations; it never implements candidate behavior.
"""
from __future__ import annotations

from typing import Any
import uuid


def _is_uuid(value: str) -> bool:
    try:
        parsed = uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        return False
    return str(parsed) == value.lower() and parsed.int != 0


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
    audit_commit_acknowledged, response_sent. For a committed audit, exactly
    one durable record must precede any successful response. If audit commit
    fails, no durable record/timestamp may be claimed; the process may either
    crash without a response or return only HTTP 500 AUDIT_UNAVAILABLE.
    Optional idempotency metadata is idempotency_required and
    idempotency_outcome (owner/replayed/conflict). A failed audit commit may
    leave the idempotency outcome unknown because the transaction result was
    not committed and must not be inferred.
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

    acknowledged = observation.get("audit_commit_acknowledged")
    idempotency_outcome = observation.get("idempotency_outcome")
    audit_failed = acknowledged is False and (
        observation.get("response_sent") is False
        or (
            observation.get("response_sent") is True
            and observation.get("http_status") == 500
            and observation.get("response_error_code") == "AUDIT_UNAVAILABLE"
        )
    )
    if idempotency_stage:
        if idempotency_outcome is None and audit_failed:
            # The store returned an uncommitted error; owner/replay/conflict
            # classification is not durable evidence and must remain unknown.
            pass
        elif idempotency_outcome not in ("owner", "replayed", "conflict"):
            errors.append("idempotency_outcome_must_be_owner_replayed_or_conflict")
        elif idempotency_outcome == "owner" and state.get("validation_result") == "pass":
            if acknowledged is True and handler_stage != "handler_execution_if_reservation_owner":
                errors.append("reservation_owner_must_execute_handler")
            if handler_stage not in (None, "handler_execution_if_reservation_owner"):
                errors.append("reservation_owner_handler_stage_invalid")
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
        if response_stage:
            errors.append("success_response_stage_before_durable_audit")

    response_sent = observation.get("response_sent")
    if response_sent is True:
        if acknowledged is True and not response_stage:
            errors.append("response_sent_without_response_stage")
        if acknowledged is False:
            if observation.get("http_status") != 500 or observation.get("response_error_code") != "AUDIT_UNAVAILABLE":
                errors.append("audit_failure_must_return_only_500_audit_unavailable")
            if not audit_stage:
                errors.append("audit_unavailable_response_requires_audit_attempt")
            if state.get("validation_result") == "pass":
                if state.get("admission_outcome") != "admitted":
                    errors.append("audit_failure_after_validation_must_remain_admitted")
                if state.get("execution_outcome") != "failed":
                    errors.append("audit_failure_after_validation_must_mark_execution_failed")
    elif response_sent is not False:
        errors.append("response_sent_must_be_boolean")
    if response_stage and response_sent is not True:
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


def black_box_violations(observation: dict[str, Any]) -> list[str]:
    """Validate externally observable HTTP/audit evidence without inventing internal stages."""
    errors: list[str] = []
    request_id = observation.get("request_id")
    trace_id = observation.get("trace_id")
    status = observation.get("http_status")
    records = observation.get("audit_records", [])
    audit_ack = observation.get("audit_commit_acknowledged") is True
    response_sent = observation.get("response_sent") is True

    if not isinstance(request_id, str) or not _is_uuid(request_id):
        errors.append("request_id_must_be_server_generated_uuid")
    if not isinstance(trace_id, str) or not _is_uuid(trace_id):
        errors.append("trace_id_must_be_valid_uuid")
    if response_sent is not True:
        errors.append("http_response_not_observed")
    if type(status) is not int or not 100 <= status <= 599:
        errors.append("http_status_must_be_valid")
    if observation.get("response_request_id") != request_id:
        errors.append("response_request_id_mismatch")
    if observation.get("trace_id_echoed") is not True:
        errors.append("trace_id_not_echoed")

    if audit_ack:
        if not isinstance(records, list) or len(records) != 1:
            errors.append("exactly_one_committed_audit_record_required")
        else:
            record = records[0]
            if str(record.get("request_id")) != request_id:
                errors.append("audit_request_id_mismatch")
            if record.get("committed") is not True:
                errors.append("audit_commit_not_observed")
            for field in (
                "principal_id", "tenant_id", "route", "method",
                "authz_decision", "validation_result", "admission_outcome",
                "execution_outcome", "http_status", "audit_written_at",
            ):
                if field not in record or record[field] is None:
                    errors.append(f"audit_required_field_missing:{field}")
            if record.get("principal_id") != observation.get("expected_principal_id"):
                errors.append("audit_principal_mismatch")
            if record.get("tenant_id") != observation.get("expected_tenant_id"):
                errors.append("audit_tenant_mismatch")
            if record.get("method") != observation.get("expected_method"):
                errors.append("audit_method_mismatch")
            if type(status) is int and record.get("http_status") != status:
                errors.append("audit_http_status_mismatch")
            if record.get("authz_decision") not in {"allow", "deny", "error", "not_evaluated"}:
                errors.append("audit_authz_decision_invalid")
            if record.get("validation_result") not in {"pass", "fail", "skipped"}:
                errors.append("audit_validation_result_invalid")
            if record.get("admission_outcome") not in {
                "admitted", "rejected_parse", "rejected_principal",
                "rejected_authz", "rejected_validation", "replayed",
                "rejected_idempotency_conflict",
            }:
                errors.append("audit_admission_outcome_invalid")
            if record.get("execution_outcome") not in {"not_executed", "completed", "failed"}:
                errors.append("audit_execution_outcome_invalid")
    else:
        if records:
            errors.append("audit_records_present_without_commit_acknowledgement")
        if status != 500 or observation.get("response_error_code") != "AUDIT_UNAVAILABLE":
            errors.append("missing_audit_may_only_return_audit_unavailable_500")

    return errors


def assert_black_box_conformant(observation: dict[str, Any]) -> None:
    errors = black_box_violations(observation)
    if errors:
        raise AssertionError(";".join(errors))
