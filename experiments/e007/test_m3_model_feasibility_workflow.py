from pathlib import Path
import unittest


WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "m3-model-feasibility.yml"


class M3ModelFeasibilityWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_manual_dispatch_has_gateway_run_correlation(self):
        self.assertIn("run-name: ${{ inputs.gateway_request_id }}", self.workflow)
        self.assertRegex(
            self.workflow,
            r"(?ms)^  workflow_dispatch:\n    inputs:\n      gateway_request_id:\n",
        )

    def test_manual_dispatch_requires_the_authorized_gateway_actor(self):
        self.assertIn("gateway-dispatch-auth:", self.workflow)
        self.assertIn("mojtaba-repository-automation[bot]", self.workflow)
        self.assertIn("GATEWAY_REQUEST_ID", self.workflow)
        self.assertIn("needs.gateway-dispatch-auth.result == 'success'", self.workflow)

    def test_push_path_remains_available_only_on_the_research_branch(self):
        self.assertIn("branches:\n      - research/reboot-core", self.workflow)
        self.assertIn("github.event_name == 'push'", self.workflow)

    def test_locked_no_network_inference_boundary_is_unchanged(self):
        self.assertIn("ollama/ollama@sha256:a717bfc1c56acfc2e85d3109bd40a7646258ec9062c40cea83b9ed0927eb4223", self.workflow)
        self.assertIn("--network none", self.workflow)
        self.assertIn("timeout-minutes: 60", self.workflow)


if __name__ == "__main__":
    unittest.main()
