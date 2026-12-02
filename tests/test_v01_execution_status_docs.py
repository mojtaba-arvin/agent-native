from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class V01ExecutionStatusDocumentationTests(unittest.TestCase):
    def test_readme_uses_current_rust_gate_checkpoint(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Attempt 1 (Rust) is recorded at 5/7 gates", readme)
        self.assertIn("PR #515 wired production PostgreSQL", readme)
        self.assertIn("merged PR #515", readme)

    def test_candidate_attempts_are_sequential_and_candidate_local(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("candidate-local Gate 5", readme)
        self.assertIn("Only after Rust reaches 7/7, start Go Attempt 2", readme)
        self.assertIn("paired semantic/trace equivalence", readme)

    def test_benchmark_entry_requires_both_readiness_tracks_and_preparation(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("#483", readme)
        self.assertIn("#514", readme)
        self.assertIn("#571", readme)

    def test_status_snapshot_preserves_unresolved_evidence_and_branch_dispositions(self):
        status = (ROOT / "research/v01-execution-status-2026-12-02.md").read_text(
            encoding="utf-8"
        )
        for expected in (
            "#483 Rust Attempt 1",
            "#568 Go Option A",
            "#556 Rust supervisor branch",
            "#565 Go supervisor branch",
            "PR #574",
            "issue #565 was reopened",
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
