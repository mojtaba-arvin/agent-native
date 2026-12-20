import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class V01ExecutionStatusDocumentationTests(unittest.TestCase):
    def test_readme_records_completed_rust_go_paired_acceptance(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Rust Attempt 1 and Go Attempt 2 each passed all seven candidate-local gates", readme)
        self.assertIn("semantic_equivalence=true", readme)
        self.assertIn("blocking_mismatch_count=0", readme)
        self.assertIn("runtime_selection=No Selection", readme)
        self.assertIn("capacity_score=null", readme)

    def test_readme_does_not_reintroduce_sequential_attempt_checkpoint(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("Attempt 1 (Rust) is recorded at 5/7 gates", readme)
        self.assertNotIn("Only after Rust reaches 7/7, start Go Attempt 2", readme)
        self.assertIn("Issue #483 is closed", readme)

    def test_lifecycle_and_controlled_host_are_separate_gates(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("All ten canonical children are closed and merged", readme)
        self.assertIn("The self-contained T02 image/runner (#719) is complete and merged", readme)
        self.assertIn("Ten matched pairs and twenty measured runs were published", readme)
        self.assertIn("Do not rerun the installer or measured launcher for this cohort", readme)
        self.assertIn("D-0016 remains **No Selection**", readme)
        plan = (ROOT / "docs/V01_RUNTIME_COMPLETION.md").read_text(encoding="utf-8")
        self.assertIn("#719 — self-contained external-host benchmark image:** closed complete", plan)
        self.assertIn("forbids installing or registering a GitHub Actions runner", plan)
        self.assertIn("#571 — controlled host and cohort preregistration:** closed", plan)
        self.assertIn("#1066 — immutable T02 evidence adapter", plan)
        self.assertIn("#1066 — immutable T02 evidence adapter:** complete and closed", plan)
        self.assertIn("merged at main SHA", plan)
        self.assertNotIn("in progress through [PR #1071]", plan)
        self.assertIn("#484 — final D-0015 decision gate", plan)

    def test_t02_decision_audit_records_exact_fail_closed_result(self):
        report = (ROOT / "docs/T10_RUNTIME_DECISION.md").read_text(encoding="utf-8")
        self.assertIn("https://github.com/mojtaba-arvin/agent-native/actions/runs/50596030377", report)
        self.assertIn("https://github.com/mojtaba-arvin/agent-native/actions/runs/50596030377/artifacts/17353936055", report)
        self.assertIn("all ten preregistered pairs, and twenty measured runs", report)
        self.assertIn("`startup_ms`", report)
        self.assertIn("`failure_assertions_passed/total`", report)
        self.assertIn("`bootstrap_seed`", report)
        self.assertIn("Rust failed the per-repetition gate in `pair-03` at **99.99948461065628 req/s**", report)
        self.assertIn("Go passed the throughput hard gate in all ten runs (minimum **100.0013228274985 req/s**)", report)
        self.assertIn("No weighted score, paired bootstrap, or weight-sensitivity analysis was run", report)
        decisions = json.loads((ROOT / "DECISIONS.json").read_text(encoding="utf-8"))
        d16 = next(item for item in decisions["decisions"] if item["id"] == "D-0016")
        self.assertEqual(d16["selection"]["outcome"], "no_selection")
        self.assertEqual(d16["selection"]["weighted_score"], "not_calculated")

    def test_v1_plan_keeps_runtime_unselected_until_complete_t02_evidence(self):
        plan = (ROOT / "docs/V1_PLAN.md").read_text(encoding="utf-8")
        self.assertIn("no v0.1 runtime is selected", plan)
        self.assertIn("paired 95% bootstrap interval excluding zero", plan)
        self.assertIn("no weighted score or runtime selection is permitted", plan)
        self.assertNotIn("choose Rust unless Go is clearly better", plan)

    def test_historical_status_snapshot_remains_immutable_and_explicitly_historical(self):
        status = (ROOT / "research/v01-execution-status-2026-12-02.md").read_text(
            encoding="utf-8"
        )
        for expected in (
            "#483 Rust Attempt 1",
            "#568 Go Option A",
            "#556 Rust supervisor branch",
            "#565 Go supervisor branch",
            "PR #574",
            "Issue #565 was reopened",
            "#571",
            "#572",
            "528 commits ahead",
            "main` currently blocks only deletion",
            "160 branches and zero open PRs",
            "46745893255",
            "46743910415",
            "D-0016",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, status)


if __name__ == "__main__":
    unittest.main()
