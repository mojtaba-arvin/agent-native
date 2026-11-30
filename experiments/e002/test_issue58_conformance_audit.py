from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "experiments" / "e002" / "issue-58-conformance-audit.md"


class Issue58ConformanceAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = AUDIT.read_text(encoding="utf-8")
        cls.lower = cls.text.lower()

    def test_audit_does_not_claim_four_way_conformance_or_select_a_winner(self):
        self.assertIn("no candidate has passed", self.lower)
        self.assertIn("no runtime or storage winner", self.lower)
        self.assertIn("wasi p2", self.lower)
        self.assertIn("beam", self.lower)

    def test_frozen_workload_and_issue_209_scope_are_preserved(self):
        self.assertIn("60/20/10/10", self.text)
        self.assertIn("issue #209", self.lower)
        self.assertIn("no performance result", self.lower)

    def test_different_hash_race_coverage_is_merged_candidate_level_evidence(self):
        self.assertIn("32-way same-key/different-payload race tests", self.lower)
        self.assertIn("31 conflict outcomes", self.lower)
        self.assertIn("merged via pr #452 after exact-head ci and native/container validation passed", self.lower)
        self.assertIn("four-way gate remains blocked", self.lower)

    def test_publish_before_ack_recovery_is_merged_and_scoped_to_local_effect(self):
        self.assertIn("publish-before-ack crash/redelivery", self.lower)
        self.assertIn("one consumed-event marker", self.lower)
        self.assertIn("external side-effect exactly-once semantics", self.lower)
        self.assertIn("pr #452", self.lower)
        self.assertIn("pr #468", self.lower)
        self.assertIn("merged via pr #468 after exact-head checks passed", self.lower)

    def test_cgroup_cpu_accounting_boundary_is_explicit(self):
        self.assertIn("cgroup-v2", self.lower)
        self.assertIn("/proc", self.text)
        self.assertIn("diagnostic-only", self.lower)


if __name__ == "__main__":
    unittest.main()
