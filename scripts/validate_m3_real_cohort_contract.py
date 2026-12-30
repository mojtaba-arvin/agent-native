#!/usr/bin/env python3
"""Validate a frozen, owner-authorized M3 cohort cell without accessing private secrets."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EVALUATOR_DIR = ROOT / "experiments" / "e007" / "evaluator"
sys.path.insert(0, str(EVALUATOR_DIR))

import postgres_preflight_entrypoint as preflight  # noqa: E402


def fetch_workflow_run(run_id: int) -> dict[str, Any]:
    url = f"https://api.github.com/repos/mojtaba-arvin/agent-native/actions/runs/{run_id}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "agent-native-m3-cohort-sequence-guard",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise preflight.PreflightError("m3_prior_cell_run_unavailable") from error
    if not isinstance(result, dict):
        raise preflight.PreflightError("m3_prior_cell_run_unavailable")
    return result


def validate_completed_cells(
    record: dict[str, Any],
    randomized_order: list[str],
    preregistration_id: str,
    sequence_index: int,
    *,
    fetch_run=fetch_workflow_run,
) -> None:
    run_ids = record.get("run_ids")
    if not isinstance(run_ids, list) or len(run_ids) != sequence_index:
        raise preflight.PreflightError("m3_prior_cell_run_ids_incomplete")
    normalized: list[int] = []
    for value in run_ids:
        if isinstance(value, bool):
            raise preflight.PreflightError("m3_prior_cell_run_ids_invalid")
        try:
            run_id = int(value)
        except (TypeError, ValueError) as error:
            raise preflight.PreflightError("m3_prior_cell_run_ids_invalid") from error
        if run_id < 1 or run_id in normalized:
            raise preflight.PreflightError("m3_prior_cell_run_ids_invalid")
        normalized.append(run_id)

    for index, run_id in enumerate(normalized):
        run = fetch_run(run_id)
        display_title = run.get("display_title")
        expected_title_parts = (
            f"prereg={preregistration_id}",
            f"cell={randomized_order[index]}",
            f"seq={index}",
        )
        if (
            run.get("id") != run_id
            or run.get("path") != ".github/workflows/m3-evaluator.yml"
            or run.get("head_branch") != "main"
            or run.get("event") != "workflow_dispatch"
            or run.get("status") != "completed"
            or run.get("conclusion") != "success"
            or run.get("run_attempt") != 1
            or not isinstance(display_title, str)
            or any(part not in display_title for part in expected_title_parts)
        ):
            raise preflight.PreflightError("m3_prior_cell_run_not_successful")


def validate_contract(
    root: Path,
    *,
    preregistration_id: str,
    tier: str,
    cell_id: str,
    sequence_index: int,
    verify_run_history: bool = True,
) -> dict[str, Any]:
    if not preregistration_id.strip():
        raise preflight.PreflightError("m3_preregistration_id_missing")
    if tier not in preflight.TIERS:
        raise preflight.PreflightError("m3_model_tier_invalid")
    if not isinstance(sequence_index, int) or isinstance(sequence_index, bool) or not 0 <= sequence_index <= 8:
        raise preflight.PreflightError("m3_sequence_index_invalid")

    cohort_path = root / preflight.COHORT_RELATIVE_PATH
    cohort, cohort_raw = preflight._read_object(
        cohort_path, "m3_cohort_preregistration_missing"
    )
    if cohort.get("status") not in {"frozen", "ready_for_manual_dispatch"} or cohort.get("preregistered") is not True:
        raise preflight.PreflightError("m3_cohort_not_preregistered")
    if cohort.get("execution_allowed") is not True:
        raise preflight.PreflightError("m3_execution_not_authorized")
    if cohort.get("no_apply") is not True:
        raise preflight.PreflightError("m3_no_apply_policy_invalid")

    registry, _ = preflight._read_object(
        root / preflight.REGISTRY_RELATIVE_PATH,
        "m3_preregistration_registry_invalid",
    )
    records = registry.get("records")
    if not isinstance(records, list):
        raise preflight.PreflightError("m3_preregistration_registry_invalid")
    matches = [
        record for record in records
        if isinstance(record, dict)
        and record.get("path") == preflight.COHORT_RELATIVE_PATH
    ]
    if len(matches) != 1:
        raise preflight.PreflightError("m3_preregistration_record_missing")
    record = matches[0]
    if record.get("record_id") != preregistration_id or record.get("kind") != "cohort_manifest":
        raise preflight.PreflightError("m3_preregistration_id_mismatch")
    frozen_statuses = registry.get("policy", {}).get("frozen_statuses", [])
    if record.get("status") not in frozen_statuses or record.get("no_apply") is not True:
        raise preflight.PreflightError("m3_preregistration_not_frozen")
    preflight._validate_registry(registry, preflight._git_blob_sha1(cohort_raw))

    reference_store, qualification_dataset = preflight._validate_cohort(cohort, tier, root)
    order = cohort.get("randomized_order")
    if not isinstance(order, list) or len(order) != 9:
        raise preflight.PreflightError("m3_randomized_order_invalid")
    if order[sequence_index] != cell_id:
        raise preflight.PreflightError("m3_cell_order_mismatch")
    if verify_run_history:
        validate_completed_cells(record, order, preregistration_id, sequence_index)
    if not isinstance(cell_id, str) or ":" not in cell_id:
        raise preflight.PreflightError("m3_cell_id_invalid")
    task_id, cell_tier = cell_id.rsplit(":", 1)
    if cell_tier != tier:
        raise preflight.PreflightError("m3_cell_tier_mismatch")
    tasks = cohort.get("tasks")
    if not isinstance(tasks, list) or not any(
        isinstance(task, dict) and task.get("task_id") == task_id
        for task in tasks
    ):
        raise preflight.PreflightError("m3_cell_task_unknown")

    run_locks: dict[str, dict[str, Any]] = {}
    for model_tier in preflight.TIERS:
        lock_path = root / preflight.LOCK_RELATIVE_TEMPLATE.format(tier=model_tier)
        lock, lock_raw = preflight._read_object(lock_path, "m3_run_lock_missing")
        preflight._validate_run_lock(
            lock, lock_raw, cohort, reference_store, qualification_dataset, model_tier, root
        )
        run_locks[model_tier] = lock

    selected_lock = run_locks[tier]
    return {
        "authorized": True,
        "preregistration_id": preregistration_id,
        "cohort_id": cohort["cohort_id"],
        "tier": tier,
        "cell_id": cell_id,
        "sequence_index": sequence_index,
        "task_id": task_id,
        "task_path": next(
            task["public_task"] for task in tasks if task["task_id"] == task_id
        ),
        "repetitions": cohort["repetitions_per_cell"],
        "agent_image": selected_lock["agent_image"],
        "evaluator_image": selected_lock["evaluator_image"],
        "limits": selected_lock["limits"],
        "randomization_seed": cohort["randomization_seed"],
        "dataset_sha256": reference_store["dataset_sha256"],
        "qualification_dataset": qualification_dataset,
        "run_lock_sha256": cohort["run_lock_sha256_by_tier"][tier],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--preregistration-id", required=True)
    parser.add_argument("--tier", required=True)
    parser.add_argument("--cell-id", required=True)
    parser.add_argument("--sequence-index", required=True, type=int)
    args = parser.parse_args()
    try:
        result = validate_contract(
            args.root.resolve(),
            preregistration_id=args.preregistration_id,
            tier=args.tier,
            cell_id=args.cell_id,
            sequence_index=args.sequence_index,
        )
    except (preflight.PreflightError, OSError, ValueError, KeyError, TypeError) as error:
        code = str(error) if isinstance(error, preflight.PreflightError) else "m3_contract_invalid"
        print(f"DENIED: {code}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
