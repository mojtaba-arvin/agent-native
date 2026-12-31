import unittest

from scripts.pending_work_refresh import should_refresh_pending_work


class PendingWorkRefreshTests(unittest.TestCase):
    def test_default_branch_push_refreshes_state(self):
        self.assertTrue(
            should_refresh_pending_work("push", "refs/heads/main", "main")
        )

    def test_issue_branch_push_preserves_existing_refresh_behavior(self):
        self.assertTrue(
            should_refresh_pending_work(
                "push", "refs/heads/fix/issue-1309-pending-index-refresh", "main"
            )
        )

    def test_unrelated_feature_branch_push_is_a_noop(self):
        self.assertFalse(
            should_refresh_pending_work("push", "refs/heads/feature/cleanup", "main")
        )

    def test_workflow_dispatch_always_refreshes(self):
        self.assertTrue(should_refresh_pending_work("workflow_dispatch", "", "main"))

    def test_tag_push_is_not_a_branch_refresh(self):
        self.assertFalse(
            should_refresh_pending_work("push", "refs/tags/v1.2.3", "main")
        )

    def test_missing_default_branch_fails_closed_for_push(self):
        self.assertFalse(
            should_refresh_pending_work("push", "refs/heads/main", "")
        )


if __name__ == "__main__":
    unittest.main()
