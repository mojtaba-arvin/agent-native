from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "research" / "evidence-index.md").read_text(encoding="utf-8")


class CurrentEvidenceIndexTests(unittest.TestCase):
    def test_current_snapshot_and_integration_branch_are_explicit(self):
        self.assertIn("**Current snapshot:** 20 December 2026", INDEX)
        self.assertIn("**Current integration branch:** `main`", INDEX)
        self.assertIn("## Current cross-track status — 20 December 2026", INDEX)

    def test_m3_implementation_and_owner_gates_are_not_overclaimed(self):
        for expected in (
            "PR [#998]",
            "PR [#999]",
            "PR [#1000]",
            "PR [#1001]",
            "PR [#1004]",
            "`preregistered=false`",
            "`execution_allowed=false`",
            "`no_apply=true`",
            "No M3 cohort",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, INDEX)

    def test_t02_selection_remains_pending_measured_evidence(self):
        self.assertIn("PR [#993]", INDEX)
        self.assertIn("PR [#995]", INDEX)
        self.assertIn("D-0016 remains **No Selection**", INDEX)
        self.assertIn("Attempt `20261219T190520Z-f1be6c850209`", INDEX)
        self.assertIn("PR #1071", INDEX)
        self.assertIn("`startup_ms`", INDEX)
        self.assertIn("`failure_assertions_passed/total`", INDEX)
        self.assertIn("`bootstrap_seed`", INDEX)
        self.assertIn("PR #1071 merged at main SHA", INDEX)
        self.assertIn("no stale implementation refs remain", INDEX)
        self.assertIn("docs-only follow-up PR #1072", INDEX)
        self.assertIn("no post-hoc seed", INDEX)

    def test_historical_evidence_is_preserved_as_historical(self):
        self.assertIn("The dated sections below preserve their original historical context.", INDEX)
        self.assertIn("## E-002 — Runtime-substrate comparison", INDEX)
        self.assertIn("## E-007 — Real-agent evaluation", INDEX)


if __name__ == "__main__":
    unittest.main()
