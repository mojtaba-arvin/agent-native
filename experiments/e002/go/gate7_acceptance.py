#!/usr/bin/env python3
"""Verify same-source Go Gate 5/6 artifacts and emit Go Attempt 2 Gate 7 provenance."""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

EXPECTED_MIX = {
    "authorized_read": 3000,
    "validate_plan": 1000,
    "durable_job_admission": 500,
    "expected_denial": 500,
}
EXPECTED_GATE6_LIFECYCLE_STAGES = [
    "job_admitted_via_http",
    "job_completed",
    "execution_handle_unregistered",
    "execution_claimed",
    "stop_command_created",
    "worker_stop_confirmed",
    "durable_acknowledgement_committed",
    "shutdown_job_claimed",
    "worker_shutdown_nonterminal",
    "lease_reclaimed",
    "job_completed_after_restart",
]
EXPECTED_GATE6_CRASH_STAGES = [
    "job_admitted",
    "page_committed_before_process_crash",
    "worker_process_killed",
    "crashed_worker_lease_expired",
    "lease_reclaimed_after_process_restart",
    "job_completed_after_process_restart",
    "recovery_integrity_verified",
    "idempotency_replay_after_process_restart",
]
GATE4_MERGE_SHA = "8f87a95aa92816466f7c6442e43170b2efbdc25d"
GATE4_OPTION_A_FOLLOWUP_MERGE_SHA = "b53ccdfcb8fb3c6b14a66a24b0c54725df26fb80"
GATE5_WORKFLOW = "E-002 Go Gate 5 live conformance"
GATE6_WORKFLOW = "E-002 Go Gate 6 crash recovery"
GATE6_MANIFEST_SCHEMA = "e002.lifecycle.manifest.v1"
GATE6_TRACE_SCHEMA = "e002.lifecycle.v1"
DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")
SOURCE_SHA_PATTERN = re.compile(r"[0-9a-f]{40}")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def require_digest(value: Any, label: str) -> str:
    require(
        isinstance(value, str) and DIGEST_PATTERN.fullmatch(value) is not None,
        f"{label} must be a lowercase SHA-256 digest",
    )
    return value


def require_artifact_id(value: int, label: str) -> None:
    require(isinstance(value, int) and not isinstance(value, bool) and value > 0,
            f"{label} artifact ID must be a positive integer")


def verify_source_sha(manifest: dict[str, Any], source_sha: str, gate: str) -> None:
    require(SOURCE_SHA_PATTERN.fullmatch(source_sha) is not None,
            "Gate 7 source SHA must be a full lowercase Git commit")
    require(manifest.get("source_sha") == source_sha,
            f"{gate} source SHA differs from Gate 7 head")


