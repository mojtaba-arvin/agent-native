#!/usr/bin/env python3
"""Regression tests for the analysis-only T02 cohort evaluator."""

from __future__ import annotations

import unittest

from t02.analyze_cohort import CANDIDATES, analyze, validate_input
from t02.failure_assertions import EXPECTED_ASSERTION_IDS


def evidence() -> dict:
    prereg = {
        "bootstrap_seed": 71,
        "bootstrap_resamples": 10000,
        "failure_assertion_set_sha256": "b" * 64,
        "failure_assertion_executor_ready": True,
        "randomization_seed": "00000000000000000000000000000001",
        "weights": {
            "p99_ms": 25, "completed_rps": 20, "peak_memory_bytes": 15,
            "cpu_seconds": 10, "ecosystem_score": 10, "failure_semantics": 10,
            "startup_ms": 5, "artifact_size_bytes": 5,
        },
        "repetitions_per_candidate": 10,
        "measured_requests_per_repetition": 5000,
        "warmup_requests_per_repetition": 250,
        "concurrency": 32,
        "target_rps": 100,
        "host_fingerprint": "host-sha256",
        "storage_config_digest": "storage-sha256",
        "fixture_digest": "fixture-sha256",
        "request_schedule_digest": "schedule-sha256",
    }
    candidates = {}
    for index, name in enumerate(CANDIDATES):
        runs = []
        for repetition in range(10):
            runs.append({
                "run_id": f"{index}-{repetition}",
                "source_sha": f"{index + 1:040x}",
                "image_digest": "sha256:" + (str(index + 1) * 64),
                "toolchain_version": "pinned-toolchain",
                "pair_id": f"pair-{repetition}",
                "seed": 1000 + repetition,
                "completed_rps": 110 - index * 5,
                "p50_ms": 20 + index * 2,
                "p95_ms": 70 + index * 4,
                "p99_ms": 90 + index * 5,
                "max_ms": 120 + index * 6,
                "peak_memory_bytes": 500_000_000 + index * 50_000_000,
                "cpu_seconds": 20 + index,
                "startup_ms": 100 + index * 10,
                "startup_measurement": {
                    "clock": "CLOCK_MONOTONIC",
                    "start_monotonic_ns": 1_000_000,
                    "ready_monotonic_ns": 1_000_000 + (100 + index * 10) * 1_000_000,
                    "ready_probe": "GET /health returned a successful response",
                },
                "completed_requests": 5000,
                "functional_conformance_pass": True,
                "integrity_violations": 0,
                "failure_assertions_passed": 9,
                "failure_assertions_failed": 0,
                "failure_assertions_unmeasured": 0,
                "failure_assertions_total": 9,
                "failure_assertion_set_sha256": prereg["failure_assertion_set_sha256"],
                "failure_assertion_status": "pass",
                "failure_assertion_results": [
                    {"id": assertion_id, "status": "pass", "evidence_ref": f"failure/{index}/{repetition}/{assertion_id}.json"}
                    for assertion_id in EXPECTED_ASSERTION_IDS
                ],
                "oom_events": 0,
                "raw_trace_sha256": "a" * 64,
                "ledger_entry": f"ledger/{index}/{repetition}",
                "host_fingerprint": prereg["host_fingerprint"],
                "storage_config_digest": prereg["storage_config_digest"],
                "fixture_digest": prereg["fixture_digest"],
                "request_schedule_digest": prereg["request_schedule_digest"],
            })
        candidates[name] = {
            "source_sha": f"{index + 1:040x}",
            "image_digest": "sha256:" + (str(index + 1) * 64),
            "toolchain_version": "pinned-toolchain",
            "artifact_size_bytes": 2_000_000 + index * 100_000,
            "artifact_scope": "complete_linux_amd64_deployable_payload",
            "artifact_evidence": f"artifacts/{index}",
            "ecosystem_score": 4.0 - index * 0.5,
            "ecosystem_evidence": [f"evidence-{index}-{n}" for n in range(5)],
            "runs": runs,
        }
    return {"schema_version": 1, "preregistration": prereg, "candidates": candidates}


