from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "issue-114-t10-runtime-decision.md"
MATRIX = ROOT / "experiments" / "e002" / "decision-matrix.md"


class T10RuntimeDecisionEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = REPORT.read_text(encoding="utf-8")
        cls.matrix = MATRIX.read_text(encoding="utf-8")
        cls.report_lower = cls.report.lower()
        cls.matrix_lower = cls.matrix.lower()

    def test_decision_remains_no_selection_without_weighted_score(self):
        self.assertIn("NO RUNTIME SELECTED", self.report)
        self.assertIn("no t02 weighted score is calculated", self.report_lower)
        self.assertIn("no runtime is selected", self.matrix_lower)

    def test_diagnostic_probe_is_not_promoted_to_product_evidence(self):
        self.assertIn("decision-grade assessment", self.report_lower)
        self.assertIn("not measured", self.report_lower)
        self.assertIn("shared github-hosted", self.report_lower)
        self.assertIn("closed-loop", self.report_lower)

    def test_matrix_points_to_canonical_t10_audit(self):
        self.assertIn("canonical t10 runtime decision", self.matrix_lower)
        self.assertIn("issue #114", self.report_lower)


if __name__ == "__main__":
    unittest.main()
