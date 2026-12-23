from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "t02"))
from unittest.mock import patch

from failure_assertions import EXPECTED_ASSERTION_IDS
from failure_assertion_executor import CandidateServer, DEFAULT_PORT, api, execute_suite, make_schema, marker_count, response_ids, storage_contract, submit_job_checked
from validate_candidate_test_hooks import validate as validate_candidate_test_hooks


class FailureAssertionExecutorTests(unittest.TestCase):
    def test_storage_contract_maps_candidate_specific_stop_records(self):
        self.assertEqual(
            storage_contract("go"),
            {
                "stop_outbox_table": "e002_v01_stop_outbox",
                "stop_outbox_job_predicate": "job_id=%s::uuid",
                "stop_ack_table": "e002_v01_stop_acks",
            },
        )
        self.assertEqual(
            storage_contract("rust"),
            {
                "stop_outbox_table": "e002_outbox",
                "stop_outbox_job_predicate": "operation_id='jobs.stop' AND payload_json::jsonb->'payload'->>'job_id'=%s",
                "stop_ack_table": "e002_worker_stop_acks",
            },
        )
        with self.assertRaises(ValueError):
            storage_contract("unknown")

    def test_response_ids_unwraps_standard_data_envelopes(self):
        self.assertEqual(response_ids("/items", {"data": {"id": "item-1"}}), (None, "item-1"))
        self.assertEqual(response_ids("/items/rebuild", {"data": {"job_id": "job-1"}}), ("job-1", None))

    def test_submit_job_checked_uses_returned_http_status_and_job_id(self):
        with patch(
            "failure_assertion_executor.submit_job",
            return_value=("job-1", 202, {"data": {"job_id": "job-1"}}),
        ):
            self.assertEqual(
                submit_job_checked("postgresql://unused", "t02fa_test", "token", "key"),
                "job-1",
            )

    def test_candidate_server_defaults_to_an_available_ephemeral_port(self):
        with tempfile.TemporaryDirectory() as temporary:
            server = CandidateServer(
                candidate="rust",
                binary=Path(__file__),
                dsn="postgresql://unused",
                schema="t02fa_port_test",
                log_path=Path(temporary) / "candidate.log",
            )
            self.assertNotEqual(server.port, DEFAULT_PORT)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind(("127.0.0.1", server.port))

    def test_candidate_server_restores_shared_api_port_after_stop(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch("failure_assertion_executor.api.PORT", DEFAULT_PORT):
                with patch("failure_assertion_executor.subprocess.Popen") as popen:
                    server = CandidateServer(
                        candidate="go",
                        binary=Path(__file__),
                        dsn="postgresql://unused",
                        schema="t02fa_port_test",
                        log_path=Path(temporary) / "candidate.log",
                        port=19081,
                    )
                    server.wait_ready = lambda: None
                    popen.return_value.poll.return_value = None
                    server.start(worker=False)
                    self.assertEqual(api.PORT, 19081)
                    server.stop()
                    self.assertEqual(api.PORT, DEFAULT_PORT)

    def test_schema_names_are_candidate_and_scenario_scoped(self):
        schema = make_schema("t02fa", "rust", "pair-01-seed-01", "worker-crash")
        self.assertRegex(schema, r"^[a-z][a-z0-9_]{0,62}$")
        self.assertIn("rust", schema)
        self.assertIn("worker_crash", schema)

    def test_marker_count_is_fail_closed_for_missing_or_malformed_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            marker = Path(temporary) / "crash.marker"
            self.assertEqual(marker_count(marker), 0)
            Path(str(marker) + ".count").write_text("3", encoding="utf-8")
            self.assertEqual(marker_count(marker), 3)
            Path(str(marker) + ".count").write_text("not-a-count", encoding="utf-8")
            self.assertEqual(marker_count(marker), 0)

    def test_executor_writes_one_evidence_record_for_each_registered_assertion(self):
        def success(*_args, **_kwargs):
            return {"fixture": "candidate-neutral"}

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            with (
                patch("failure_assertion_executor.run_overload", success),
                patch("failure_assertion_executor.run_deadline", success),
                patch("failure_assertion_executor.run_cancellation_and_inbox", success),
                patch("failure_assertion_executor.run_crash_and_outbox", success),
                patch("failure_assertion_executor.run_retry_exhaustion", success),
                patch("failure_assertion_executor.run_idempotent_replay", success),
                patch("failure_assertion_executor.run_tenant_integrity", success),
            ):
                results = execute_suite(
                    candidate="go",
                    binary=Path(__file__),
                    dsn="postgresql://unused",
                    schema_prefix="t02fa",
                    output_dir=output,
                    source_sha="a" * 40,
                    run_id="unit-test-run",
                )

            self.assertEqual([item["id"] for item in results], list(EXPECTED_ASSERTION_IDS))
            self.assertTrue(all(item["status"] == "pass" for item in results))
            suite = json.loads((output / "failure_assertion_suite.json").read_text(encoding="utf-8"))
            self.assertEqual(suite["candidate"], "go")
            self.assertEqual(suite["source_sha"], "a" * 40)
            self.assertEqual(len(suite["results"]), len(EXPECTED_ASSERTION_IDS))
            for result in results:
                evidence_path = output / result["evidence_ref"]
                self.assertTrue(evidence_path.is_file())
                evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
                self.assertEqual(evidence["status"], "pass")
                self.assertEqual(evidence["assertion_id"], result["id"])

    def test_failed_shared_scenario_fails_both_mapped_assertions(self):
        def success(*_args, **_kwargs):
            return {"fixture": "candidate-neutral"}

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            with (
                patch("failure_assertion_executor.run_overload", success),
                patch("failure_assertion_executor.run_deadline", success),
                patch(
                    "failure_assertion_executor.run_cancellation_and_inbox",
                    side_effect=RuntimeError("injected cancellation consumer failure"),
                ),
                patch("failure_assertion_executor.run_crash_and_outbox", success),
                patch("failure_assertion_executor.run_retry_exhaustion", success),
                patch("failure_assertion_executor.run_idempotent_replay", success),
                patch("failure_assertion_executor.run_tenant_integrity", success),
            ):
                results = execute_suite(
                    candidate="rust",
                    binary=Path(__file__),
                    dsn="postgresql://unused",
                    schema_prefix="t02fa",
                    output_dir=output,
                    source_sha="b" * 40,
                    run_id="unit-test-failure",
                )

            by_id = {item["id"]: item for item in results}
            self.assertEqual(by_id["cancellation_acknowledgement"]["status"], "fail")
            self.assertEqual(by_id["inbox_deduplication"]["status"], "fail")
            self.assertEqual(by_id["deadline_expiry"]["status"], "pass")


class CandidateTestHookPolicyTests(unittest.TestCase):
    def test_pr_changes_only_test_gated_candidate_hooks(self):
        if os.environ.get("GITHUB_EVENT_NAME") not in {"pull_request", "pull_request_review"}:
            self.skipTest("candidate hook diff validation is PR-only")
        base_ref = os.environ.get("GITHUB_BASE_REF", "main")
        base = subprocess.run(
            ["git", "merge-base", "HEAD", f"origin/{base_ref}"],
            check=True, text=True, capture_output=True,
        ).stdout.strip()
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], check=True, text=True, capture_output=True,
        ).stdout.strip()
        changed_paths = subprocess.run(
            ["git", "diff", "--name-only", base, head],
            check=True, text=True, capture_output=True,
        ).stdout.splitlines()
        if not any(path.startswith(("experiments/e002/go/", "experiments/e002/rust/")) for path in changed_paths):
            self.skipTest("PR does not modify candidate test hooks")
        validate_candidate_test_hooks(base, head)


if __name__ == "__main__":
    unittest.main()
