from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class CommitMessageWorkflowContractTests(unittest.TestCase):
    def test_commit_message_job_is_required_by_aggregate_gate(self):
        workflow = (ROOT / ".github" / "workflows" / "task-gate.yml").read_text(encoding="utf-8")
        self.assertIn("  commit-message:", workflow)
        self.assertIn("  gate:\n    needs: commit-message", workflow)
        self.assertIn("    if: always()", workflow)
        self.assertIn("needs.commit-message.result != 'success'", workflow)

    def test_ci_uses_paginated_read_only_commit_metadata_and_exact_event_head(self):
        workflow = (ROOT / ".github" / "workflows" / "task-gate.yml").read_text(encoding="utf-8")
        self.assertIn("github.paginate(github.rest.pulls.listCommits", workflow)
        self.assertIn("current.head.sha !== pr.head.sha", workflow)
        self.assertIn("commits[commits.length - 1].sha !== pr.head.sha", workflow)
        self.assertIn("core.setFailed('PR head changed after this event", workflow)
        self.assertIn("core.setFailed('GitHub returned no PR commits", workflow)
        self.assertIn("core.setFailed('Complete PR commit enumeration", workflow)
        self.assertIn("pull-requests: read", workflow)
        self.assertIn("persist-credentials: false", workflow)


if __name__ == "__main__":
    unittest.main()