def verify_gate5(
    directory: Path,
    source_sha: str,
    run_id: str,
    run_attempt: int,
    artifact_id: int,
) -> dict[str, Any]:
    require_artifact_id(artifact_id, "Gate 5")
    require(run_attempt > 0, "Gate 5 run attempt must be positive")
    manifest_path = directory / "run_manifest.json"
    raw_path = directory / "raw_trace.jsonl"
    schedule_path = directory / "request_schedule.json"
    sidecar_path = directory / "run_manifest.sha256"
    for path in (manifest_path, raw_path, schedule_path, sidecar_path):
        require(path.is_file(), f"Gate 5 artifact is missing {path.name}")

    manifest = read_json(manifest_path)
    manifest_sha = sha256_file(manifest_path)
    sidecar_sha = sidecar_path.read_text(encoding="utf-8").split()[0]
    require(manifest_sha == sidecar_sha, "Gate 5 manifest sidecar checksum mismatch")
    raw_sha = sha256_file(raw_path)
    schedule_sha = sha256_bytes(schedule_path.read_bytes().rstrip(b"\n"))

    verify_source_sha(manifest, source_sha, "Gate 5")
    require(manifest.get("schema_version") == 1, "Gate 5 manifest schema version differs")
    require(manifest.get("gate") == "E-002-Go-Gate-5", "Unexpected Go Gate 5 identity")
    require(manifest.get("event_name") == "push", "Gate 5 evidence must be from an integration push")
    require(manifest.get("workflow") == GATE5_WORKFLOW, "Unexpected Go Gate 5 workflow")
    require(manifest.get("candidate") == "Go/net/http", "Gate 5 candidate differs")
    require(manifest.get("attempt") == 2, "Gate 5 is not Go Attempt 2")
    require(manifest.get("runtime") == "go", "Gate 5 runtime is not Go")
    require(manifest.get("github_run_id") == str(run_id),
            "Gate 5 manifest run ID differs from the selected exact-head run")
    require(manifest.get("github_run_attempt") == str(run_attempt),
            "Gate 5 manifest run attempt differs from the selected exact-head run")
    require(manifest.get("status") == "pass", "Gate 5 manifest is not pass")
    require(manifest.get("failure_count") == 0 and manifest.get("failures") == [],
            "Gate 5 recorded failures")
    require(manifest.get("process_exit_code") == 0, "Gate 5 process did not exit successfully")
    require(manifest.get("request_count") == 5000, "Gate 5 request count differs from 5,000")
    require(manifest.get("raw_trace_count") == 5006, "Gate 5 raw trace count differs from 5,006")
    require(manifest.get("raw_trace_file") == raw_path.name, "Gate 5 raw trace filename differs")
    require(manifest.get("raw_trace_sha256") == raw_sha, "Gate 5 raw trace checksum mismatch")
    require(manifest.get("schedule_sha256") == schedule_sha, "Gate 5 schedule checksum mismatch")
    require(manifest.get("controlled_benchmark_host") is False,
            "GitHub-hosted run must not be represented as the controlled benchmark host")
    require(manifest.get("capacity_score") is None,
            "Functional Gate 5 evidence must not contain a capacity score")
    require(manifest.get("measurement_class") == "functional_conformance_only",
            "Gate 5 measurement class must remain functional conformance only")
    require("No throughput" in str(manifest.get("evidence_boundary", "")),
            "Gate 5 evidence boundary is missing")
    require(manifest.get("postgres_server_version") and
            "16.4" in manifest["postgres_server_version"],
            "Gate 5 PostgreSQL version is not pinned to 16.4")

    toolchain = manifest.get("toolchain", {})
    require("go1.23.12" in toolchain.get("go", ""),
            "Gate 5 Go toolchain is not pinned to 1.23.12")
    for key in (
        "binary_sha256",
        "candidate_config_sha256",
        "fixture_sha256",
        "workload_spec_sha256",
        "go_mod_sha256",
        "go_sum_sha256",
    ):
        require_digest(manifest.get(key), f"Gate 5 {key}")
    candidate_config = manifest.get("candidate_config")
    require(isinstance(candidate_config, dict), "Gate 5 candidate config is missing")
    config_payload = json.dumps(
        candidate_config, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    require(sha256_bytes(config_payload) == manifest["candidate_config_sha256"],
            "Gate 5 candidate config checksum mismatch")
    require(manifest.get("workload_spec_id") == "agent-native.v0.1.rust-go.control-plane",
            "Gate 5 workload specification identity differs")

    require(manifest.get("request_mix") == EXPECTED_MIX,
            "Gate 5 registered 60/20/10/10 request mix differs")
    counts = manifest.get("database_counts", {})
    expected_counts = {
        "audit_rows": 5002,
        "audit_rows_after_probes": 5005,
        "jobs": 501,
        "outbox": 501,
        "delivered_job_events": 501,
        "worker_results": 501,
        "rebuild_runs": 501,
        "projection_rows": 125250,
        "source_items": 250,
        "items_after_probes": 251,
    }
    for key, expected in expected_counts.items():
        require(counts.get(key) == expected,
                f"Gate 5 database count {key} differs from {expected}")
    require(manifest.get("job_terminal_states") == {"completed": 501},
            "Gate 5 contains non-completed durable jobs")

    traces = [
        json.loads(line)
        for line in raw_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    require(len(traces) == 5006, "Gate 5 trace file does not contain 5,006 records")
    require(all(item.get("passed") is True for item in traces),
            "Gate 5 contains a non-passing trace")
    require(all(not item.get("violations") for item in traces),
            "Gate 5 contains trace violations")
    require(all(item.get("http_status") == item.get("expected_http_status") for item in traces),
            "Gate 5 contains HTTP status mismatches")
    request_ids = [item.get("request_id") for item in traces]
    require(all(request_ids), "Gate 5 contains a trace without request_id")
    require(len(set(request_ids)) == len(request_ids), "Gate 5 request IDs are not unique")

    classes = collections.Counter(item.get("request_class") for item in traces)
    require(
        {key: classes.get(key, 0) for key in EXPECTED_MIX} == EXPECTED_MIX,
        "Gate 5 request class mix differs",
    )
    require(classes.get("out_of_mix_probe", 0) == 6,
            "Gate 5 must retain exactly six out-of-mix probes")
    audit_counts = collections.Counter(item.get("audit_row_count") for item in traces)
    require(audit_counts.get(0, 0) == 1 and audit_counts.get(1, 0) == 5005,
            "Gate 5 audit-before-response accounting differs")

    by_sequence = {item.get("sequence"): item for item in traces}
    require(set(range(6001, 6007)).issubset(by_sequence),
            "Gate 5 is missing an out-of-mix probe")
    job_replay = by_sequence[6001]
    audit_failure = by_sequence[6002]
    retry = by_sequence[6003]
    item_create = by_sequence[6004]
    item_replay = by_sequence[6005]
    item_conflict = by_sequence[6006]
    job_replay_record = job_replay.get("audit_record") or {}
    retry_record = retry.get("audit_record") or {}
    item_replay_record = item_replay.get("audit_record") or {}
    conflict_record = item_conflict.get("audit_record") or {}
    require(
        job_replay.get("http_status") == 202
        and job_replay.get("audit_row_count") == 1
        and job_replay.get("job_id")
        and job_replay_record.get("sequence") == 5001
        and job_replay_record.get("admission_outcome") == "replayed"
        and job_replay_record.get("execution_outcome") == "not_executed",
        "Gate 5 durable-job replay probe failed",
    )
    require(
        audit_failure.get("http_status") == 500
        and audit_failure.get("error_code") == "AUDIT_UNAVAILABLE"
        and audit_failure.get("audit_commit_acknowledged") is False
        and audit_failure.get("audit_row_count") == 0
        and audit_failure.get("job_id") is None,
        "Gate 5 audit-failure rollback probe failed",
    )
    require(
        retry.get("http_status") == 202
        and retry.get("audit_row_count") == 1
        and retry.get("job_id")
        and retry_record.get("sequence") == 5003
        and retry_record.get("admission_outcome") == "admitted",
        "Gate 5 retry after audit failure failed",
    )
    require(
        item_create.get("http_status") == 201
        and item_create.get("resource_id")
        and item_create.get("audit_row_count") == 1,
        "Gate 5 item creation probe failed",
    )
    require(
        item_replay.get("http_status") == 201
        and item_replay.get("resource_id") == item_create.get("resource_id")
        and item_replay.get("audit_row_count") == 1
        and item_replay_record.get("sequence") == 5005
        and item_replay_record.get("admission_outcome") == "replayed",
        "Gate 5 item replay did not return the original resource",
    )
    require(
        item_conflict.get("http_status") == 409
        and item_conflict.get("error_code") == "CONFLICT"
        and item_conflict.get("audit_row_count") == 1
        and conflict_record.get("sequence") == 5006
        and conflict_record.get("admission_outcome") == "rejected_idempotency_conflict",
        "Gate 5 same-key/different-payload conflict probe failed",
    )

    return {
        "workflow_run_id": str(run_id),
        "workflow_run_attempt": run_attempt,
        "artifact_id": artifact_id,
        "artifact_name": f"e002-go-gate5-{source_sha}",
        "manifest_sha256": manifest_sha,
        "raw_trace_sha256": raw_sha,
        "schedule_sha256": schedule_sha,
        "binary_sha256": manifest["binary_sha256"],
        "candidate_config_sha256": manifest["candidate_config_sha256"],
        "fixture_sha256": manifest["fixture_sha256"],
        "workload_spec_sha256": manifest["workload_spec_sha256"],
        "go_mod_sha256": manifest["go_mod_sha256"],
        "go_sum_sha256": manifest["go_sum_sha256"],
        "postgres_version": manifest["postgres_server_version"],
        "go": toolchain["go"],
        "request_count": manifest["request_count"],
        "raw_trace_count": manifest["raw_trace_count"],
        "database_counts": counts,
    }


def _details_by_stage(records: list[dict[str, Any]], test_name: str) -> dict[str, dict[str, Any]]:
    selected = [item for item in records if item.get("test_name") == test_name]
    stages = [item.get("stage") for item in selected]
    expected = (
        EXPECTED_GATE6_LIFECYCLE_STAGES
        if test_name == "go_supervisor_postgres_lifecycle"
        else EXPECTED_GATE6_CRASH_STAGES
    )
    require(stages == expected, f"Gate 6 {test_name} stage order differs")
    return {item["stage"]: item["details"] for item in selected}


def verify_gate6(
    directory: Path,
    source_sha: str,
    run_id: str,
    run_attempt: int,
    artifact_id: int,
) -> dict[str, Any]:
    require_artifact_id(artifact_id, "Gate 6")
    require(run_attempt > 0, "Gate 6 run attempt must be positive")
    manifest_path = directory / "manifest.json"
    require(manifest_path.is_file(), "Gate 6 artifact is missing manifest.json")
    manifest = read_json(manifest_path)
    verify_source_sha(manifest, source_sha, "Gate 6")
    require(manifest.get("manifest_schema_version") == GATE6_MANIFEST_SCHEMA,
            "Gate 6 manifest schema differs")
    require(str(manifest.get("run_id")) == str(run_id),
            "Gate 6 run ID does not match the selected exact-head workflow run")
    require(manifest.get("event_name") == "push",
            "Gate 6 evidence must be from the exact integration push")
    require(manifest.get("workflow") == GATE6_WORKFLOW, "Unexpected Gate 6 workflow")
    require(manifest.get("record_count") == 19,
            "Go Gate 6 must contain 19 lifecycle evidence records")
    expected_tests = [
        "go_supervisor_postgres_lifecycle",
        "go_supervisor_process_crash_recovery",
    ]
    require(manifest.get("test_names") == expected_tests,
            "Go Gate 6 test identities differ")
    fixture_ids = manifest.get("fixture_ids", [])
    schemas = manifest.get("schemas", [])
    require(len(fixture_ids) == 4 and len(set(fixture_ids)) == 4,
            "Go Gate 6 must identify four distinct synthetic fixture IDs")
    require(len(schemas) == 2 and len(set(schemas)) == 2,
            "Go Gate 6 must use two isolated PostgreSQL schemas")
    postgres_versions = manifest.get("postgres_versions", [])
    require(
        len(postgres_versions) == 1 and "16.4" in postgres_versions[0],
        "Go Gate 6 PostgreSQL version is not pinned to 16.4",
    )

    artifacts = manifest.get("artifacts", [])
    require(len(artifacts) == 1, "Go Gate 6 must contain exactly one JSONL artifact")
    artifact = artifacts[0]
    relative_path = artifact.get("path")
    require(
        isinstance(relative_path, str) and Path(relative_path).name == relative_path,
        "Go Gate 6 JSONL artifact path must be a safe filename",
    )
    trace_path = directory / relative_path
    require(trace_path.is_file(), "Go Gate 6 JSONL evidence file is missing")
    trace_sha = sha256_file(trace_path)
    require(trace_sha == artifact.get("sha256"), "Go Gate 6 JSONL checksum mismatch")
    require(artifact.get("record_count") == 19, "Go Gate 6 artifact record count differs")
    records = [
        json.loads(line)
        for line in trace_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    require(len(records) == 19, "Go Gate 6 JSONL record count mismatch")
    for item in records:
        require(item.get("schema_version") == GATE6_TRACE_SCHEMA,
                "Go Gate 6 trace schema differs")
        require(item.get("source_sha") == source_sha,
                "Go Gate 6 trace contains a different source SHA")
        require(str(item.get("run_id")) == str(run_id),
                "Go Gate 6 trace contains a different run ID")
        require(item.get("workflow") == GATE6_WORKFLOW,
                "Go Gate 6 trace contains a different workflow")
        require(item.get("postgres_version") and "16.4" in item["postgres_version"],
                "Go Gate 6 trace PostgreSQL version differs")
        require(isinstance(item.get("details"), dict),
                "Go Gate 6 trace details must be an object")

    lifecycle = _details_by_stage(records, "go_supervisor_postgres_lifecycle")
    crash = _details_by_stage(records, "go_supervisor_process_crash_recovery")
    admitted = lifecycle["job_admitted_via_http"]
    completed = lifecycle["job_completed"]
    unregistered = lifecycle["execution_handle_unregistered"]
    claimed = lifecycle["execution_claimed"]
    stop_created = lifecycle["stop_command_created"]
    stopped = lifecycle["worker_stop_confirmed"]
    acknowledged = lifecycle["durable_acknowledgement_committed"]
    shutdown_claimed = lifecycle["shutdown_job_claimed"]
    shutdown_running = lifecycle["worker_shutdown_nonterminal"]
    shutdown_reclaimed = lifecycle["lease_reclaimed"]
    shutdown_completed = lifecycle["job_completed_after_restart"]

    require(admitted.get("job_id") in fixture_ids and admitted.get("state") == "queued",
            "Go Gate 6 HTTP admission evidence differs")
    require(completed.get("attempt_count") == 1 and completed.get("execution_generation") == 1,
            "Go Gate 6 completed-job generation differs")
    require(unregistered.get("active_execution_count") == 0,
            "Go Gate 6 execution handle was not unregistered")
    cancel_job = claimed.get("job_id")
    require(cancel_job in fixture_ids and claimed.get("execution_generation") == 1,
            "Go Gate 6 cancellation job claim differs")
    require(stop_created.get("job_id") == cancel_job
            and stop_created.get("cancellation_state") == "cancellation_requested",
            "Go Gate 6 durable stop command differs")
    require(stopped.get("job_id") == cancel_job
            and stopped.get("active_execution_count") == 0,
            "Go Gate 6 worker stop was not confirmed")
    require(acknowledged.get("job_id") == cancel_job
            and acknowledged.get("acknowledgement_count") == 1
            and acknowledged.get("terminal_state") == "cancelled",
            "Go Gate 6 durable cancellation acknowledgement differs")
    shutdown_job = shutdown_claimed.get("job_id")
    require(shutdown_job in fixture_ids and shutdown_claimed.get("processed_items") == 100
            and shutdown_claimed.get("execution_generation") == 1,
            "Go Gate 6 shutdown checkpoint differs")
    require(shutdown_running.get("job_state") == "running"
            and shutdown_running.get("attempt_count") == 1
            and shutdown_running.get("execution_generation") == 1,
            "Go Gate 6 shutdown did not preserve a non-terminal job")
    require(shutdown_reclaimed.get("attempt_count") == 2
            and shutdown_reclaimed.get("execution_generation") == 2,
            "Go Gate 6 shutdown lease was not reclaimed")
    require(shutdown_completed.get("attempt_count") == 2
            and shutdown_completed.get("execution_generation") == 2,
            "Go Gate 6 shutdown recovery generation differs")

    crash_admitted = crash["job_admitted"]
    page = crash["page_committed_before_process_crash"]
    killed = crash["worker_process_killed"]
    expired = crash["crashed_worker_lease_expired"]
    reclaimed = crash["lease_reclaimed_after_process_restart"]
    crash_completed = crash["job_completed_after_process_restart"]
    integrity = crash["recovery_integrity_verified"]
    replay = crash["idempotency_replay_after_process_restart"]
    require(crash_admitted.get("job_id") in fixture_ids
            and crash_admitted.get("attempt_count") == 1,
            "Go Gate 6 crash-admitted job identity differs")
    require(page.get("processed_items") == 100
            and page.get("execution_generation") == 1
            and page.get("attempt_count") == 1,
            "Go Gate 6 did not prove a durable pre-crash page")
    require(killed.get("kill_confirmed") is True
            and isinstance(killed.get("worker_pid"), int)
            and killed.get("worker_pid") > 0,
            "Go Gate 6 did not prove an OS process kill")
    require(expired.get("execution_generation") == 1
            and expired.get("attempt_count") == 1,
            "Go Gate 6 crashed-worker lease-expiry evidence differs")
    require(reclaimed.get("execution_generation") == 2
            and reclaimed.get("attempt_count") == 2,
            "Go Gate 6 did not prove generation-fenced lease reclaim")
    require(crash_completed.get("job_state") == "completed"
            and crash_completed.get("processed_items") == 5250
            and crash_completed.get("projection_rows") == 5250,
            "Go Gate 6 recovered job or projection counts differ")
    require(integrity == {
        "delivered_events": 1,
        "jobs": 1,
        "outbox_events": 1,
        "rebuild_runs": 1,
        "worker_results": 1,
    }, "Go Gate 6 recovery integrity counts differ")
    require(replay.get("job_count") == 1
            and replay.get("outbox_count") == 1
            and replay.get("same_job") is True,
            "Go Gate 6 post-restart idempotency replay failed")

    return {
        "workflow_run_id": str(run_id),
        "workflow_run_attempt": run_attempt,
        "artifact_id": artifact_id,
        "artifact_name": f"e002-go-gate6-{source_sha}",
        "manifest_sha256": sha256_file(manifest_path),
        "jsonl_sha256": trace_sha,
        "record_count": manifest["record_count"],
        "fixture_ids": fixture_ids,
        "schemas": schemas,
        "test_names": expected_tests,
        "postgres_version": postgres_versions[0],
        "recovery": {
            "pre_crash_processed_items": page["processed_items"],
            "initial_generation": page["execution_generation"],
            "initial_attempt_count": page["attempt_count"],
            "recovered_generation": reclaimed["execution_generation"],
            "recovered_attempt_count": reclaimed["attempt_count"],
            "final_processed_items": crash_completed["processed_items"],
            "projection_rows": crash_completed["projection_rows"],
            "rebuild_runs": integrity["rebuild_runs"],
            "delivered_events": integrity["delivered_events"],
            "worker_results": integrity["worker_results"],
            "idempotency_replay": replay,
        },
    }


def build_gate7_manifest(
    source_sha: str,
    gate5: dict[str, Any],
    gate6: dict[str, Any],
    verifier_sha256: str,
) -> dict[str, Any]:
    return {
        "schema_version": "e002.go.attempt2.gate7.v1",
        "status": "pass",
        "candidate": "Go/net/http",
        "attempt": 2,
        "source_sha": source_sha,
        "gates": {
            "gate_1": {
                "status": "accepted",
                "evidence_ref": "Issue #483 verified checkpoint: Gate 1 merged; not re-evaluated by this aggregator",
            },
            "gate_2": {
                "status": "accepted",
                "evidence_ref": "Issue #483 verified checkpoint: Gate 2 merged; not re-evaluated by this aggregator",
            },
            "gate_3": {
                "status": "accepted",
                "evidence_ref": "Issue #483 verified checkpoint: Gate 3 merged; not re-evaluated by this aggregator",
            },
            "gate_4": {
                "status": "accepted",
                "pull_request": 562,
                "merge_commit_sha": GATE4_MERGE_SHA,
                "option_a_followup_pull_request": 693,
                "option_a_followup_merge_commit_sha": GATE4_OPTION_A_FOLLOWUP_MERGE_SHA,
            },
            "gate_5": {"status": "accepted", **gate5},
            "gate_6": {"status": "accepted", **gate6},
            "gate_7": {"status": "accepted", "verifier_sha256": verifier_sha256},
        },
        "provenance": {
            "postgres_version": gate5["postgres_version"],
            "go": gate5["go"],
            "go_mod_sha256": gate5["go_mod_sha256"],
            "go_sum_sha256": gate5["go_sum_sha256"],
            "gate6_postgres_version": gate6["postgres_version"],
            "workload_spec_sha256": gate5["workload_spec_sha256"],
            "fixture_sha256": gate5["fixture_sha256"],
            "schedule_sha256": gate5["schedule_sha256"],
            "candidate_config_sha256": gate5["candidate_config_sha256"],
            "binary_sha256": gate5["binary_sha256"],
        },
        "decision_boundary": {
            "controlled_benchmark_host": False,
            "capacity_score": None,
            "performance_claim": False,
            "measurement_class": "functional_conformance_only",
            "paired_semantic_trace_equivalence": "pending Rust/Go pair",
            "runtime_selection": "No Selection",
        },
        "workflow_run_ids": {
            "gate_5": gate5["workflow_run_id"],
            "gate_6": gate6["workflow_run_id"],
        },
        "workflow_run_attempts": {
            "gate_5": gate5["workflow_run_attempt"],
            "gate_6": gate6["workflow_run_attempt"],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--gate5-run-id", required=True)
    parser.add_argument("--gate5-run-attempt", type=int, required=True)
    parser.add_argument("--gate5-artifact-id", type=int, required=True)
    parser.add_argument("--gate6-run-id", required=True)
    parser.add_argument("--gate6-run-attempt", type=int, required=True)
    parser.add_argument("--gate6-artifact-id", type=int, required=True)
    parser.add_argument("--gate5-dir", type=Path, required=True)
    parser.add_argument("--gate6-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    try:
        gate5 = verify_gate5(
            args.gate5_dir,
            args.source_sha,
            args.gate5_run_id,
            args.gate5_run_attempt,
            args.gate5_artifact_id,
        )
        gate6 = verify_gate6(
            args.gate6_dir,
            args.source_sha,
            args.gate6_run_id,
            args.gate6_run_attempt,
            args.gate6_artifact_id,
        )
        verifier_sha = sha256_file(Path(__file__))
        manifest = build_gate7_manifest(args.source_sha, gate5, gate6, verifier_sha)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        payload = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
        args.output.write_bytes(payload)
        sidecar = args.output.with_suffix(args.output.suffix + ".sha256")
        sidecar.write_text(
            f"{sha256_bytes(payload)}  {args.output.name}\n",
            encoding="utf-8",
        )
        print(json.dumps({
            "status": "pass",
            "source_sha": args.source_sha,
            "gate5_run_id": args.gate5_run_id,
            "gate5_run_attempt": args.gate5_run_attempt,
            "gate6_run_id": args.gate6_run_id,
            "gate6_run_attempt": args.gate6_run_attempt,
            "gate5_artifact_id": args.gate5_artifact_id,
            "gate6_artifact_id": args.gate6_artifact_id,
            "manifest": str(args.output),
            "manifest_sha256": sha256_bytes(payload),
            "runtime_selection": "No Selection",
        }, sort_keys=True))
        return 0
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        print(f"Go Gate 7 evidence validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
