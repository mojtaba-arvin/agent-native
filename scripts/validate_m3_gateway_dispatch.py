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
GATEWAY_BOT_LOGIN = "mojtaba-repository-automation[bot]"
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
    expected_path = (
        f"/repos/{TARGET_REPOSITORY}/actions/workflows/m3-evaluator.yml/dispatches"
    )
    expected_readback = re.compile(
        rf"/repos/{re.escape(TARGET_REPOSITORY)}/actions/runs/([0-9]+)"
    )
    for comment in comments:
        if not isinstance(comment, dict):
            continue
        user = comment.get("user")
        body = comment.get("body")
        if not isinstance(user, dict) or user.get("login") != GATEWAY_BOT_LOGIN:
            continue
        if not isinstance(body, str) or not body.startswith(RESULT_PREFIX):
            continue
        if (
            f"Request: {request_id}" not in body
            or f"Target repository: {TARGET_REPOSITORY}" not in body
            or "Status: ok" not in body
            or "Mutation evidence:" not in body
        ):
            continue
        try:
            evidence_text = body.split("Mutation evidence:", 1)[1].splitlines()[0].strip()
            evidence = json.loads(evidence_text)
        except (IndexError, json.JSONDecodeError):
            continue
        if not isinstance(evidence, list):
            continue
        dispatches = [
            item for item in evidence
            if isinstance(item, dict)
            and item.get("method") == "POST"
            and item.get("path") == expected_path
            and item.get("accepted") is True
            and item.get("outcome") == "accepted"
            and item.get("http_status") in {200, 204}
        ]
        if len(dispatches) != 1:
            continue
        readbacks = dispatches[0].get("readbacks")
        if not isinstance(readbacks, list):
            continue
        target_ids = []
        for readback in readbacks:
            if not isinstance(readback, dict):
                continue
            match = expected_readback.fullmatch(str(readback.get("path", "")))
            if (
                match
                and readback.get("method") == "GET"
                and readback.get("http_status") == 200
                and readback.get("observation") == "found"
            ):
                target_ids.append(match.group(1))
        if len(target_ids) == 1:
            if target_ids[0] != str(workflow_run_id):
                raise GatewayAuthorizationError("gateway_target_run_id_mismatch")
            return target_ids[0]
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
            or str(inputs.get("target_issue_number")) != "1192"
            or str(target_issue_number) != "1192"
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
            target_issue.get("number") != 1192
            or target_issue.get("state") != "open"
            or not isinstance(target_user, dict)
            or target_user.get("login") != OWNER_LOGIN
            or target_user.get("id") != OWNER_ID
            or "kind:research" not in label_names
            or "hidden-oracle" not in str(target_issue.get("title", "")).lower()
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
            "target_issue_number": 1192,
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
        if mode == "real-cohort" and not _is_true(os.environ.get("EXECUTION_AUTHORIZED", "")):
            raise GatewayAuthorizationError("owner_execution_authorization_missing")
        if mode == "hidden-oracle-preflight" and (
            _is_true(os.environ.get("EXECUTION_AUTHORIZED", ""))
            or target_issue_number != "1192"
        ):
            raise GatewayAuthorizationError("hidden_oracle_execution_must_remain_disabled")
        if mode not in {"real-cohort", "hidden-oracle-preflight"}:
            raise GatewayAuthorizationError("gateway_mode_invalid")
        number = _positive_int(source_issue_number)
        base = f"https://api.github.com/repos/{GATEWAY_REPOSITORY}/issues/{number}"
        target_issue = None
        if mode == "hidden-oracle-preflight":
            token = os.environ.get("GITHUB_TOKEN", "")
            if not token:
                raise GatewayAuthorizationError("target_issue_read_token_missing")
            target_issue = _fetch_json(
                f"https://api.github.com/repos/{TARGET_REPOSITORY}/issues/{target_issue_number}",
                token=token,
            )
        deadline = time.monotonic() + 60
        last_error: GatewayAuthorizationError | None = None
        while True:
            issue = _fetch_json(base)
            comments = _fetch_json(base + "/comments?per_page=100")
            if not isinstance(comments, list):
                raise GatewayAuthorizationError("gateway_comments_invalid")
            try:
                result = validate_gateway_dispatch(
                    issue,
                    comments,
                    request_id=request_id,
                    source_issue_number=number,
                    requester_id=requester_id,
                    requester_login=requester_login,
                    preregistration_id=preregistration_id,
                    tier=tier,
                    cell_id=cell_id,
                    sequence_index=sequence_index,
                    workflow_run_id=workflow_run_id,
                    workflow_run_attempt=workflow_run_attempt,
                    mode=mode,
                    target_issue_number=target_issue_number,
                    target_issue=target_issue,
                )
                break
            except GatewayAuthorizationError as error:
                if str(error) not in {
                    "gateway_source_issue_state_invalid",
                    "gateway_dispatch_result_not_confirmed",
                }:
                    raise
                last_error = error
                if time.monotonic() >= deadline:
                    raise last_error
                time.sleep(5)
        print(f"AUTHORIZED: {result['request_id']} target_run={result['target_workflow_run_id']} mode={mode}")
        return 0
    except GatewayAuthorizationError as error:
        print(f"DENIED: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
