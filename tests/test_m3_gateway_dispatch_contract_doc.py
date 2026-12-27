from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
NOTE = ROOT / "research" / "m3-gateway-dispatch-result-contract.md"


class GatewayDispatchContractDocumentTests(unittest.TestCase):
    def test_research_note_tracks_the_live_workflow_publisher(self):
        note = NOTE.read_text(encoding="utf-8")
        self.assertIn("github-actions[bot]", note)
        self.assertIn("Gateway App: mojtaba-repository-automation[bot]", note)
        self.assertIn("legacy direct-App comments", note)

    def test_research_note_records_exact_readback_and_non_execution_boundary(self):
        note = NOTE.read_text(encoding="utf-8")
        self.assertIn("observation: read", note)
        self.assertIn("exact Actions run", note)
        self.assertIn("execution_authorized: false", note)
        self.assertIn("not evidence that a real cohort or model run was authorized", note)

    def test_research_note_does_not_claim_the_app_is_the_comment_author(self):
        note = NOTE.read_text(encoding="utf-8")
        self.assertNotIn(
            "result comment is authored by mojtaba-repository-automation[bot]",
            note,
        )


if __name__ == "__main__":
    unittest.main()
