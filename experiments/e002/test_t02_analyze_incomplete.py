import unittest

from t02.analyze_cohort import analyze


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

    def test_missing_preregistration_attestation_is_rejected(self):
        data = partial_input()
        data["preregistration_attestation"] = {}
        with self.assertRaisesRegex(ValueError, "frozen_preregistration_attestation_required"):
            analyze(data)


if __name__ == "__main__":
    unittest.main()
