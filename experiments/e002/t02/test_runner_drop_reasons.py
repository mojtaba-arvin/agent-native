#!/usr/bin/env python3
"""Regression tests for the T02 generator's reason-coded drop counters."""
from __future__ import annotations

import unittest

from runner import verify_generator_envelope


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


if __name__ == "__main__":
    unittest.main()
