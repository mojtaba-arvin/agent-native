import unittest

from gate7_acceptance import (
    EXPECTED_GATE6_STAGES,
    build_gate7_manifest,
    verify_source_sha,
)


class RustGate7AcceptanceTests(unittest.TestCase):
    def test_exact_source_sha_is_required(self):
        with self.assertRaisesRegex(ValueError, "source SHA differs"):
            verify_source_sha({"source_sha": "old-head"}, "current-head", "Gate 5")

    def test_manifest_keeps_runtime_selection_deferred(self):
        gate5 = {
            "workflow_run_id": "100",
            "manifest_sha256": "a" * 64,
            "raw_trace_sha256": "b" * 64,
            "schedule_sha256": "c" * 64,
            "binary_sha256": "d" * 64,
            "candidate_config_sha256": "e" * 64,
            "fixture_sha256": "f" * 64,
            "workload_spec_sha256": "1" * 64,
            "postgres_version": "16.4",
            "rustc": "rustc 1.100.0",
            "cargo": "cargo 1.100.0",
            "request_count": 5000,
            "raw_trace_count": 5006,
            "database_counts": {"jobs": 501},
        }
        gate6 = {
            "workflow_run_id": "101",
            "manifest_sha256": "2" * 64,
            "jsonl_sha256": "3" * 64,
            "record_count": 8,
            "fixture_ids": ["00000000-0000-0000-0000-000000000001"],
            "postgres_version": "16.4",
            "recovery": {"execution_generation": 2},
        }
        manifest = build_gate7_manifest(
            "current-head", "100", "101", gate5, gate6, "4" * 64
        )
        self.assertEqual(manifest["status"], "pass")
        self.assertEqual(manifest["source_sha"], "current-head")
        self.assertEqual(manifest["decision_boundary"]["runtime_selection"], "No Selection")
        self.assertIsNone(manifest["decision_boundary"]["capacity_score"])
        self.assertFalse(manifest["decision_boundary"]["performance_claim"])
        self.assertEqual(
            manifest["decision_boundary"]["paired_semantic_trace_equivalence"],
            "pending Go Attempt 2",
        )

    def test_gate6_stage_order_is_explicit_and_complete(self):
        self.assertEqual(len(EXPECTED_GATE6_STAGES), 8)
        self.assertEqual(len(set(EXPECTED_GATE6_STAGES)), 8)
        self.assertLess(
            EXPECTED_GATE6_STAGES.index("worker_process_killed"),
            EXPECTED_GATE6_STAGES.index("lease_reclaimed_after_process_restart"),
        )
        self.assertLess(
            EXPECTED_GATE6_STAGES.index("lease_reclaimed_after_process_restart"),
            EXPECTED_GATE6_STAGES.index("idempotency_replay_after_process_restart"),
        )


if __name__ == "__main__":
    unittest.main()
