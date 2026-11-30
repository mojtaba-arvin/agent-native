from pathlib import Path
import unittest


class ManualPilotRunbookStatusTests(unittest.TestCase):
    def test_runbook_records_incomplete_manual_cohort_and_no_apply_gate(self):
        path = Path(__file__).with_name("manual-pilot-operator-runbook.md")
        content = path.read_text(encoding="utf-8")
        self.assertIn("run 46186628502", content)
        self.assertIn("15281728768", content)
        self.assertIn("aborted before D and B", content)
        self.assertIn("Diagnostic prerequisites completed", content)
        self.assertIn("pull/434", content)
        self.assertIn("pull/450", content)
        self.assertIn("Next eligible action", content)
        self.assertIn("workflow_dispatch", content)
        self.assertIn("service.apply", content)
        self.assertNotIn("it has not been run", content)


if __name__ == "__main__":
    unittest.main()
