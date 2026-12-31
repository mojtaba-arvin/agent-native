from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "bootstrap-cancel-closed-pr-runs.yml"


class ClosedPullRequestCancellationWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_reopened_pull_request_is_not_cancelled(self) -> None:
        self.assertIn("github.rest.pulls.get", self.workflow)
        self.assertIn('currentPull.data.state !== "closed"', self.workflow)
        self.assertIn("no validation runs will be cancelled", self.workflow)

    def test_only_runs_started_before_close_are_candidates(self) -> None:
        self.assertIn("const closedAt = Date.parse(currentPull.data.closed_at", self.workflow)
        self.assertIn("Date.parse(run.created_at) <= closedAt", self.workflow)

    def test_run_state_is_rechecked_before_cancellation(self) -> None:
        self.assertIn("github.rest.actions.getWorkflowRun", self.workflow)
        self.assertIn("active.has(latestRun.data.status)", self.workflow)

    def test_completed_run_race_is_benign(self) -> None:
        self.assertIn("error.status === 409", self.workflow)
        self.assertIn("completed during cancellation; skipped", self.workflow)


if __name__ == "__main__":
    unittest.main(verbosity=2)
