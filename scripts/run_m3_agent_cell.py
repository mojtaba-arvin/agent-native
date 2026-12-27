#!/usr/bin/env python3
"""Run one preregistered M3 cell in a network-isolated, digest-pinned agent image."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from validate_m3_real_cohort_contract import validate_contract


class AgentTrialError(RuntimeError):
    """Stable failure that never includes private container output."""


def build_docker_command(
    *,
    image: str,
    cohort_path: Path,
    run_lock_path: Path,
    task_path: Path,
    output_path: Path,
    limits: dict[str, Any],
    preregistration_id: str,
    tier: str,
    cell_id: str,
    sequence_index: int,
    repetition: int,
    docker: str = "docker",
) -> list[str]:
    """Build the least-privilege container invocation for one agent trial."""
    if "@sha256:" not in image:
        raise AgentTrialError("agent_image_not_digest_pinned")
    required_limits = {"cpus", "memory", "pids", "wall_seconds"}
    if set(limits) != required_limits:
        raise AgentTrialError("agent_resource_limits_invalid")
    return [
        docker, "run", "--rm", "--pull=never",
        "--network", "none",
        "--read-only",
        "--user=65532:65532",
        "--entrypoint", "/usr/local/bin/m3-agent",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        f"--cpus={limits['cpus']}",
        f"--memory={limits['memory']}",
        f"--pids-limit={limits['pids']}",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=64m",
        "--mount", f"type=bind,src={cohort_path},dst=/input/cohort.json,readonly",
        "--mount", f"type=bind,src={run_lock_path},dst=/input/run-lock.json,readonly",
        "--mount", f"type=bind,src={task_path},dst=/input/task.json,readonly",
        "--mount", f"type=bind,src={output_path},dst=/out",
        "--env", f"M3_PREREGISTRATION_ID={preregistration_id}",
        "--env", f"M3_TIER={tier}",
        "--env", f"M3_CELL_ID={cell_id}",
        "--env", f"M3_SEQUENCE_INDEX={sequence_index}",
        "--env", f"M3_REPETITION={repetition}",
        "--env", "M3_COST_CEILING_USD=0",
        image,
        "--cohort", "/input/cohort.json",
        "--run-lock", "/input/run-lock.json",
        "--task", "/input/task.json",
        "--tier", tier,
        "--repetition", str(repetition),
        "--output-dir", "/out",
    ]


def _docker_host_env(source: dict[str, str]) -> dict[str, str]:
    return {
        key: source[key]
        for key in ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")
        if key in source
    }


def _pull_agent_image(image: str) -> None:
    if "@sha256:" not in image or not image.startswith("ghcr.io/"):
        raise AgentTrialError("agent_image_registry_or_digest_invalid")
    token = os.environ.get("GITHUB_TOKEN", "")
    username = os.environ.get("GITHUB_ACTOR") or os.environ.get("GITHUB_REPOSITORY_OWNER", "")
    if not token or not username:
        raise AgentTrialError("agent_registry_credentials_missing")
    with tempfile.TemporaryDirectory(prefix="m3-agent-docker-config-") as config_dir:
        auth_env = _docker_host_env(os.environ)
        auth_env["DOCKER_CONFIG"] = config_dir
        login = subprocess.run(
            ["docker", "login", "ghcr.io", "--username", username, "--password-stdin"],
            check=False,
            input=token + "\n",
            text=True,
            env=auth_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if login.returncode != 0:
            raise AgentTrialError("agent_registry_auth_failed")
        try:
            pull = subprocess.run(
                ["docker", "pull", image],
                check=False,
                env=auth_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if pull.returncode != 0:
                raise AgentTrialError("agent_image_pull_failed")
        finally:
            logout = subprocess.run(
                ["docker", "logout", "ghcr.io"],
                check=False,
                env=auth_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if logout.returncode != 0:
                raise AgentTrialError("agent_registry_logout_failed")


def _regular_file(path: Path, *, max_bytes: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise AgentTrialError("agent_output_file_invalid")
    stat = path.stat()
    if stat.st_nlink != 1 or stat.st_size < 1 or stat.st_size > max_bytes:
        raise AgentTrialError("agent_output_file_size_invalid")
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
    output_dir: Path,
    docker: str = "docker",
    runner: Callable[..., Any] = subprocess.run,
) -> list[dict[str, Any]]:
    if any(key in os.environ for key in ("M3_POSTGRES_DSN", "M3_POSTGRES_ADMIN_DSN", "M3_TEST_POSTGRES_DSN")):
        raise AgentTrialError("agent_host_must_not_receive_postgres_dsn")
    contract = validate_contract(
        root,
        preregistration_id=preregistration_id,
        tier=tier,
        cell_id=cell_id,
        sequence_index=sequence_index,
    )
    cohort_path = root / "experiments/e007/m3-cohort-preregistration.json"
    run_lock_path = root / "experiments/e007/evaluator/run-locks" / f"{tier}.json"
    task_path = root / contract["task_path"]
    if runner is subprocess.run:
        _pull_agent_image(contract["agent_image"])
    if not task_path.is_file() or task_path.is_symlink():
        raise AgentTrialError("agent_public_task_missing")

    if output_dir.is_symlink() or (output_dir.exists() and any(output_dir.iterdir())):
        raise AgentTrialError("agent_output_dir_not_empty_or_invalid")
    output_dir.mkdir(parents=True, exist_ok=True)
    evidence: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for repetition in range(1, contract["repetitions"] + 1):
        with tempfile.TemporaryDirectory(prefix="m3-agent-cell-") as temporary:
            trial_output = Path(temporary) / "output"
            trial_output.mkdir()
            trial_output.chmod(0o777)
            docker_home = Path(temporary) / "docker-home"
            docker_home.mkdir(mode=0o700)
            command = build_docker_command(
                image=contract["agent_image"],
                cohort_path=cohort_path.resolve(strict=True),
                run_lock_path=run_lock_path.resolve(strict=True),
                task_path=task_path.resolve(strict=True),
                output_path=trial_output.resolve(),
                limits=contract["limits"],
                preregistration_id=preregistration_id,
                tier=tier,
                cell_id=cell_id,
                sequence_index=sequence_index,
                repetition=repetition,
                docker=docker,
            )
            try:
                result = runner(
                    command,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=contract["limits"]["wall_seconds"],
                    env={"PATH": os.environ.get("PATH", ""), "HOME": str(docker_home), "DOCKER_CONFIG": str(docker_home)},
                )
            except subprocess.TimeoutExpired:
                failures.append({
                    "task_id": contract["task_id"],
                    "tier": tier,
                    "repetition": repetition,
                    "status": "timeout",
                    "failure_class": "agent_timeout",
                })
                continue
            except OSError:
                failures.append({
                    "task_id": contract["task_id"],
                    "tier": tier,
                    "repetition": repetition,
                    "status": "failed",
                    "failure_class": "sandbox_failure",
                })
                continue
            if result.returncode != 0:
                failures.append({
                    "task_id": contract["task_id"],
                    "tier": tier,
                    "repetition": repetition,
                    "status": "failed",
                    "failure_class": "agent_failure",
                    "exit_code": result.returncode,
                })
                continue

            try:
                entries = {entry.name for entry in trial_output.iterdir()}
                if entries != {"candidate.json", "trace.jsonl"}:
                    raise AgentTrialError("agent_output_entries_invalid")
                candidate_raw = _regular_file(trial_output / "candidate.json", max_bytes=64 * 1024)
                trace_raw = _regular_file(trial_output / "trace.jsonl", max_bytes=10 * 1024 * 1024)
                candidate = json.loads(candidate_raw)
                if (
                    not isinstance(candidate, dict)
                    or candidate.get("schema_version") != "m3-candidate-v1"
                    or candidate.get("task_id") != contract["task_id"]
                ):
                    raise AgentTrialError("agent_candidate_contract_invalid")
                trace_lines = [line for line in trace_raw.decode("utf-8").splitlines() if line.strip()]
                if not trace_lines or any(not isinstance(json.loads(line), dict) for line in trace_lines):
                    raise AgentTrialError("agent_trace_contract_invalid")

                stem = f"{contract['task_id']}-{tier}-{repetition:02d}"
                trial_dir = output_dir / f"trial-{stem}"
                trial_dir.mkdir(mode=0o700)
                (trial_dir / "candidate.json").write_bytes(candidate_raw)
                (trial_dir / "trace.jsonl").write_bytes(trace_raw)
                evidence.append({
                    "task_id": contract["task_id"],
                    "tier": tier,
                    "repetition": repetition,
                    "candidate_sha256": _sha256(candidate_raw),
                    "trace_sha256": _sha256(trace_raw),
                })
            except (AgentTrialError, OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
                failures.append({
                    "task_id": contract["task_id"],
                    "tier": tier,
                    "repetition": repetition,
                    "status": "failed",
                    "failure_class": "agent_failure",
                    "error_code": str(error) if isinstance(error, AgentTrialError) else "agent_output_invalid",
                })

    if failures:
        failure_path = output_dir / "failures.json"
        failure_path.write_text(json.dumps(failures, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        raise AgentTrialError("agent_cell_trials_failed")
    (output_dir / "evidence.json").write_text(
        json.dumps(evidence, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--preregistration-id", required=True)
    parser.add_argument("--tier", required=True)
    parser.add_argument("--cell-id", required=True)
    parser.add_argument("--sequence-index", required=True, type=int)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        evidence = run_cell(
            root=args.root.resolve(),
            preregistration_id=args.preregistration_id,
            tier=args.tier,
            cell_id=args.cell_id,
            sequence_index=args.sequence_index,
            output_dir=args.output_dir.resolve(),
        )
    except (AgentTrialError, OSError, ValueError, KeyError) as error:
        print(f"AGENT_CELL_FAILED: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"completed_trials": len(evidence), "evidence": evidence}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
