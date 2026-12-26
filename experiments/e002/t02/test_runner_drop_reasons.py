#!/usr/bin/env python3
"""Regression tests for the T02 generator's reason-coded drop counters."""
from __future__ import annotations

import unittest

from runner import p99_gate_failures, verify_generator_envelope


class RunnerDropReasonTests(unittest.TestCase):
    def test_drop_reasons_must_reconcile_with_aggregate(self) -> None:
        summary = {
            "late_threshold_ms": 10,
            "max_lateness_ms": 250,
            "counters": {
                "dropped": 3,
                "dropped_late": 1,
                "dropped_concurrency": 2,
            },
        }
        verify_generator_envelope(summary, {}, None)

    def test_missing_reason_counter_fails_closed(self) -> None:
        summary = {
            "late_threshold_ms": 10,
            "max_lateness_ms": 250,
            "counters": {"dropped": 0, "dropped_late": 0},
        }
        with self.assertRaisesRegex(RuntimeError, "generator_drop_reason_counters_invalid"):
            verify_generator_envelope(summary, {}, None)

    def test_non_reconciling_reason_counters_fail_closed(self) -> None:
        summary = {
            "late_threshold_ms": 10,
            "max_lateness_ms": 250,
            "counters": {
                "dropped": 3,
                "dropped_late": 1,
                "dropped_concurrency": 1,
            },
        }
        with self.assertRaisesRegex(RuntimeError, "generator_drop_reason_counters_mismatch"):
            verify_generator_envelope(summary, {}, None)


    def test_non_capacity_ci_p99_is_recorded_without_applying_the_gate(self) -> None:
        self.assertEqual(
            p99_gate_failures({"p99": 112.157}, non_capacity_rehearsal=True),
            [],
        )

    def test_controlled_host_p99_threshold_remains_a_hard_gate(self) -> None:
        self.assertEqual(
            p99_gate_failures({"p99": 112.157}, non_capacity_rehearsal=False),
            ["p99_latency_exceeded:112.157:100"],
        )
        self.assertEqual(
            p99_gate_failures({"p99": 99.9}, non_capacity_rehearsal=False),
            [],
        )


if __name__ == "__main__":
    unittest.main()
