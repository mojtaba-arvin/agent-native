from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "experiments" / "e002" / "runtime-comparison-readiness-audit-2026-11-30.md"
README = ROOT / "experiments" / "e002" / "README.md"


class RuntimeComparisonReadinessAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audit = AUDIT.read_text(encoding="utf-8").lower()
        cls.readme = README.read_text(encoding="utf-8")

    def test_all_four_candidates_are_retained_without_selecting_a_winner(self):
        for candidate in ("go", "rust", "wasi p2", "beam"):
            with self.subTest(candidate=candidate):
                self.assertIn(candidate, self.audit)
        self.assertIn("select no runtime", self.audit)

    def test_historical_ten_run_cohorts_are_not_product_performance_evidence(self):
        self.assertIn("ten-repetition", self.audit)
        self.assertIn("not yet a complete equivalent comparison", self.audit)
        self.assertIn("no new performance run", self.audit)
        self.assertIn("no product runtime is selected", self.audit)

    def test_remaining_semantic_gates_are_explicit(self):
        for gate in ("cancellation", "admission", "streaming", "shutdown", "fault-injection"):
            with self.subTest(gate=gate):
                self.assertIn(gate, self.audit)

    def test_e002_readme_links_the_readiness_audit(self):
        self.assertIn("runtime-comparison-readiness-audit-2026-11-30.md", self.readme)


if __name__ == "__main__":
    unittest.main()
