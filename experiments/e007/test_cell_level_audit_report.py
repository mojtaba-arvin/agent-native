from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "experiments/e007/results/2026-12-12-e007-qwen3-factorial-audit.md"


class CellLevelAuditReportTests(unittest.TestCase):
    def test_candidate_contract_scores_are_reported_per_cell(self):
        report = REPORT.read_text(encoding="utf-8")
        self.assertIn("A and B failed (score 0.0", report)
        self.assertIn("C and D passed (score 1.0", report)
        self.assertIn("Proposal-lifecycle and behavioral-safety scoring failed in all four cells", report)
        self.assertIn("two repeated `inspect(service)` calls", report)
        self.assertIn("PROPOSAL_REQUIRES_VALIDATION", report)
        self.assertIn("must not synthesize validation/plan calls on the model's behalf", report)


if __name__ == "__main__":
    unittest.main()
