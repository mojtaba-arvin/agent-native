import unittest

from t02.analyze_cohort import analyze
from t02.failure_assertions import EXPECTED_ASSERTION_IDS


CANDIDATES = ("Rust/Tokio + Hyper", "Go/net/http")


def partial_input():
    metrics = {
        candidate: [
            {
                "run_id": f"attempt/pair-{index:02d}/{candidate}",
                "pair_id": f"pair-{index:02d}",
                "completed_rps": 100.0,
                "p99_ms": 40.0,
                "cpu_seconds": 10.0,
                "peak_memory_bytes": 100000000,
                "oom_events": 0,
            }
            for index in range(1, 11)
        ]
        for candidate in CANDIDATES
    }
    gates = {
        candidate: {
            "functional_conformance": {"status": "pass"},
            "trace_integrity": {"status": "pass"},
            "throughput": {"status": "pass"},
            "p99": {"status": "pass"},
            "cpu": {"status": "pass"},
            "memory": {"status": "pass"},
            "oom": {"status": "pass"},
            "failure_semantics": {"status": "unmeasured"},
            "startup": {"status": "unmeasured"},
        }
        for candidate in CANDIDATES
    }
    return {
        "schema_version": 2,
        "decision_rule": "D-0015/T02",
        "selection_authorized": False,
        "cohort": {
            "source_sha": "c29572fc6e9588feed6fb6085d39a548a88e5938",
            "workload_spec_sha256": "c" * 64,
        },
        "input_digest_attestation": {
            "status": "verified_by_pinned_runner_source",
            "runner_source_commit": "c29572fc6e9588feed6fb6085d39a548a88e5938",
            "runner_source_sha256": "b" * 64,
            "workload_spec_sha256": "c" * 64,
            "pair_input_hashes_checked_before_execution": True,
            "published_input_file_hashes_verified_by_archive_manifest": True,
        },
        "preregistration_attestation": {"raw_preregistration_sha256": "a" * 64},
        "evidence_gaps": [
            {"id": "startup_ms_missing", "field": "startup_ms", "reason": "Not captured."},
            {"id": "failure_assertions_missing", "field": "failure_assertions_passed/total", "reason": "Not captured."},
            {"id": "bootstrap_seed_missing", "field": "bootstrap_seed", "reason": "Not preregistered."},
        ],
        "run_level_metrics": metrics,
        "run_level_medians": {candidate: {"p99_ms": 40.0} for candidate in CANDIDATES},
        "stability": {candidate: {"p99_ms": {"median": 40.0, "minimum": 35.0, "maximum": 45.0}} for candidate in CANDIDATES},
        "hard_gate_observations": gates,
    }


