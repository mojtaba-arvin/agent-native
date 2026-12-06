from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from gate7_acceptance import (
    EXPECTED_GATE6_CRASH_STAGES,
    EXPECTED_GATE6_LIFECYCLE_STAGES,
    build_gate7_manifest,
    verify_gate6,
)


SOURCE_SHA = "a" * 40
RUN_ID = "1234567890"
WORKFLOW = "E-002 Go Gate 6 crash recovery"
POSTGRES = "16.4 (Debian 16.4-1.pgdg120+2)"
FIXTURE_IDS = ["fixture-a", "fixture-b", "fixture-c", "fixture-d"]


def _record(test_name: str, schema: str, stage: str, details: dict[str, object]) -> dict[str, object]:
    return {
        "schema_version": "e002.lifecycle.v1",
        "source_sha": SOURCE_SHA,
        "run_id": RUN_ID,
        "workflow": WORKFLOW,
        "trace_id": f"{RUN_ID}:{test_name}",
        "test_name": test_name,
        "schema": schema,
        "postgres_version": POSTGRES,
        "stage": stage,
        "observed_at_ms": 1,
        "details": details,
    }


def _gate6_fixture(directory: Path) -> None:
    lifecycle_schema = "e002_go_supervisor_test_lifecycle"
    crash_schema = "e002_go_supervisor_test_crash"
    lifecycle_details = [
        {"job_id": FIXTURE_IDS[0], "state": "queued"},
        {"attempt_count": 1, "execution_generation": 1},
        {"active_execution_count": 0},
        {"execution_generation": 1, "job_id": FIXTURE_IDS[1]},
        {"cancellation_state": "cancellation_requested", "job_id": FIXTURE_IDS[1]},
        {"active_execution_count": 0, "job_id": FIXTURE_IDS[1]},
        {"acknowledgement_count": 1, "job_id": FIXTURE_IDS[1], "terminal_state": "cancelled"},
        {"execution_generation": 1, "job_id": FIXTURE_IDS[2], "processed_items": 100},
        {"attempt_count": 1, "execution_generation": 1, "job_state": "running"},
        {"attempt_count": 2, "execution_generation": 2},
        {"attempt_count": 2, "execution_generation": 2},
    ]
    crash_details = [
        {"attempt_count": 1, "job_id": FIXTURE_IDS[3]},
        {"attempt_count": 1, "execution_generation": 1, "processed_items": 100},
        {"kill_confirmed": True, "worker_pid": 1234},
        {"attempt_count": 1, "execution_generation": 1},
        {"attempt_count": 2, "execution_generation": 2},
        {"job_state": "completed", "processed_items": 5250, "projection_rows": 5250},
        {"delivered_events": 1, "jobs": 1, "outbox_events": 1, "rebuild_runs": 1, "worker_results": 1},
        {"job_count": 1, "outbox_count": 1, "same_job": True},
    ]
    records = [
        _record("go_supervisor_postgres_lifecycle", lifecycle_schema, stage, details)
        for stage, details in zip(EXPECTED_GATE6_LIFECYCLE_STAGES, lifecycle_details, strict=True)
    ]
    records.extend(
        _record("go_supervisor_process_crash_recovery", crash_schema, stage, details)
        for stage, details in zip(EXPECTED_GATE6_CRASH_STAGES, crash_details, strict=True)
    )
    trace_bytes = b"".join(
        (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
        for record in records
    )
    trace_name = "go-supervisor-postgres-lifecycle.jsonl"
    (directory / trace_name).write_bytes(trace_bytes)
    manifest = {
        "manifest_schema_version": "e002.lifecycle.manifest.v1",
        "source_sha": SOURCE_SHA,
        "run_id": RUN_ID,
        "workflow": WORKFLOW,
        "event_name": "push",
        "test_command": "go test -tags e002test -run TestGoSupervisorProcessCrashRecovery -count=1 -v .",
        "postgres_versions": [POSTGRES],
        "schemas": [lifecycle_schema, crash_schema],
        "test_names": [
            "go_supervisor_postgres_lifecycle",
            "go_supervisor_process_crash_recovery",
        ],
        "fixture_ids": FIXTURE_IDS,
        "record_count": 19,
        "artifacts": [{
            "path": trace_name,
            "sha256": hashlib.sha256(trace_bytes).hexdigest(),
            "record_count": 19,
        }],
    }
    (directory / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


class GoGate7AcceptanceTests(unittest.TestCase):
    def test_gate6_verifies_the_complete_19_record_go_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            _gate6_fixture(directory)
            evidence = verify_gate6(
                directory, SOURCE_SHA, RUN_ID, run_attempt=1, artifact_id=987654
            )
        self.assertEqual(evidence["record_count"], 19)
        self.assertEqual(evidence["test_names"], [
            "go_supervisor_postgres_lifecycle",
            "go_supervisor_process_crash_recovery",
        ])
        self.assertEqual(evidence["recovery"]["final_processed_items"], 5250)
        self.assertEqual(evidence["workflow_run_attempt"], 1)

    def test_gate6_rejects_a_mixed_source_trace_even_with_updated_file_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            _gate6_fixture(directory)
            trace_path = directory / "go-supervisor-postgres-lifecycle.jsonl"
            records = [
                json.loads(line)
                for line in trace_path.read_text(encoding="utf-8").splitlines()
            ]
            records[0]["source_sha"] = "b" * 40
            trace_bytes = b"".join(
                (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
                for record in records
            )
            trace_path.write_bytes(trace_bytes)
            manifest_path = directory / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["artifacts"][0]["sha256"] = hashlib.sha256(trace_bytes).hexdigest()
            manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
            with self.assertRaisesRegex(ValueError, "different source SHA"):
                verify_gate6(directory, SOURCE_SHA, RUN_ID, run_attempt=1, artifact_id=987654)

    def test_gate7_manifest_preserves_go_attempt_and_non_selection_boundary(self) -> None:
        gate5 = {
            "workflow_run_id": "gate5-run",
            "workflow_run_attempt": "1",
            "artifact_id": 100,
            "artifact_name": "e002-go-gate5-source",
            "postgres_version": POSTGRES,
            "go": "go version go1.23.12 linux/amd64",
            "go_mod_sha256": "1" * 64,
            "go_sum_sha256": "2" * 64,
            "workload_spec_sha256": "3" * 64,
            "fixture_sha256": "4" * 64,
            "schedule_sha256": "5" * 64,
            "candidate_config_sha256": "6" * 64,
            "binary_sha256": "7" * 64,
        }
        gate6 = {
            "workflow_run_id": "gate6-run",
            "workflow_run_attempt": 2,
            "artifact_id": 200,
            "artifact_name": "e002-go-gate6-source",
            "postgres_version": POSTGRES,
        }
        manifest = build_gate7_manifest(
            SOURCE_SHA, gate5, gate6, verifier_sha256="8" * 64
        )
        self.assertEqual(manifest["candidate"], "Go/net/http")
        self.assertEqual(manifest["attempt"], 2)
        self.assertEqual(manifest["gates"]["gate_4"]["pull_request"], 562)
        self.assertEqual(
            manifest["gates"]["gate_4"]["option_a_followup_merge_commit_sha"],
            "b53ccdfcb8fb3c6b14a66a24b0c54725df26fb80",
        )
        self.assertIsNone(manifest["decision_boundary"]["capacity_score"])
        self.assertFalse(manifest["decision_boundary"]["performance_claim"])
        self.assertEqual(manifest["decision_boundary"]["runtime_selection"], "No Selection")
        self.assertEqual(manifest["workflow_run_attempts"]["gate_6"], 2)


if __name__ == "__main__":
    unittest.main()
