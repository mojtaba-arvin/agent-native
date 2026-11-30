from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE = (ROOT / ".github/workflows/task-acceptance.yml").read_text(encoding="utf-8")
GATE = (ROOT / ".github/workflows/task-gate.yml").read_text(encoding="utf-8")


class TrustedAcceptanceHarnessTests(unittest.TestCase):
    def test_acceptance_workflow_checks_out_exact_base_without_credentials(self):
        self.assertIn(
            "ref: ${{ github.event.pull_request.base.sha }}\n          path: base\n          persist-credentials: false",
            ACCEPTANCE,
        )

    def test_decision_helpers_are_loaded_from_base_not_pr_head(self):
        self.assertIn("python3 ../base/scripts/task_acceptance.py", ACCEPTANCE)
        self.assertIn("python3 ../base/scripts/run_research_test_suites.py", ACCEPTANCE)
        self.assertNotIn("python3 scripts/task_acceptance.py", ACCEPTANCE)
        self.assertNotIn("python3 scripts/run_research_test_suites.py", ACCEPTANCE)

    def test_task_acceptance_oracle_is_resolved_from_base_sha(self):
        self.assertIn("path: expectedPath,\n                  ref: pr.base.sha", ACCEPTANCE)
        self.assertIn('SCRIPT="../base/acceptance/$TASK_ID.sh"', ACCEPTANCE)
        self.assertNotIn('SCRIPT="acceptance/$TASK_ID.sh"', ACCEPTANCE)

    def test_task_gate_already_uses_trusted_base_helper(self):
        self.assertIn("name: Checkout base branch (for task_gate.py)", GATE)
        self.assertIn("python3 scripts/task_gate.py --context context.json", GATE)


if __name__ == "__main__":
    unittest.main()
