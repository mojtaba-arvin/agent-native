from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
NOTE = ROOT / "research" / "m3-gateway-dispatch-result-contract.md"


class GatewayDispatchContractDocumentTests(unittest.TestCase):
    def test_research_note_tracks_same_run_gateway_app_identity(self):
        note = NOTE.read_text(encoding="utf-8")
        self.assertIn("Issue #564", note)\n        self.assertIn("Issue #564", note)\n        self.assertIn("GITHUB_ACTOR", note)
        self.assertIn("workflow_dispatch", note)
        self.assertIn("mojtaba-repository-automation[bot]", note)
        self.assertIn("App bot ID 365439602", note)

    def test_research_note_records_readback_and_non_execution_boundary(self):
        note = NOTE.read_text(encoding="utf-8")
        self.assertIn("observation: read", note)
        self.assertIn("GET read-back of the exact Actions run", note)
        self.assertIn("execution_authorized=false", note)
        self.assertIn("No model or cohort execution has occurred", note)

    def test_research_note_avoids_cross_repository_source_issue_reads(self):
        note = NOTE.read_text(encoding="utf-8")
        self.assertIn("source issue repository is private", note)
        self.assertIn("does not fetch Gateway issues or comments", note)
        self.assertIn("same-run GitHub event", note)


if __name__ == "__main__":
    unittest.main()
