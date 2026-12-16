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
        self.assertIn("satisfy the 8-GiB available-memory preflight", readme)
        self.assertIn("Do not install or register any GitHub Actions runner on that host", readme)
        self.assertIn("No measured cohort is dispatched before #571's host and preregistration gates pass", readme)
        self.assertIn("D-0016 remains **No Selection**", readme)
        plan = (ROOT / "docs/V01_RUNTIME_COMPLETION.md").read_text(encoding="utf-8")
        self.assertIn("#719 — self-contained external-host benchmark image:** closed complete", plan)
        self.assertIn("forbids installing or registering a GitHub Actions runner", plan)
        self.assertIn("#571 — controlled host and cohort preregistration:** open and the only remaining T02 entry prerequisite", plan)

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
