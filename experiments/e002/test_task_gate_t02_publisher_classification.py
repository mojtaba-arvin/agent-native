from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import task_gate


class T02PublisherCodeClassificationTests(unittest.TestCase):
    def context(self, files):
        return {
            "files": files,
            "code_issue": {
                "number": 1061,
                "state": "open",
                "labels": ["kind:code"],
                "has_scope": True,
                "has_acceptance": True,
            },
        }

    def test_publisher_is_product_for_code_issue_and_test_is_required(self):
        violations = task_gate.evaluate_code_issue(
            self.context([
                "experiments/e002/t02/publish-measured-evidence.py",
                "experiments/e002/t02/test_publish_measured_evidence.py",
            ]),
            1061,
        )
        self.assertEqual(violations, [])

    def test_unrelated_t02_python_file_is_not_product(self):
        violations = task_gate.evaluate_code_issue(
            self.context([
                "experiments/e002/t02/another-tool.py",
                "experiments/e002/t02/test_publish_measured_evidence.py",
            ]),
            1061,
        )
        self.assertTrue(any("both product and test" in item for item in violations))

    def test_general_research_classification_is_unchanged(self):
        self.assertEqual(
            task_gate.classify("experiments/e002/t02/publish-measured-evidence.py"),
            "research",
        )


if __name__ == "__main__":
    unittest.main()
