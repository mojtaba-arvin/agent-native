from pathlib import Path
import unittest


DOCUMENT = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "operations"
    / "assistant-execution-safeguards.md"
)


class AssistantExecutionSafeguardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.content = DOCUMENT.read_text(encoding="utf-8")

    def test_retrospective_is_explicitly_historical(self):
        self.assertIn("Historical retrospective through 2026-11-18", self.content)
        self.assertIn("not a statement of current workflow or roadmap status", self.content)

    def test_runner_pin_and_manifest_launch_safeguards_are_recorded(self):
        self.assertIn("squash merge", self.content)
        self.assertIn("exact post-merge checkout", self.content)
        self.assertIn("Treat every manifest edit as an experiment launch", self.content)

    def test_live_pr_state_and_workflow_completion_safeguards_are_recorded(self):
        self.assertIn("Re-read live PR state", self.content)
        self.assertIn("query the current workflow run and artifact state", self.content)

    def test_subprocess_failure_has_a_distinct_diagnostic_class(self):
        self.assertIn("runner_result_missing", self.content)
        self.assertIn("runner_process_failed", self.content)
        self.assertIn("stdout/stderr", self.content)

    def test_retrospective_does_not_claim_model_lifecycle_success(self):
        self.assertIn("do not prove that a real-model lifecycle succeeds", self.content)
        self.assertIn("not substitutes for a valid lifecycle trace", self.content)


if __name__ == "__main__":
    unittest.main()
