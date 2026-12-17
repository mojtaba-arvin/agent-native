from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
MIGRATION_DOC = ROOT / "docs" / "governance" / "main-default-branch-migration.md"
BRANCH_NAMING_DOC = ROOT / "docs" / "governance" / "branch-naming.md"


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

    def test_main_is_the_verified_default_and_history_is_reconciled(self):
        document = MIGRATION_DOC.read_text(encoding="utf-8")
        for value in (
            "default_branch=main",
            "6bb6d48aab1a7363bf14046d59674d5c0f5a7bf6",
            "main` 114 commits ahead and zero commits behind the legacy ref",
            "Gateway Issue #7556",
            "verified",
            "New manual E-007 dispatches use `main`",
        ):
            with self.subTest(value=value):
                self.assertIn(value, document)

    def test_branch_naming_policy_reports_main_as_current_default(self):
        document = BRANCH_NAMING_DOC.read_text(encoding="utf-8")
        self.assertIn("current default branch is `main`", document)
        self.assertIn("default_branch=main", document)
        self.assertNotIn("The repository default remains `research/reboot-core`", document)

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

    def test_temporary_gate_repair_is_removed_and_standard_gate_targets_main(self):
        workflow_root = ROOT / ".github" / "workflows"
        self.assertFalse((workflow_root / "task-gate-repair.yml").exists())
        gate = (workflow_root / "task-gate.yml").read_text(encoding="utf-8")
        self.assertIn("pull_request_target", gate)
        self.assertIn("branches: [main]", gate)

    def test_e007_dispatch_and_runner_use_main_after_legacy_ref_migration(self):
        document = MIGRATION_DOC.read_text(encoding="utf-8")
        runner = (ROOT / "experiments" / "e007" / "run_factorial_pilot.sh").read_text(encoding="utf-8")
        runbook = (ROOT / "experiments" / "e007" / "manual-pilot-operator-runbook.md").read_text(encoding="utf-8")
        self.assertIn('REF_NAME" != "main"', runner)
        self.assertIn('"ref": "main"', runbook)
        self.assertIn("New manual E-007 dispatches use `main`", document)
        self.assertNotIn("research/reboot-core", runner)

    def test_other_active_runbooks_and_e002_acceptance_use_main(self):
        alternative = (ROOT / "research" / "M3_007_ALTERNATIVE_COHORT.md").read_text(encoding="utf-8")
        lifecycle_runner = (ROOT / "experiments" / "e002" / "lifecycle-acceptance" / "runner.py").read_text(encoding="utf-8")
        lifecycle_readme = (ROOT / "experiments" / "e002" / "lifecycle-acceptance" / "README.md").read_text(encoding="utf-8")
        preflight = (ROOT / "research" / "M3_PREFLIGHT.md").read_text(encoding="utf-8")
        checkpoint = (ROOT / "docs" / "M3_EXECUTION_CHECKPOINT.md").read_text(encoding="utf-8")
        runtime_scope = (ROOT / "docs" / "decisions" / "v0.1-runtime-scope.md").read_text(encoding="utf-8")
        t10_audit = (ROOT / "docs" / "issue-114-t10-runtime-decision.md").read_text(encoding="utf-8")
        self.assertIn("v0.1 T02 runtime comparison on `main`", runtime_scope)
        self.assertIn("historical audit sections above", t10_audit)
        self.assertNotIn("research/reboot-core", alternative)
        self.assertIn("ref=main", alternative)
        self.assertIn("branch=main", lifecycle_runner)
        self.assertNotIn("branch=research/reboot-core", lifecycle_runner)
        self.assertNotIn("research/reboot-core", lifecycle_readme)
        self.assertIn("accepts only `main`", preflight)
        self.assertIn("**Current default branch (2026-12-17):** `main`", checkpoint)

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
