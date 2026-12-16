#!/usr/bin/env python3
"""Verify same-source Rust Gate 5 and Gate 6 artifacts and emit Gate 7 provenance."""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path
from typing import Any


EXPECTED_MIX = {
    "authorized_read": 3000,
    "validate_plan": 1000,
    "durable_job_admission": 500,
    "expected_denial": 500,
}
EXPECTED_GATE6_STAGES = [
    "job_admitted",
    "page_committed_before_process_crash",
    "worker_process_killed",
    "crashed_worker_lease_expired",
    "lease_reclaimed_after_process_restart",
    "job_completed_after_process_restart",
    "recovery_integrity_verified",
    "idempotency_replay_after_process_restart",
]
GATE4_MERGE_SHA = "2c9ed4554700735a99b108132aba2f42412e2d61"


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


def verify_source_sha(manifest: dict[str, Any], source_sha: str, gate: str) -> None:
    require(
        manifest.get("source_sha") == source_sha,
        f"{gate} source SHA differs from Gate 7 head",
    )


def verify_gate5(directory: Path, source_sha: str, run_id: str) -> dict[str, Any]:
    manifest_path = directory / "run_manifest.json"
    raw_path = directory / "raw_trace.jsonl"
    schedule_path = directory / "request_schedule.json"
    sidecar_path = directory / "run_manifest.sha256"
    for path in (manifest_path, raw_path, schedule_path, sidecar_path):
        require(path.is_file(), f"Gate 5 artifact is missing {path.name}")

    manifest = read_json(manifest_path)
    sidecar_sha = sidecar_path.read_text(encoding="utf-8").split()[0]
    manifest_sha = sha256_file(manifest_path)
    require(manifest_sha == sidecar_sha, "Gate 5 manifest sidecar checksum mismatch")
    raw_sha = sha256_file(raw_path)
    schedule_sha = sha256_bytes(schedule_path.read_bytes().rstrip(b"\n"))

    verify_source_sha(manifest, source_sha, "Gate 5")
    require(str(manifest.get("github_run_id")) == str(run_id), "Gate 5 run ID does not match the selected exact-head workflow run")
    require(manifest.get("status") == "pass", "Gate 5 manifest is not pass")
    require(manifest.get("failure_count") == 0, "Gate 5 recorded failures")
    require(manifest.get("process_exit_code") == 0, "Gate 5 process did not exit successfully")
    require(manifest.get("request_count") == 5000, "Gate 5 request count differs from the registered 5,000")
    require(manifest.get("raw_trace_count") == 5006, "Gate 5 raw trace count differs from 5,006")
    require(manifest.get("raw_trace_sha256") == raw_sha, "Gate 5 raw trace checksum mismatch")
    require(manifest.get("schedule_sha256") == schedule_sha, "Gate 5 schedule checksum mismatch")
    require(manifest.get("controlled_benchmark_host") is False, "GitHub-hosted run must not be represented as the controlled benchmark host")
    require(manifest.get("capacity_score") is None, "Functional Gate 5 evidence must not contain a capacity score")
    toolchain = manifest.get("toolchain", {})
    require("1.100.0" in toolchain.get("rustc", ""), "Gate 5 rustc version is not pinned to 1.100.0")
    require("1.100.0" in toolchain.get("cargo", ""), "Gate 5 cargo version is not pinned to 1.100.0")

    traces = [json.loads(line) for line in raw_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    require(len(traces) == 5006, "Gate 5 trace file does not contain 5,006 records")
    require(all(item.get("passed") is True for item in traces), "Gate 5 contains a non-passing trace")
    require(all(not item.get("violations") for item in traces), "Gate 5 contains trace violations")
    require(all(item.get("http_status") == item.get("expected_http_status") for item in traces), "Gate 5 contains HTTP status mismatches")
    request_ids = [item.get("request_id") for item in traces]
    require(all(request_ids), "Gate 5 contains a trace without request_id")
    require(len(set(request_ids)) == len(request_ids), "Gate 5 request IDs are not unique")

    classes = collections.Counter(item.get("request_class") for item in traces)
    require({key: classes.get(key, 0) for key in EXPECTED_MIX} == EXPECTED_MIX, "Gate 5 registered 60/20/10/10 mix differs")
    require(classes.get("out_of_mix_probe", 0) == 6, "Gate 5 must retain exactly six out-of-mix probes")

    audit_counts = collections.Counter(item.get("audit_row_count") for item in traces)
    require(audit_counts.get(0, 0) == 1 and audit_counts.get(1, 0) == 5005, "Gate 5 audit-before-response accounting differs")

    by_sequence = {item.get("sequence"): item for item in traces}
    require(set(range(6001, 6007)).issubset(by_sequence), "Gate 5 is missing an out-of-mix probe")
    job_replay = by_sequence[6001]
    audit_failure = by_sequence[6002]
    retry = by_sequence[6003]
    item_create = by_sequence[6004]
    item_replay = by_sequence[6005]
    item_conflict = by_sequence[6006]
    require(job_replay.get("http_status") == 202 and (job_replay.get("audit_record") or {}).get("admission_outcome") == "replayed", "Gate 5 job replay probe failed")
    require(audit_failure.get("http_status") == 500 and audit_failure.get("audit_row_count") == 0 and not audit_failure.get("job_id"), "Gate 5 audit-failure rollback probe failed")
    require(retry.get("http_status") == 202 and (retry.get("audit_record") or {}).get("admission_outcome") == "admitted", "Gate 5 retry after audit failure failed")
    require(item_create.get("http_status") == 201 and item_create.get("resource_id"), "Gate 5 item creation probe failed")
    require(item_replay.get("http_status") == 201 and item_replay.get("resource_id") == item_create.get("resource_id"), "Gate 5 item replay did not return the original resource")
    require(item_conflict.get("http_status") == 409, "Gate 5 same-key/different-payload conflict probe failed")

    counts = manifest.get("database_counts", {})
    expected_counts = {
        "jobs": 501,
        "outbox": 501,
        "delivered_job_events": 501,
        "worker_results": 501,
        "rebuild_runs": 501,
        "projection_rows": 125250,
        "source_items": 250,
        "items_after_probes": 251,
        "audit_rows_after_probes": 5005,
    }
    for key, expected in expected_counts.items():
        require(counts.get(key) == expected, f"Gate 5 database count {key} differs from {expected}")
    require(manifest.get("job_terminal_states") == {"completed": 501}, "Gate 5 contains non-completed durable jobs")

    return {
        "workflow_run_id": str(run_id),
        "workflow_run_attempt": str(manifest.get("github_run_attempt")),
        "manifest_sha256": manifest_sha,
        "raw_trace_sha256": raw_sha,
        "schedule_sha256": schedule_sha,
        "binary_sha256": manifest["binary_sha256"],
        "candidate_config_sha256": manifest["candidate_config_sha256"],
        "fixture_sha256": manifest["fixture_sha256"],
        "workload_spec_sha256": manifest["workload_spec_sha256"],
        "postgres_version": manifest["postgres_server_version"],
        "rustc": manifest["toolchain"]["rustc"],
        "cargo": manifest["toolchain"]["cargo"],
        "request_count": manifest["request_count"],
        "raw_trace_count": manifest["raw_trace_count"],
        "database_counts": counts,
    }


def verify_gate6(directory: Path, source_sha: str, run_id: str) -> dict[str, Any]:
    manifest_path = directory / "manifest.json"
    require(manifest_path.is_file(), "Gate 6 artifact is missing manifest.json")
    manifest = read_json(manifest_path)
    verify_source_sha(manifest, source_sha, "Gate 6")
    require(str(manifest.get("run_id")) == str(run_id), "Gate 6 run ID does not match the selected exact-head workflow run")
    require(manifest.get("event_name") == "push", "Gate 6 evidence must be from the exact integration push")
    require(manifest.get("workflow") == "E-002 Rust Gate 6 crash recovery", "Unexpected Gate 6 workflow")
    require(manifest.get("record_count") == 8, "Gate 6 must contain eight lifecycle evidence records")
    require(manifest.get("test_names") == ["rust_supervisor_process_crash_recovery"], "Gate 6 test identity differs")
    require(len(manifest.get("fixture_ids", [])) == 1, "Gate 6 must identify exactly one synthetic job fixture")
    require(len(manifest.get("schemas", [])) == 1, "Gate 6 must use one isolated PostgreSQL schema")
    require(any("16.4" in value for value in manifest.get("postgres_versions", [])), "Gate 6 PostgreSQL version is not pinned to 16.4")

    artifacts = manifest.get("artifacts", [])
    require(len(artifacts) == 1, "Gate 6 must contain exactly one JSONL artifact")
    trace_path = directory / artifacts[0]["path"]
    require(trace_path.is_file(), "Gate 6 JSONL evidence file is missing")
    trace_sha = sha256_file(trace_path)
    require(trace_sha == artifacts[0].get("sha256"), "Gate 6 JSONL checksum mismatch")
    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    require(len(records) == 8, "Gate 6 JSONL record count mismatch")
    require(all(item.get("source_sha") == source_sha for item in records), "Gate 6 trace contains a different source SHA")
    require(all(str(item.get("run_id")) == str(run_id) for item in records), "Gate 6 trace contains a different run ID")

    stages = [item.get("stage") for item in records]
    require(stages == EXPECTED_GATE6_STAGES, "Gate 6 lifecycle stage order differs")
    by_stage = {item["stage"]: item["details"] for item in records}
    admitted = by_stage["job_admitted"]
    page = by_stage["page_committed_before_process_crash"]
    killed = by_stage["worker_process_killed"]
    reclaimed = by_stage["lease_reclaimed_after_process_restart"]
    completed = by_stage["job_completed_after_process_restart"]
    integrity = by_stage["recovery_integrity_verified"]
    replay = by_stage["idempotency_replay_after_process_restart"]

    require(admitted.get("job_id") == manifest["fixture_ids"][0] and admitted.get("attempt_count") == 1, "Gate 6 admitted-job identity differs")
    require(page.get("processed_items") == 100 and page.get("execution_generation") == 1 and page.get("attempt_count") == 1, "Gate 6 did not prove a durable pre-crash page")
    require(killed.get("kill_confirmed") is True and killed.get("job_state") == "running" and killed.get("worker_pid"), "Gate 6 did not prove an OS process kill while work was non-terminal")
    require(by_stage["crashed_worker_lease_expired"].get("previous_generation") == 1 and by_stage["crashed_worker_lease_expired"].get("previous_attempt_count") == 1, "Gate 6 lease-expiry evidence differs")
    require(reclaimed.get("execution_generation") == 2 and reclaimed.get("attempt_count") == 2, "Gate 6 did not prove generation-fenced lease reclaim")
    require(completed.get("job_state") == "completed" and completed.get("processed_items") == 5250 and completed.get("projection_rows") == 5250, "Gate 6 recovered job or projection counts differ")
    require(integrity == {"delivered_events": 1, "rebuild_runs": 1, "worker_results": 1}, "Gate 6 recovery integrity counts differ")
    require(replay.get("http_status") == 202 and replay.get("jobs") == 1 and replay.get("outbox_events") == 1 and replay.get("same_job") is True, "Gate 6 post-restart idempotency replay failed")

    return {
        "workflow_run_id": str(run_id),
        "manifest_sha256": sha256_file(manifest_path),
        "jsonl_sha256": trace_sha,
        "record_count": manifest["record_count"],
        "fixture_ids": manifest["fixture_ids"],
        "postgres_version": manifest["postgres_versions"][0],
        "recovery": {
            "pre_crash_processed_items": page["processed_items"],
            "initial_generation": page["execution_generation"],
            "initial_attempt_count": page["attempt_count"],
            "recovered_generation": reclaimed["execution_generation"],
            "recovered_attempt_count": reclaimed["attempt_count"],
            "final_processed_items": completed["processed_items"],
            "projection_rows": completed["projection_rows"],
            "rebuild_runs": integrity["rebuild_runs"],
            "delivered_events": integrity["delivered_events"],
            "worker_results": integrity["worker_results"],
            "idempotency_replay": replay,
        },
    }


def build_gate7_manifest(
    source_sha: str,
    gate5_run_id: str,
    gate6_run_id: str,
    gate5: dict[str, Any],
    gate6: dict[str, Any],
    verifier_sha256: str,
) -> dict[str, Any]:
    return {
        "schema_version": "e002.rust.attempt1.gate7.v1",
        "status": "pass",
        "candidate": "Rust/Tokio+Hyper",
        "attempt": 1,
        "source_sha": source_sha,
        "gates": {
            "gate_1": {"status": "accepted", "evidence_ref": "Issue #483 verified checkpoint: Gate 1 merged; not re-evaluated by this aggregator"},
            "gate_2": {"status": "accepted", "evidence_ref": "Issue #483 verified checkpoint: Gate 2 merged; not re-evaluated by this aggregator"},
            "gate_3": {"status": "accepted", "evidence_ref": "Issue #483 verified checkpoint: Gate 3 merged; not re-evaluated by this aggregator"},
            "gate_4": {"status": "accepted", "pull_request": 515, "merge_commit_sha": GATE4_MERGE_SHA},
            "gate_5": {"status": "accepted", **gate5},
            "gate_6": {"status": "accepted", **gate6},
            "gate_7": {"status": "accepted", "verifier_sha256": verifier_sha256},
        },
        "provenance": {
            "postgres_version": gate5["postgres_version"],
            "rustc": gate5["rustc"],
            "cargo": gate5["cargo"],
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
            "paired_semantic_trace_equivalence": "pending Go Attempt 2",
            "runtime_selection": "No Selection",
        },
        "workflow_run_ids": {
            "gate_5": str(gate5_run_id),
            "gate_6": str(gate6_run_id),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--gate5-run-id", required=True)
    parser.add_argument("--gate6-run-id", required=True)
    parser.add_argument("--gate5-dir", type=Path, required=True)
    parser.add_argument("--gate6-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    try:
        gate5 = verify_gate5(args.gate5_dir, args.source_sha, args.gate5_run_id)
        gate6 = verify_gate6(args.gate6_dir, args.source_sha, args.gate6_run_id)
        verifier_sha = sha256_file(Path(__file__))
        manifest = build_gate7_manifest(
            args.source_sha,
            args.gate5_run_id,
            args.gate6_run_id,
            gate5,
            gate6,
            verifier_sha,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        payload = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
        args.output.write_bytes(payload)
        sidecar = args.output.with_suffix(args.output.suffix + ".sha256")
        sidecar.write_text(f"{sha256_bytes(payload)}  {args.output.name}\n", encoding="utf-8")
        print(json.dumps({
            "status": "pass",
            "source_sha": args.source_sha,
            "gate5_run_id": args.gate5_run_id,
            "gate6_run_id": args.gate6_run_id,
            "manifest": str(args.output),
            "manifest_sha256": sha256_bytes(payload),
        }, sort_keys=True))
        return 0
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"Gate 7 evidence validation failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
