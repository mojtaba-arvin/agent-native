#!/usr/bin/env python3
"""Fail-closed validation of owner-authorized M3 evaluator Gateway dispatches."""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

GATEWAY_REPOSITORY = "mojtaba-arvin/github-agent-gateway"
TARGET_REPOSITORY = "mojtaba-arvin/agent-native"
OWNER_ID = 6056661
OWNER_LOGIN = "mojtaba-arvin"
GATEWAY_BOT_LOGINS = {"github-actions[bot]", "mojtaba-repository-automation[bot]"}
GATEWAY_APP_LOGIN = "mojtaba-repository-automation[bot]"
REQUEST_PREFIX = "gateway-request:v1"
RESULT_PREFIX = "gateway-result:v1"


class GatewayAuthorizationError(ValueError):
    """Stable, non-sensitive authorization failure."""


def _is_true(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _is_false(value: Any) -> bool:
    return value is False or (isinstance(value, str) and value.strip().lower() == "false")


def _positive_int(value: Any) -> int:
    if isinstance(value, bool):
        raise GatewayAuthorizationError("gateway_source_issue_number_invalid")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as error:
        raise GatewayAuthorizationError("gateway_source_issue_number_invalid") from error
    if parsed < 1:
        raise GatewayAuthorizationError("gateway_source_issue_number_invalid")
    return parsed


def _parse_request(body: Any) -> dict[str, Any]:
    if not isinstance(body, str) or not body.startswith(REQUEST_PREFIX):
        raise GatewayAuthorizationError("gateway_request_prefix_invalid")
    try:
        document = json.loads(body[len(REQUEST_PREFIX):].strip())
    except json.JSONDecodeError as error:
        raise GatewayAuthorizationError("gateway_request_json_invalid") from error
    if not isinstance(document, dict):
        raise GatewayAuthorizationError("gateway_request_json_invalid")
    return document


def _validate_result_comment(
    comments: list[dict[str, Any]], request_id: str, workflow_run_id: str
) -> str:
    """Accept the current Gateway v1 result envelope and the legacy read-back shape."""
    expected_path = f"/repos/{TARGET_REPOSITORY}/actions/workflows/m3-evaluator.yml/dispatches"
    expected_readback = re.compile(rf"/repos/{re.escape(TARGET_REPOSITORY)}/actions/runs/([0-9]+)")

    def readback_id(evidence: Any, *, observations: set[str], current_protocol: bool) -> str | None:
        if not isinstance(evidence, list):
            return None
        dispatches = [
            item for item in evidence
            if isinstance(item, dict)
            and item.get("method") == "POST"
            and item.get("path") == expected_path
            and item.get("accepted") is True
            and item.get("outcome") == "accepted"
            and item.get("http_status") in {200, 204}
            and (item.get("retry_safe") is False if current_protocol else item.get("retry_safe", False) is False)
        ]
        if len(dispatches) != 1:
            return None
        readbacks = dispatches[0].get("readbacks")
        if not isinstance(readbacks, list):
            return None
        target_ids = []
        for readback in readbacks:
            if not isinstance(readback, dict):
                continue
            match = expected_readback.fullmatch(str(readback.get("path", "")))
            if (
                match
                and readback.get("method") == "GET"
                and readback.get("http_status") == 200
                and readback.get("observation") in observations
                and (
                    re.fullmatch(r"[0-9a-f]{64}", str(readback.get("response_sha256", "")))
                    if current_protocol else
                    (readback.get("response_sha256") is None or re.fullmatch(r"[0-9a-f]{64}", str(readback.get("response_sha256", ""))))
                )
            ):
                target_ids.append(match.group(1))
        return target_ids[0] if len(target_ids) == 1 else None

    for comment in comments:
        if not isinstance(comment, dict):
            continue
        user = comment.get("user")
        body = comment.get("body")
        if not isinstance(user, dict) or user.get("login") not in GATEWAY_BOT_LOGINS:
            continue
        if not isinstance(body, str) or not body.startswith(RESULT_PREFIX):
            continue
        if user.get("login") == "github-actions[bot]" and f"Gateway App: {GATEWAY_APP_LOGIN}" not in body:
            continue
        if f"Request: {request_id}" not in body or f"Target repository: {TARGET_REPOSITORY}" not in body:
            continue

        # Current Gateway writes a structured gateway-result:v1 JSON envelope.
        if "JSON result:" in body:
            if "Status: dispatched" not in body:
                continue
            try:
                result = json.loads(body.split("JSON result:", 1)[1].strip())
            except json.JSONDecodeError:
                continue
            if not isinstance(result, dict):
                continue
            data = result.get("data")
            if (
                result.get("protocol_version") != 1
                or result.get("capability_id") != "GH-001"
                or result.get("operation") != "workflow.dispatch"
                or result.get("status") != "dispatched"
                or result.get("request_id") != request_id
                or result.get("repository") != TARGET_REPOSITORY
                or not isinstance(data, dict)
                or data.get("request_id") != request_id
                or data.get("repository") != TARGET_REPOSITORY
                or data.get("head_branch") != "main"
                or data.get("workflow_path") != ".github/workflows/m3-evaluator.yml"
                or data.get("correlation_source") != "workflow_dispatch_response"
                or not re.fullmatch(r"[0-9a-f]{40}", str(data.get("head_sha", "")))
                or not str(data.get("workflow_id", "")).isdigit()
            ):
                continue
            target_ids = readback_id(result.get("mutation_evidence"), observations={"read", "found"}, current_protocol=True)
            if target_ids is None:
                continue
            if str(data.get("run_id")) != target_ids:
                raise GatewayAuthorizationError("gateway_target_run_id_mismatch")
            if target_ids != str(workflow_run_id):
                raise GatewayAuthorizationError("gateway_target_run_id_mismatch")
            return target_ids

        # Backward compatibility for the earlier Status: ok / Mutation evidence envelope.
        if not any(status in body for status in ("Status: ok", "Status: dispatched")) or "Mutation evidence:" not in body:
            continue
        try:
            evidence_text = body.split("Mutation evidence:", 1)[1].splitlines()[0].strip()
            evidence = json.loads(evidence_text)
        except (IndexError, json.JSONDecodeError):
            continue
        target_ids = readback_id(evidence, observations={"found"}, current_protocol=False)
        if target_ids is not None:
            if target_ids != str(workflow_run_id):
                raise GatewayAuthorizationError("gateway_target_run_id_mismatch")
            return target_ids
    raise GatewayAuthorizationError("gateway_dispatch_result_not_confirmed")

def validate_gateway_dispatch(
    issue: dict[str, Any],
    comments: list[dict[str, Any]],
    *,
    request_id: str,
    source_issue_number: Any,
    requester_id: Any,
    requester_login: str,
    preregistration_id: str,
    tier: str,
    cell_id: str,
    sequence_index: Any,
    workflow_run_id: Any,
    workflow_run_attempt: Any,
    mode: str = "real-cohort",
    target_issue_number: Any = None,
    target_issue: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate the exact owner-authored, successfully applied Gateway request."""
    number = _positive_int(source_issue_number)
    if issue.get("number") != number or issue.get("state") != "closed":
        raise GatewayAuthorizationError("gateway_source_issue_state_invalid")

    user = issue.get("user")
    if (
        not isinstance(user, dict)
        or user.get("login") != OWNER_LOGIN
        or user.get("id") != OWNER_ID
        or str(requester_id) != str(OWNER_ID)
        or requester_login != OWNER_LOGIN
    ):
        raise GatewayAuthorizationError("gateway_owner_identity_invalid")

    request = _parse_request(issue.get("body"))
    if request.get("schema_version") != 1 or request.get("request_id") != request_id:
        raise GatewayAuthorizationError("gateway_request_identity_mismatch")
    if request.get("operation") != "workflow.dispatch":
        raise GatewayAuthorizationError("gateway_operation_invalid")
    target = request.get("target")
    if not isinstance(target, dict) or target.get("repository") != TARGET_REPOSITORY:
        raise GatewayAuthorizationError("gateway_target_invalid")

    params = request.get("params")
    if not isinstance(params, dict):
        raise GatewayAuthorizationError("gateway_params_invalid")
    if params.get("workflow") != "m3-evaluator.yml" or params.get("ref") != "main":
        raise GatewayAuthorizationError("gateway_workflow_target_invalid")
    if (
        params.get("request_id_input") != "gateway_request_id"
        or params.get("source_issue_number_input") != "gateway_source_issue_number"
        or params.get("actor_id_input") != "gateway_requester_id"
        or params.get("actor_login_input") != "gateway_requester_login"
        or params.get("idempotency_key") != request_id
    ):
        raise GatewayAuthorizationError("gateway_correlation_contract_invalid")

    inputs = params.get("inputs")
    if not isinstance(inputs, dict):
        raise GatewayAuthorizationError("gateway_inputs_invalid")
    if mode == "hidden-oracle-preflight":
        if (
            inputs.get("mode") != "hidden-oracle-preflight"
            or not _is_false(inputs.get("execution_authorized"))
            or str(target_issue_number) != "564"
        ):
            raise GatewayAuthorizationError("gateway_hidden_oracle_scope_mismatch")
        forbidden_inputs = {
            "tier", "cell_id", "sequence_index", "preregistration_id",
            "model_id", "model_name", "api_key", "agent_image",
        }
        if forbidden_inputs.intersection(inputs):
            raise GatewayAuthorizationError("gateway_hidden_oracle_model_scope_forbidden")
        if not isinstance(target_issue, dict):
            raise GatewayAuthorizationError("gateway_target_issue_missing")
        target_user = target_issue.get("user")
        target_labels = target_issue.get("labels")
        label_names = {
            item.get("name") for item in target_labels
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        } if isinstance(target_labels, list) else set()
        if (
            target_issue.get("number") != 564
            or target_issue.get("state") != "open"
            or not isinstance(target_user, dict)
            or target_user.get("login") != OWNER_LOGIN
            or target_user.get("id") != OWNER_ID
            or "kind:research" not in label_names
            or "m3" not in str(target_issue.get("title", "")).lower()\n            or "evaluator" not in str(target_issue.get("title", "")).lower()
        ):
            raise GatewayAuthorizationError("gateway_target_issue_identity_invalid")
        if not request_id:
            raise GatewayAuthorizationError("gateway_hidden_oracle_request_id_missing")
        try:
            run_attempt = int(workflow_run_attempt)
            run_id = str(_positive_int(workflow_run_id))
        except (GatewayAuthorizationError, TypeError, ValueError):
            raise GatewayAuthorizationError("gateway_workflow_run_identity_invalid")
        if run_attempt != 1:
            raise GatewayAuthorizationError("gateway_workflow_rerun_rejected")
        target_run_id = _validate_result_comment(comments, request_id, run_id)
        return {
            "authorized": True,
            "execution_allowed": False,
            "model_or_cohort_dispatched": False,
            "no_apply": True,
            "request_id": request_id,
            "source_issue_number": number,
            "target_issue_number": 564,
            "target_workflow_run_id": target_run_id,
        }

    if mode != "real-cohort":
        raise GatewayAuthorizationError("gateway_mode_invalid")
    if (
        inputs.get("mode") != "real-cohort"
        or inputs.get("tier") != tier
        or inputs.get("cell_id") != cell_id
        or str(inputs.get("sequence_index")) != str(sequence_index)
        or inputs.get("preregistration_id") != preregistration_id
        or not _is_true(inputs.get("execution_authorized"))
    ):
        raise GatewayAuthorizationError("gateway_execution_scope_mismatch")

    if not request_id or not preregistration_id or tier not in {"strong", "medium", "weak"}:
        raise GatewayAuthorizationError("gateway_execution_scope_invalid")
    if not isinstance(cell_id, str) or not cell_id or ":" not in cell_id:
        raise GatewayAuthorizationError("gateway_cell_id_invalid")
    try:
        index = int(sequence_index)
    except (TypeError, ValueError) as error:
        raise GatewayAuthorizationError("gateway_sequence_index_invalid") from error
    if index < 0 or index > 8:
        raise GatewayAuthorizationError("gateway_sequence_index_invalid")

    try:
        run_attempt = int(workflow_run_attempt)
        run_id = str(_positive_int(workflow_run_id))
    except GatewayAuthorizationError:
        raise GatewayAuthorizationError("gateway_workflow_run_identity_invalid")
    except (TypeError, ValueError):
        raise GatewayAuthorizationError("gateway_workflow_run_identity_invalid")
    if run_attempt != 1:
        raise GatewayAuthorizationError("gateway_workflow_rerun_rejected")
    target_run_id = _validate_result_comment(comments, request_id, run_id)
    return {
        "authorized": True,
        "request_id": request_id,
        "source_issue_number": number,
        "preregistration_id": preregistration_id,
        "tier": tier,
        "cell_id": cell_id,
        "sequence_index": index,
        "target_workflow_run_id": target_run_id,
    }



def validate_gateway_dispatch_event(
    event: Any,
    *,
    github_actor: str,
    github_event_name: str,
    github_repository: str,
    github_ref: str,
    github_workflow_ref: str,
    workflow_run_id: str,
    workflow_run_attempt: str,
    request_id: str,
    source_issue_number: str,
    requester_id: str,
    requester_login: str,
    mode: str,
    execution_authorized: Any,
    target_issue_number: str = "",
    preregistration_id: str = "",
    tier: str = "",
    cell_id: str = "",
    sequence_index: str = "",
) -> dict[str, Any]:
    """Authorize a same-repository workflow_dispatch from the installed Gateway App.

    The Gateway App validates the private source request before dispatch. The
    target repository cannot read that private source repository with its
    repository-scoped GITHUB_TOKEN, so the trusted installation actor plus the
    exact event inputs are the cross-repository dispatch proof.
    """
    if github_event_name != "workflow_dispatch":
        raise GatewayAuthorizationError("gateway_event_name_invalid")
    if github_actor != GATEWAY_APP_LOGIN:
        raise GatewayAuthorizationError("gateway_actor_untrusted")
    if not isinstance(event, dict):
        raise GatewayAuthorizationError("gateway_event_invalid")
    sender = event.get("sender")
    repository = event.get("repository")
    inputs = event.get("inputs")
    if not isinstance(sender, dict) or not isinstance(repository, dict) or not isinstance(inputs, dict):
        raise GatewayAuthorizationError("gateway_event_envelope_invalid")
    if sender.get("login") != GATEWAY_APP_LOGIN or sender.get("id") != 365439602:
        raise GatewayAuthorizationError("gateway_event_sender_untrusted")
    if github_repository != TARGET_REPOSITORY or repository.get("full_name") != TARGET_REPOSITORY:
        raise GatewayAuthorizationError("gateway_target_repository_mismatch")
    if github_ref != "refs/heads/main":
        raise GatewayAuthorizationError("gateway_target_ref_mismatch")
    expected_workflow_ref = f"{TARGET_REPOSITORY}/.github/workflows/m3-evaluator.yml@refs/heads/main"
    if github_workflow_ref != expected_workflow_ref:
        raise GatewayAuthorizationError("gateway_target_workflow_mismatch")
    try:
        run_id = str(_positive_int(workflow_run_id))
        attempt = int(workflow_run_attempt)
        source_number = _positive_int(source_issue_number)
        actor_id = _positive_int(requester_id)
    except (GatewayAuthorizationError, TypeError, ValueError) as error:
        raise GatewayAuthorizationError("gateway_workflow_identity_invalid") from error
    if attempt != 1:
        raise GatewayAuthorizationError("gateway_workflow_rerun_rejected")
    if not request_id or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{7,127}", request_id):
        raise GatewayAuthorizationError("gateway_request_id_invalid")
    if actor_id != OWNER_ID or requester_login != OWNER_LOGIN:
        raise GatewayAuthorizationError("gateway_requester_untrusted")
    if str(inputs.get("gateway_request_id", "")) != request_id:
        raise GatewayAuthorizationError("gateway_request_id_mismatch")
    if str(inputs.get("gateway_source_issue_number", "")) != str(source_number):
        raise GatewayAuthorizationError("gateway_source_issue_number_mismatch")
    if str(inputs.get("gateway_requester_id", "")) != str(actor_id):
        raise GatewayAuthorizationError("gateway_requester_id_mismatch")
    if str(inputs.get("gateway_requester_login", "")) != requester_login:
        raise GatewayAuthorizationError("gateway_requester_login_mismatch")
    if str(inputs.get("mode", "")) != mode:
        raise GatewayAuthorizationError("gateway_mode_mismatch")
    if _is_true(inputs.get("execution_authorized")) != _is_true(execution_authorized):
        raise GatewayAuthorizationError("gateway_execution_authorization_mismatch")

    if mode == "hidden-oracle-preflight":
        if _is_true(execution_authorized) or target_issue_number != "564":
            raise GatewayAuthorizationError("hidden_oracle_execution_must_remain_disabled")
        if not request_id.startswith("agent-native-e007-hidden-preflight-"):
            raise GatewayAuthorizationError("hidden_oracle_request_scope_invalid")
        if any((preregistration_id, tier, cell_id, sequence_index)):
            raise GatewayAuthorizationError("hidden_oracle_must_not_include_cohort_cell")
        return {
            "authorized": True,
            "execution_allowed": False,
            "model_or_cohort_dispatched": False,
            "no_apply": True,
            "request_id": request_id,
            "source_issue_number": source_number,
            "target_issue_number": 564,
            "target_workflow_run_id": run_id,
            "publisher": GATEWAY_APP_LOGIN,
        }

    if mode != "real-cohort" or not _is_true(execution_authorized):
        raise GatewayAuthorizationError("gateway_mode_or_execution_scope_invalid")
    if not preregistration_id or tier not in {"strong", "medium", "weak"}:
        raise GatewayAuthorizationError("gateway_execution_scope_invalid")
    if not isinstance(cell_id, str) or not cell_id or ":" not in cell_id:
        raise GatewayAuthorizationError("gateway_cell_id_invalid")
    try:
        index = int(sequence_index)
    except (TypeError, ValueError) as error:
        raise GatewayAuthorizationError("gateway_sequence_index_invalid") from error
    if index < 0 or index > 8:
        raise GatewayAuthorizationError("gateway_sequence_index_invalid")
    if (
        str(inputs.get("preregistration_id", "")) != preregistration_id
        or str(inputs.get("tier", "")) != tier
        or str(inputs.get("cell_id", "")) != cell_id
        or str(inputs.get("sequence_index", "")) != str(index)
    ):
        raise GatewayAuthorizationError("gateway_execution_scope_mismatch")
    return {
        "authorized": True,
        "execution_allowed": True,
        "request_id": request_id,
        "source_issue_number": source_number,
        "preregistration_id": preregistration_id,
        "tier": tier,
        "cell_id": cell_id,
        "sequence_index": index,
        "target_workflow_run_id": run_id,
        "publisher": GATEWAY_APP_LOGIN,
    }


def _validate_hidden_oracle_target_issue(target_issue: Any) -> None:
    if not isinstance(target_issue, dict) or target_issue.get("state") != "open":
        raise GatewayAuthorizationError("target_issue_state_invalid")
    title = str(target_issue.get("title", "")).lower()
    if "m3" not in title or "evaluator" not in title:
        raise GatewayAuthorizationError("target_issue_scope_invalid")
    labels = target_issue.get("labels", [])
    label_names = {
        label.get("name") for label in labels if isinstance(label, dict)
    } if isinstance(labels, list) else set()
    if "kind:research" not in label_names:
        raise GatewayAuthorizationError("target_issue_label_invalid")


def _fetch_json(url: str, token: str = "") -> Any:
    # The Gateway source Issue is public and belongs to a different repository;
    # the target-repository GITHUB_TOKEN is intentionally not sent cross-repo.
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "agent-native-m3-gateway-authorization",
            "X-GitHub-Api-Version": "2022-11-28",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GatewayAuthorizationError("gateway_source_unavailable") from error

def main() -> int:
    try:
        event_path = os.environ.get("GITHUB_EVENT_PATH", "")
        if not event_path:
            raise GatewayAuthorizationError("gateway_event_path_missing")
        try:
            with open(event_path, "r", encoding="utf-8") as event_file:
                event = json.load(event_file)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise GatewayAuthorizationError("gateway_event_unavailable") from error

        request_id = os.environ.get("GATEWAY_REQUEST_ID", "")
        source_issue_number = os.environ.get("GATEWAY_SOURCE_ISSUE_NUMBER", "")
        requester_id = os.environ.get("GATEWAY_REQUESTER_ID", "")
        requester_login = os.environ.get("GATEWAY_REQUESTER_LOGIN", "")
        preregistration_id = os.environ.get("PREREGISTRATION_ID", "")
        tier = os.environ.get("M3_MODEL_TIER", "")
        cell_id = os.environ.get("M3_CELL_ID", "")
        sequence_index = os.environ.get("M3_SEQUENCE_INDEX", "")
        workflow_run_id = os.environ.get("GITHUB_RUN_ID", "")
        workflow_run_attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
        mode = os.environ.get("MODE", "real-cohort")
        target_issue_number = os.environ.get("TARGET_ISSUE_NUMBER", "")
        execution_authorized = os.environ.get("EXECUTION_AUTHORIZED", "")

        result = validate_gateway_dispatch_event(
            event,
            github_actor=os.environ.get("GITHUB_ACTOR", ""),
            github_event_name=os.environ.get("GITHUB_EVENT_NAME", ""),
            github_repository=os.environ.get("GITHUB_REPOSITORY", ""),
            github_ref=os.environ.get("GITHUB_REF", ""),
            github_workflow_ref=os.environ.get("GITHUB_WORKFLOW_REF", ""),
            workflow_run_id=workflow_run_id,
            workflow_run_attempt=workflow_run_attempt,
            request_id=request_id,
            source_issue_number=source_issue_number,
            requester_id=requester_id,
            requester_login=requester_login,
            mode=mode,
            execution_authorized=execution_authorized,
            target_issue_number=target_issue_number,
            preregistration_id=preregistration_id,
            tier=tier,
            cell_id=cell_id,
            sequence_index=sequence_index,
        )

        if mode == "hidden-oracle-preflight":
            token = os.environ.get("GITHUB_TOKEN", "")
            if not token:
                raise GatewayAuthorizationError("target_issue_read_token_missing")
            target_issue = _fetch_json(
                f"https://api.github.com/repos/{TARGET_REPOSITORY}/issues/{target_issue_number}",
                token=token,
            )
            _validate_hidden_oracle_target_issue(target_issue)

        print(
            f"AUTHORIZED: {result['request_id']} "
            f"target_run={result['target_workflow_run_id']} mode={mode} "
            f"publisher={result['publisher']}"
        )
        return 0
    except GatewayAuthorizationError as error:
        print(f"DENIED: {error}", file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
