from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE = ROOT / "research" / "e002-paired-equivalence-acceptance.md"


class E002PairedEquivalenceAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.text = ACCEPTANCE.read_text(encoding="utf-8")

    def test_exact_push_run_and_artifact_are_recorded(self):
        self.assertIn("Workflow run #47875636969", self.text)
        self.assertIn("artifact #16085027352", self.text)
        self.assertIn("1c6d3734eebed800ce95b023a512923ba6281e2e", self.text)
        self.assertIn("1f99f9a2bfb277cff997d3a3a53f574e445f0771f1e6fdc729b4f55f1fcd5601", self.text)

    def test_equivalence_claim_requires_zero_blocking_mismatches(self):
        self.assertIn("`status=equivalent`", self.text)
        self.assertIn("`semantic_equivalence=true`", self.text)
        self.assertIn("`blocking_mismatch_count=0`", self.text)
        self.assertIn("4,755 diagnostic-only", self.text)

    def test_no_capacity_or_runtime_selection_claim_is_made(self):
        self.assertIn("`capacity_score=null`", self.text)
        self.assertIn("`performance_claim=false`", self.text)
        self.assertIn("`runtime_selection=No Selection`", self.text)
        self.assertIn("does not complete #484's", self.text)

    def test_earlier_invalid_run_remains_historical(self):
        self.assertIn("run #47635545919", self.text)
        self.assertIn("historical invalid evidence", self.text)


if __name__ == "__main__":
    unittest.main()
