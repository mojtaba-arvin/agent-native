"""Static contract tests for the Issue #311 CI-policy staging audit."""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def read_workflow(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


class CiPolicyStagingContractTests(unittest.TestCase):
    def test_required_gate_uses_base_branch_and_read_only_permissions(self):
        workflow = read_workflow("task-gate.yml")
        self.assertIn("name: task-gate", workflow)
        self.assertIn("pull_request_target:", workflow)
        self.assertIn("branches: [research/reboot-core]", workflow)
        self.assertIn("ref: ${{ github.event.pull_request.base.ref }}", workflow)
        self.assertRegex(workflow, r"permissions:\s*contents: read\s+issues: read\s+pull-requests: read")

    def test_required_acceptance_checks_exact_head_without_persisting_credentials(self):
        workflow = read_workflow("task-acceptance.yml")
        self.assertIn("name: task-acceptance", workflow)
        self.assertIn("pull_request:", workflow)
        self.assertIn("branches: [research/reboot-core]", workflow)
        self.assertIn("ref: ${{ github.event.pull_request.head.sha }}", workflow)
        self.assertIn("persist-credentials: false", workflow)

    def test_commit_identity_is_read_only_pr_validation(self):
        workflow = read_workflow("commit-identity.yml")
        self.assertIn("name: Commit identity", workflow)
        self.assertIn("pull_request:", workflow)
        self.assertRegex(workflow, r"permissions:\s*contents: read\s+pull-requests: read")
        audit = (ROOT / "research" / "commit-identity-attribution.md").read_text(encoding="utf-8")
        self.assertIn("requires GitHub Actions check contexts `gate` and `acceptance`", audit)
        self.assertIn("does not list `Commit identity` as a required status check", audit)

    def test_ci_has_merge_group_and_fail_safe_extended_lane(self):
        workflow = read_workflow("ci.yml")
        self.assertIn("merge_group:", workflow)
        self.assertIn("name: Layer 0", workflow)
        self.assertIn("name: Layer 1", workflow)
        self.assertIn("failing safe by running Layer 1", workflow)
        self.assertIn("Verify PR head includes the latest target branch", workflow)


    def test_ruleset_audit_records_live_enforcement_and_freshness_gap(self):
        audit = (ROOT / "docs" / "issue-311-ci-policy-staging.md").read_text(encoding="utf-8")
        self.assertIn("strict_required_status_checks_policy", audit)
        self.assertIn("**false**", audit)
        self.assertIn("not guaranteed as a hard merge prerequisite", audit)
        self.assertIn("Protect Main Branch", audit)
        self.assertIn("bypass actors: none", audit)
\n    def test_t16_workflows_are_path_scoped_and_keep_manual_dispatch(self):
        image = read_workflow("t16-image.yml")
        preflight = read_workflow("t16-preflight.yml")
        for workflow in (image, preflight):
            self.assertIn("pull_request:", workflow)
            self.assertIn("workflow_dispatch", workflow)
            self.assertNotRegex(workflow, r"(?m)^\s+-\s+docs/\*\*\s*$")
            self.assertNotRegex(workflow, r"(?m)^\s+-\s+\*\*/\*\s*$")
        self.assertIn("if: github.ref == 'refs/heads/task/T16-controlled-host-slo'", image)
        self.assertIn("task/T16-controlled-host-slo", preflight)


if __name__ == "__main__":
    unittest.main()