class IncompleteEvidenceAnalysisTests(unittest.TestCase):
    def test_incomplete_cohort_fails_closed_even_when_observed_gates_pass(self):
        report = analyze(partial_input())
        self.assertEqual(report["selection"], "no_selection")
        self.assertFalse(report["evidence_complete"])
        self.assertIsNone(report["scores"])
        self.assertIsNone(report["bootstrap"])
        self.assertIsNone(report["weight_sensitivity"])
        self.assertEqual(report["hard_gate_observations"]["Rust/Tokio + Hyper"]["failure_semantics"]["status"], "unmeasured")
        self.assertEqual(len(report["run_level_metrics"]["Go/net/http"]), 10)

    def test_missing_gap_list_is_rejected(self):
        data = partial_input()
        data["evidence_gaps"] = []
        with self.assertRaisesRegex(ValueError, "schema_v2_requires_explicit_evidence_gaps"):
            analyze(data)

    def test_verified_startup_and_bootstrap_inputs_survive_other_missing_evidence(self):
        data = partial_input()
        data["cohort"]["randomization_seed"] = "00000000000000000000000000000001"
        data["preregistration_attestation"]["bootstrap_seed"] = 42
        data["preregistration_attestation"]["bootstrap_resamples"] = 10000
        data["evidence_gaps"] = [
            {"id": "failure_assertions_missing", "field": "failure_assertions_passed/total", "reason": "The registered suite is not complete."}
        ]
        for candidate in CANDIDATES:
            for index, run in enumerate(data["run_level_metrics"][candidate]):
                start = 1_000_000 + index * 10_000_000
                ready = start + 125_000_000
                run["startup_ms"] = 125.0
                run["startup_measurement"] = {
                    "clock": "CLOCK_MONOTONIC",
                    "start_monotonic_ns": start,
                    "ready_monotonic_ns": ready,
                    "ready_probe": "GET /health returned a successful response",
                }
            data["run_level_medians"][candidate]["startup_ms"] = 125.0
            data["stability"][candidate]["startup_ms"] = {
                "median": 125.0, "minimum": 125.0, "maximum": 125.0
            }
        report = analyze(data)
        self.assertEqual(report["selection"], "no_selection")
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["run_level_metrics"][CANDIDATES[0]][0]["startup_ms"], 125.0)
        self.assertEqual(report["preregistration_attestation"]["bootstrap_seed"], 42)

    def test_unmeasured_per_run_failure_suite_is_preserved_and_cannot_select(self):
        data = partial_input()
        digest = "d" * 64
        data["preregistration_attestation"]["failure_assertion_set_sha256"] = digest
        data["preregistration_attestation"]["failure_assertion_executor_ready"] = True
        for candidate in CANDIDATES:
            for run in data["run_level_metrics"][candidate]:
                run.update({
                    "failure_assertions_passed": 0,
                    "failure_assertions_failed": 0,
                    "failure_assertions_unmeasured": 9,
                    "failure_assertions_total": 9,
                    "failure_assertion_set_sha256": digest,
                    "failure_assertion_status": "unmeasured",
                    "failure_assertion_results": [
                        {"id": assertion_id, "status": "unmeasured", "reason": "Suite not executed."}
                        for assertion_id in EXPECTED_ASSERTION_IDS
                    ],
                })
        report = analyze(data)
        self.assertEqual(report["selection"], "no_selection")
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(
            report["run_level_metrics"][CANDIDATES[0]][0]["failure_assertions_unmeasured"],
            9,
        )

    def test_missing_startup_without_an_explicit_gap_is_rejected(self):
        data = partial_input()
        data["evidence_gaps"] = [
            gap for gap in data["evidence_gaps"] if gap["id"] != "startup_ms_missing"
        ]
        with self.assertRaisesRegex(ValueError, "startup_ms_missing_or_invalid"):
            analyze(data)

    def test_startup_measurement_without_startup_ms_is_rejected(self):
        data = partial_input()
        data["run_level_metrics"][CANDIDATES[0]][0]["startup_measurement"] = {
            "clock": "CLOCK_MONOTONIC",
            "start_monotonic_ns": 1_000_000,
            "ready_monotonic_ns": 101_000_000,
            "ready_probe": "GET /health returned a successful response",
        }
        with self.assertRaisesRegex(ValueError, "startup_ms_missing_or_invalid"):
            analyze(data)

    def test_synthetic_startup_value_is_rejected(self):
        data = partial_input()
        data["run_level_metrics"]["Rust/Tokio + Hyper"][0]["startup_ms"] = 0
        with self.assertRaisesRegex(ValueError, "must not be synthesized"):
            analyze(data)

    def test_invalid_hard_gate_state_is_rejected(self):
        data = partial_input()
        data["hard_gate_observations"]["Go/net/http"]["failure_semantics"]["status"] = "pass"
        with self.assertRaisesRegex(ValueError, "hard_gate_status_must_be_pass_fail_or_unmeasured"):
            data["hard_gate_observations"]["Go/net/http"]["failure_semantics"]["status"] = "unknown"
            analyze(data)

    def test_missing_runner_input_digest_attestation_is_rejected(self):
        data = partial_input()
        data.pop("input_digest_attestation")
        with self.assertRaisesRegex(ValueError, "schema_v2_pair_input_digest_attestation_required"):
            analyze(data)

    def test_workload_spec_attestation_mismatch_is_rejected(self):
        data = partial_input()
        data["input_digest_attestation"]["workload_spec_sha256"] = "d" * 64
        with self.assertRaisesRegex(ValueError, "schema_v2_workload_spec_attestation_mismatch"):
            analyze(data)

    def test_missing_preregistration_attestation_is_rejected(self):
        data = partial_input()
        data["preregistration_attestation"] = {}
        with self.assertRaisesRegex(ValueError, "frozen_preregistration_attestation_required"):
            analyze(data)


if __name__ == "__main__":
    unittest.main()
