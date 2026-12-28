from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class NightlyAcceptanceWorkflowTests(unittest.TestCase):
    def test_checkout_is_detached_before_refreshing_local_main(self):
        workflow = (ROOT / ".github/workflows/nightly-acceptance.yml").read_text(
            encoding="utf-8"
        )
        checkout = workflow.split(
            "- name: Checkout immutable event commit (detached HEAD)", 1
        )[1].split("- name: Ensure default-branch history ref", 1)[0]
        self.assertIn("ref: ${{ github.sha }}", checkout)
        self.assertNotIn("ref: ${{ github.ref }}", checkout)
        self.assertIn(
            "git branch -f main refs/remotes/origin/main",
            workflow,
        )

    def test_schedule_and_manual_diagnostic_are_distinct_triggers(self):
        workflow = (ROOT / ".github/workflows/nightly-acceptance.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn('cron: "17 3 * * *"', workflow)
        self.assertIn("workflow_dispatch:", workflow)


if __name__ == "__main__":
    unittest.main()