class T02AnalyzerTests(unittest.TestCase):
    def test_complete_matched_evidence_is_accepted(self):
        valid, errors, _ = validate_input(evidence())
        self.assertTrue(valid)
        self.assertEqual(errors, [])

    def test_startup_measurement_is_required_for_every_candidate_run(self):
        data = evidence()
        run = data["candidates"][CANDIDATES[0]]["runs"][0]
        run.pop("startup_ms")
        run.pop("startup_measurement")
        report = analyze(data)
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["selection"], "no_selection")
        self.assertIn("startup_ms_missing_or_invalid", report["evidence_errors"][0])

    def test_bootstrap_seed_must_be_unsigned_64_bit_and_distinct(self):
        for invalid in (True, -1, 2**64):
            with self.subTest(invalid=invalid):
                data = evidence()
                data["preregistration"]["bootstrap_seed"] = invalid
                report = analyze(data)
                self.assertFalse(report["evidence_complete"])
                self.assertEqual(report["selection"], "no_selection")
                self.assertIsNone(report["scores"])
        data = evidence()
        data["preregistration"]["bootstrap_seed"] = 1
        report = analyze(data)
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["selection"], "no_selection")
        self.assertIn("distinct from randomization_seed", report["evidence_errors"][0])

    def test_failure_assertion_set_must_match_frozen_registry(self):
        data = evidence()
        data["candidates"][CANDIDATES[0]]["runs"][0]["failure_assertion_set_sha256"] = "c" * 64
        report = analyze(data)
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["selection"], "no_selection")
        self.assertIn("failure assertion registry digest", report["evidence_errors"][0])

    def test_unmeasured_failure_assertions_cannot_enter_decision_grade_input(self):
        data = evidence()
        run = data["candidates"][CANDIDATES[0]]["runs"][0]
        run["failure_assertions_passed"] = 0
        run["failure_assertions_unmeasured"] = 9
        run["failure_assertion_status"] = "unmeasured"
        run["failure_assertion_results"] = [
            {"id": assertion_id, "status": "unmeasured", "reason": "Not executed."}
            for assertion_id in EXPECTED_ASSERTION_IDS
        ]
        report = analyze(data)
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["selection"], "no_selection")

    def test_each_run_must_match_candidate_source_image_and_toolchain_pins(self):
        for field, value in (
            ("source_sha", "f" * 40),
            ("image_digest", "sha256:" + ("f" * 64)),
            ("toolchain_version", "different-toolchain"),
        ):
            with self.subTest(field=field):
                data = evidence()
                data["candidates"][CANDIDATES[0]]["runs"][0][field] = value
                report = analyze(data)
                self.assertFalse(report["evidence_complete"])
                self.assertEqual(report["selection"], "no_selection")
                self.assertIsNone(report["scores"])
                self.assertIn(field, report["evidence_errors"][0])

    def test_report_preserves_per_run_source_image_and_toolchain_provenance(self):
        report = analyze(evidence())
        self.assertTrue(report["evidence_complete"])
        for candidate in CANDIDATES:
            record = evidence()["candidates"][candidate]
            run = report["run_level_metrics"][candidate][0]
            self.assertEqual(run["source_sha"], record["source_sha"])
            self.assertEqual(run["image_digest"], record["image_digest"])
            self.assertEqual(run["toolchain_version"], record["toolchain_version"])

    def test_boolean_cannot_masquerade_as_throughput(self):
        data = evidence()
        data["candidates"][CANDIDATES[0]]["runs"][0]["completed_rps"] = True
        report = analyze(data)
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["selection"], "no_selection")
        self.assertIsNone(report["scores"])

    def test_integer_cannot_masquerade_as_boolean_conformance(self):
        data = evidence()
        data["candidates"][CANDIDATES[0]]["runs"][0]["functional_conformance_pass"] = 1
        report = analyze(data)
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["selection"], "no_selection")

    def test_mutable_or_malformed_image_digest_is_rejected(self):
        data = evidence()
        data["candidates"][CANDIDATES[0]]["image_digest"] = "sha256:latest"
        report = analyze(data)
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["selection"], "no_selection")

    def test_scores_are_computed_only_when_both_candidates_pass(self):
        data = evidence()
        rust = data["candidates"][CANDIDATES[0]]
        go = data["candidates"][CANDIDATES[1]]
        go["artifact_size_bytes"] = rust["artifact_size_bytes"]
        go["ecosystem_score"] = rust["ecosystem_score"]
        for rust_run, go_run in zip(rust["runs"], go["runs"]):
            for key in ("completed_rps", "p50_ms", "p95_ms", "p99_ms", "max_ms", "peak_memory_bytes", "cpu_seconds", "startup_ms"):
                go_run[key] = rust_run[key]
        report = analyze(data)
        self.assertTrue(report["evidence_complete"])
        self.assertTrue(all(gate["passed"] for gate in report["hard_gates"].values()))
        self.assertIsNotNone(report["scores"])
        self.assertEqual(report["bootstrap"]["resamples"], 10000)
        self.assertEqual(report["selection"], "no_selection")

    def test_one_candidate_failing_a_hard_gate_is_sole_eligible_without_score(self):
        data = evidence()
        for run in data["candidates"][CANDIDATES[1]]["runs"]:
            run["p99_ms"] = 101
        report = analyze(data)
        self.assertTrue(report["evidence_complete"])
        self.assertEqual(report["selection"], CANDIDATES[0])
        self.assertIsNone(report["scores"])
        self.assertIsNone(report["bootstrap"])
        self.assertEqual(len(report["run_level_metrics"][CANDIDATES[0]]), 10)
        self.assertIn("p99_ms", report["stability"][CANDIDATES[1]])

    def test_both_candidates_failing_hard_gates_selects_neither(self):
        data = evidence()
        for run in data["candidates"][CANDIDATES[0]]["runs"]:
            run["p99_ms"] = 101
        for run in data["candidates"][CANDIDATES[1]]["runs"]:
            run["completed_rps"] = 99
        report = analyze(data)
        self.assertEqual(report["selection"], "select_neither")
        self.assertIsNone(report["scores"])

    def test_latency_percentiles_must_be_monotonic(self):
        data = evidence()
        data["candidates"][CANDIDATES[0]]["runs"][0]["p95_ms"] = 95
        data["candidates"][CANDIDATES[0]]["runs"][0]["p99_ms"] = 90
        report = analyze(data)
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["selection"], "no_selection")
        self.assertIsNone(report["scores"])

    def test_report_contains_latency_distribution_and_repetition_stability(self):
        report = analyze(evidence())
        self.assertTrue(report["evidence_complete"])
        for candidate in CANDIDATES:
            self.assertEqual(len(report["run_level_metrics"][candidate]), 10)
            self.assertEqual(len(report["stability"][candidate]), 8)
            for metric in ("p50_ms", "p95_ms", "p99_ms", "max_ms"):
                self.assertIn(metric, report["stability"][candidate])
            self.assertIn("coefficient_of_variation", report["stability"][candidate]["p99_ms"])
            for metric in ("completed_rps", "p50_ms", "p95_ms", "p99_ms", "max_ms", "peak_memory_bytes", "cpu_seconds", "startup_ms"):
                summary = report["stability"][candidate][metric]
                self.assertLessEqual(summary["minimum"], summary["median"])
                self.assertLessEqual(summary["median"], summary["maximum"])
                self.assertGreaterEqual(summary["sample_sd"], 0)
                self.assertGreaterEqual(summary["coefficient_of_variation"], 0)

    def test_incomplete_candidate_evidence_never_becomes_a_hard_gate_failure(self):
        data = evidence()
        del data["candidates"][CANDIDATES[1]]["runs"][-1]
        report = analyze(data)
        self.assertFalse(report["evidence_complete"])
        self.assertEqual(report["selection"], "no_selection")
        self.assertIsNone(report["scores"])


if __name__ == "__main__":
    unittest.main()
