from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
T02_WORKFLOW = (ROOT / ".github/workflows/t02-image.yml").read_text(encoding="utf-8")


class T02FailureSuiteWorkflowTests(unittest.TestCase):
    def test_layer_one_gate_is_conditional_on_issue_1079_code_artifacts(self):
        self.assertIn(
            "if: always() && hashFiles('experiments/e002/t02/failure_assertion_executor.py') != ''",
            CI_WORKFLOW,
        )
        self.assertIn('python -m unittest discover -s experiments/e002 -p "test_failure_assertion_executor.py" -v', CI_WORKFLOW)
        self.assertIn("--candidate go --binary", CI_WORKFLOW)
        self.assertIn("--candidate rust --binary", CI_WORKFLOW)
        self.assertIn("t02-failure-assertion-evidence-", CI_WORKFLOW)
        self.assertIn('if: always() && hashFiles(\'experiments/e002/t02/failure_assertion_executor.py\') != \'\'', CI_WORKFLOW)

    def test_image_workflow_uses_exact_event_base_and_preserves_historical_pins(self):
        self.assertIn("VALIDATION_BASE_SHA: ${{ github.event.pull_request.base.sha || github.event.before || github.sha }}", T02_WORKFLOW)
        self.assertIn('git cat-file -e "$VALIDATION_BASE_SHA^{commit}"', T02_WORKFLOW)
        self.assertIn('git diff --quiet "$RUST_ACCEPTED_SHA" "$SOURCE_SHA" --', T02_WORKFLOW)
        self.assertIn("experiments/e002/t02/gate5_rust.py", T02_WORKFLOW)
        self.assertNotIn("            experiments/e002/rust \\", T02_WORKFLOW)
        self.assertIn('git diff --quiet "$GO_ACCEPTED_SHA" "$SOURCE_SHA" --', T02_WORKFLOW)
        self.assertIn("experiments/e002/t02/gate5_go.py", T02_WORKFLOW)
        self.assertNotIn("            experiments/e002/go \\", T02_WORKFLOW)
        self.assertIn('if ! git diff --quiet "$VALIDATION_BASE_SHA" "$SOURCE_SHA" -- experiments/e002/rust experiments/e002/go;', T02_WORKFLOW)
        self.assertIn('--base-sha "$VALIDATION_BASE_SHA"', T02_WORKFLOW)
        self.assertIn('--source-sha "$SOURCE_SHA"', T02_WORKFLOW)
        self.assertIn("experiments/e002/test_failure_assertion_executor.py", T02_WORKFLOW)
        self.assertIn("experiments/e002/t02/validate_candidate_test_hooks.py", T02_WORKFLOW)

    def test_workflow_only_pr_skips_candidate_hook_check_without_skipping_image_acceptance(self):
        self.assertIn("No candidate-source changes in this workflow-only PR", T02_WORKFLOW)
        self.assertIn("Build and execute exact T02 image", T02_WORKFLOW)
        self.assertIn("publish_image:", T02_WORKFLOW)
        self.assertIn("default: false", T02_WORKFLOW)


if __name__ == "__main__":
    unittest.main()
