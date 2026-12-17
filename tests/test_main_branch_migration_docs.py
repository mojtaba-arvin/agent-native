from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
MIGRATION_DOC = ROOT / "docs" / "governance" / "main-default-branch-migration.md"


class MainBranchMigrationDocumentationTests(unittest.TestCase):
    def test_history_binding_is_explicit_and_lossless(self):
        document = MIGRATION_DOC.read_text(encoding="utf-8")
        for value in (
            "f0ca627fef4392ebe538caaec6e66b50b76c3c98",
            "6dbd86b691fa0f915fbd28033770d6978bd8cfee",
            "6807eef334efe08457ddaeabdeec97bd480e26fa",
            "No existing commit or protected ref is rewritten.",
        ):
            with self.subTest(value=value):
                self.assertIn(value, document)

    def test_operational_workflows_and_v1_guidance_target_main(self):
        workflow_root = ROOT / ".github" / "workflows"
        workflow_files = list(workflow_root.glob("*.yml")) + list(workflow_root.glob("*.yaml"))
        self.assertTrue(workflow_files)
        for workflow in workflow_files:
            content = workflow.read_text(encoding="utf-8")
            with self.subTest(workflow=workflow.name):
                self.assertNotIn("research/reboot-core", content)
        for path in (ROOT / "AGENTS.md", ROOT / "docs" / "V1_PLAN.md", ROOT / "docs" / "BRANCH_HYGIENE.md"):
            content = path.read_text(encoding="utf-8")
            with self.subTest(path=path):
                self.assertIn("main", content)
                self.assertNotIn("research/reboot-core", content)

    def test_t19_acceptance_runner_targets_main(self):
        script = (ROOT / "acceptance" / "T19.sh").read_text(encoding="utf-8")
        self.assertIn("main", script)
        self.assertNotIn("research/reboot-core", script)

    def test_rollout_preserves_required_governance(self):
        document = MIGRATION_DOC.read_text(encoding="utf-8")
        for value in (
            "required status checks",
            "gate",
            "acceptance",
            "resolved review threads",
            "No force-push",
            "Gateway operation",
        ):
            with self.subTest(value=value):
                self.assertIn(value, document)


if __name__ == "__main__":
    unittest.main()
