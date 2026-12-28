#!/usr/bin/env python3
"""Evaluate one M3 cell in the protected evaluator job and publish only public scores."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

EVALUATOR_DIR = Path(__file__).resolve().parents[1] / "experiments" / "e007" / "evaluator"
sys.path.insert(0, str(EVALUATOR_DIR))

import adapter  # noqa: E402
from scripts.validate_m3_real_cohort_contract import validate_contract  # noqa: E402


class EvaluatorTrialError(RuntimeError):
    """Stable evaluator failure that never includes private logs."""


def _regular_file(path: Path, *, max_bytes: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise EvaluatorTrialError("agent_artifact_file_invalid")
    stat = path.stat()
    if stat.st_nlink != 1 or stat.st_size < 1 or stat.st_size > max_bytes:
        raise EvaluatorTrialError("agent_artifact_file_size_invalid")
    return path.read_bytes()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_cell(
    *,
    root: Path,
    preregistration_id: str,
    tier: str,
    cell_id: str,
    sequence_index: int,
    agent_artifact_dir: Path,
    output_dir: Path,
    private_log_dir: Path,
    runner: Callable[..., Any] = subprocess.run,
    in_container: bool = False,
    validated_contract: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if in_container and validated_contract is None:
        raise EvaluatorTrialError("validated_contract_required_for_container")
    contract = validate_contract(
        root,
        preregistration_id=preregistration_id,
        tier=tier,
        cell_id=cell_id,
        sequence_index=sequence_index,
        verify_run_history=not in_container,
    )
    if validated_contract is not None and contract != validated_contract:
        raise EvaluatorTrialError("validated_contract_mismatch")
    cohort = json.loads(
        (root / "experiments/e007/m3-cohort-preregistration.json").read_text(encoding="utf-8")
    )
    lock = json.loads(
        (root / "experiments/e007/evaluator/run-locks" / f"{tier}.json").read_text(encoding="utf-8")
    )
    reference = cohort["evaluator_isolation"]["reference_store"]
    task_id = contract["task_id"]
    repetitions = contract["repetitions"]

    if output_dir.exists() and any(output_dir.iterdir()):
        raise EvaluatorTrialError("public_score_output_not_empty")
    root = root.resolve(strict=True)
    if output_dir.is_symlink() or (output_dir.exists() and any(output_dir.iterdir())):
        raise EvaluatorTrialError("public_score_output_not_empty_or_invalid")
    if private_log_dir.is_symlink():
        raise EvaluatorTrialError("private_log_dir_invalid")
    output_dir.mkdir(parents=True, exist_ok=True)
    private_log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    output_resolved = output_dir.resolve(strict=True)
    private_resolved = private_log_dir.resolve(strict=True)
    if (
        output_resolved == root or root in output_resolved.parents
        or private_resolved == root or root in private_resolved.parents
        or output_resolved in private_resolved.parents
        or private_resolved in output_resolved.parents
    ):
        raise EvaluatorTrialError("evaluator_output_and_private_logs_must_be_external")
    if agent_artifact_dir.is_symlink() or not agent_artifact_dir.is_dir():
        raise EvaluatorTrialError("agent_artifact_directory_invalid")
    expected_artifact_entries = {"evidence.json"} | {
        f"trial-{task_id}-{tier}-{repetition:02d}"
        for repetition in range(1, repetitions + 1)
    }
    if {entry.name for entry in agent_artifact_dir.iterdir()} != expected_artifact_entries:
        raise EvaluatorTrialError("agent_artifact_entries_invalid")
    evidence_raw = _regular_file(agent_artifact_dir / "evidence.json", max_bytes=1024 * 1024)
    try:
        agent_evidence = json.loads(evidence_raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise EvaluatorTrialError("agent_evidence_json_invalid") from error
    if not isinstance(agent_evidence, list) or len(agent_evidence) != repetitions:
        raise EvaluatorTrialError("agent_evidence_incomplete")
    evidence_by_repetition = {
        item.get("repetition"): item
        for item in agent_evidence
        if isinstance(item, dict)
    }
    if set(evidence_by_repetition) != set(range(1, repetitions + 1)):
        raise EvaluatorTrialError("agent_evidence_incomplete")

    if in_container:
        workspace_artifact_dir = Path("/input")
        if workspace_artifact_dir.is_symlink() or not workspace_artifact_dir.is_dir():
            raise EvaluatorTrialError("container_input_workspace_invalid")
        if any(workspace_artifact_dir.iterdir()):
            raise EvaluatorTrialError("container_input_workspace_not_empty")
    else:
        workspace_artifact_dir = root / ".m3-agent-output"
        if workspace_artifact_dir.exists() or workspace_artifact_dir.is_symlink():
            raise EvaluatorTrialError("agent_workspace_artifact_path_already_exists")
        workspace_artifact_dir.mkdir(mode=0o700)
    workspace_resolved = workspace_artifact_dir.resolve(strict=True)
    if (
        workspace_resolved == root or root in workspace_resolved.parents
        or workspace_resolved == output_resolved or output_resolved in workspace_resolved.parents
        or workspace_resolved == private_resolved or private_resolved in workspace_resolved.parents
    ):
        raise EvaluatorTrialError("agent_workspace_must_be_external_to_repo_output_and_private_logs")

    evidence: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    adapter_path = EVALUATOR_DIR / "adapter.py"
    for repetition in range(1, repetitions + 1):
        stem = f"{task_id}-{tier}-{repetition:02d}"
        source_trial = agent_artifact_dir / f"trial-{stem}"
        try:
            if source_trial.is_symlink() or not source_trial.is_dir():
                raise EvaluatorTrialError("agent_trial_directory_invalid")
            if {entry.name for entry in source_trial.iterdir()} != {"candidate.json", "trace.jsonl"}:
                raise EvaluatorTrialError("agent_trial_entries_invalid")
            candidate_raw = _regular_file(source_trial / "candidate.json", max_bytes=64 * 1024)
            trace_raw = _regular_file(source_trial / "trace.jsonl", max_bytes=10 * 1024 * 1024)
            agent_record = evidence_by_repetition[repetition]
            if (
                agent_record.get("task_id") != task_id
                or agent_record.get("tier") != tier
                or agent_record.get("candidate_sha256") != _sha256(candidate_raw)
                or agent_record.get("trace_sha256") != _sha256(trace_raw)
            ):
                raise EvaluatorTrialError("agent_artifact_digest_mismatch")
            trace_lines = [line for line in trace_raw.decode("utf-8").splitlines() if line.strip()]
            if not trace_lines or any(not isinstance(json.loads(line), dict) for line in trace_lines):
                raise EvaluatorTrialError("agent_trace_contract_invalid")

            if in_container:
                trial_workspace = workspace_artifact_dir
                candidate_path = trial_workspace / "candidate"
                trace_path = trial_workspace / "trace.jsonl"
                for stale_path in (candidate_path, trace_path):
                    if stale_path.is_symlink():
                        raise EvaluatorTrialError("container_input_file_invalid")
                    if stale_path.exists():
                        if not stale_path.is_file():
                            raise EvaluatorTrialError("container_input_file_invalid")
                        stale_path.unlink()
            else:
                trial_workspace = workspace_artifact_dir / f"trial-{stem}"
                trial_workspace.mkdir(mode=0o700)
                candidate_path = trial_workspace / "candidate.json"
                trace_path = trial_workspace / "trace.jsonl"
            candidate_path.write_bytes(candidate_raw)
            trace_path.write_bytes(trace_raw)

            candidate_path_resolved, candidate_digest, candidate_document = adapter._candidate_evidence(
                trial_workspace, candidate_path
            )
            if candidate_document.get("task_id") != task_id:
                raise EvaluatorTrialError("candidate_task_mismatch")
            trial_output = Path("/output") if in_container else output_dir / f"output-{stem}"
            if in_container:
                if trial_output.is_symlink() or not trial_output.is_dir():
                    raise EvaluatorTrialError("container_output_workspace_invalid")
                for stale_output in trial_output.iterdir():
                    if stale_output.is_symlink() or not stale_output.is_file():
                        raise EvaluatorTrialError("container_output_workspace_invalid")
                    stale_output.unlink()
            trial_private_logs = private_log_dir / f"private-{stem}"
            command = [
                sys.executable,
                str(adapter_path),
                "--root", str(root),
                "--tier", tier,
                "--workspace", str(trial_workspace),
                "--candidate", str(candidate_path_resolved),
                "--output", str(trial_output),
                "--private-log-dir", str(trial_private_logs),
                "--execute",
            ]
            if in_container:
                command.append("--in-container")
            adapter_env = os.environ.copy()
            adapter_env.pop("GITHUB_TOKEN", None)
            if in_container:
                adapter_env["M3_EVALUATOR_CONTAINER"] = "true"
            result = runner(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=lock["limits"]["wall_seconds"] + 30,
                env=adapter_env,
            )
            if result.returncode != 0:
                failures.append({
                    "task_id": task_id,
                    "tier": tier,
                    "repetition": repetition,
                    "status": "failed",
                    "failure_class": "evaluator_failure",
                    "exit_code": result.returncode,
                })
                continue
            expected = {
                "cohort_id": cohort["cohort_id"],
                "task_id": task_id,
                "tier": tier,
                "model_id": cohort["model_tiers"][tier]["model_id"],
                "model_revision": cohort["model_tiers"][tier]["model_revision"],
                "candidate_sha256": candidate_digest,
                "dataset_revision": reference["dataset_revision"],
                "dataset_sha256": reference["dataset_sha256"],
            }
            public_score = adapter.validate_public_score_summary(trial_output, expected)
            score_raw = (trial_output / "score.json").read_bytes()
            destination = output_dir / f"score-{stem}.json"
            destination.write_bytes(score_raw)
            if in_container:
                for output_file in trial_output.iterdir():
                    if output_file.is_symlink() or not output_file.is_file():
                        raise EvaluatorTrialError("container_output_workspace_invalid")
                    output_file.unlink()
            else:
                shutil.rmtree(trial_output)
            evidence.append({
                "task_id": task_id,
                "tier": tier,
                "repetition": repetition,
                "candidate_sha256": candidate_digest,
                "score_sha256": _sha256(score_raw),
                "status": public_score["status"],
                "accepted": public_score["accepted"],
            })
        except subprocess.TimeoutExpired:
            failures.append({
                "task_id": task_id,
                "tier": tier,
                "repetition": repetition,
                "status": "failed",
                "failure_class": "evaluator_timeout",
            })
        except (adapter.AdapterError, EvaluatorTrialError, OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, KeyError) as error:
            failures.append({
                "task_id": task_id,
                "tier": tier,
                "repetition": repetition,
                "status": "failed",
                "failure_class": "evaluator_failure",
                "error_code": str(error) if isinstance(error, (adapter.AdapterError, EvaluatorTrialError)) else "evaluator_trial_invalid",
            })

    if failures:
        (output_dir / "failures.json").write_text(
            json.dumps(failures, sort_keys=True, indent=2) + "\n", encoding="utf-8"
        )
    (output_dir / "evidence.json").write_text(
        json.dumps(evidence, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    if failures:
        raise EvaluatorTrialError("m3_evaluator_cell_incomplete")
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--preregistration-id", required=True)
    parser.add_argument("--tier", required=True)
    parser.add_argument("--cell-id", required=True)
    parser.add_argument("--sequence-index", required=True, type=int)
    parser.add_argument("--agent-artifact-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--private-log-dir", type=Path, required=True)
    parser.add_argument("--in-container", action="store_true")
    args = parser.parse_args()
    validated_contract = None
    if args.in_container:
        encoded = os.environ.get("M3_VALIDATED_CONTRACT_B64", "")
        if not encoded:
            print("EVALUATOR_CELL_FAILED: validated_contract_missing", file=sys.stderr)
            return 2
        try:
            validated_contract = json.loads(base64.b64decode(encoded, validate=True))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            print("EVALUATOR_CELL_FAILED: validated_contract_invalid", file=sys.stderr)
            return 2
    try:
        evidence = run_cell(
            root=args.root.resolve(),
            preregistration_id=args.preregistration_id,
            tier=args.tier,
            cell_id=args.cell_id,
            sequence_index=args.sequence_index,
            agent_artifact_dir=args.agent_artifact_dir.resolve(),
            output_dir=args.output_dir.resolve(),
            private_log_dir=args.private_log_dir.resolve(),
            in_container=args.in_container,
            validated_contract=validated_contract,
        )
    except (EvaluatorTrialError, OSError, ValueError, KeyError) as error:
        print(f"EVALUATOR_CELL_FAILED: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"completed_trials": len(evidence), "evidence": evidence}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
