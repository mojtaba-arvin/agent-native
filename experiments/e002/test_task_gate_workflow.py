from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "task-gate.yml"


class TaskGateWorkflowContractTests(unittest.TestCase):
    def test_gate_runs_for_pull_request_lifecycle_events(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("pull_request_target:", source)
        self.assertIn("types: [opened, synchronize, reopened, edited, ready_for_review]", source)
        self.assertIn("branches: [research/reboot-core]", source)

    def test_research_issue_context_branch_is_well_formed(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("if (researchMatch) {", source)
        self.assertNotIn("}            } else if (researchMatch) {", source)
        self.assertIn("has_goal:", source)
        self.assertIn("has_acceptance:", source)


if __name__ == "__main__":
    unittest.main()
