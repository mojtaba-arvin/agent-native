import hashlib
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "bootstrap-manifest.json"
TASK_WORKFLOW = ROOT / ".github/workflows/agent-task.yml"
POLICY = ROOT / ".github/agent-policy.json"
PREVIOUS_CAPABILITY_BASE_SHA256 = "6c7156c9c7abee1c77e0aafffd33f5dfd4061ffd38f35fbfebb3af7047123199"


class GatewayManifestContractTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))

    def test_gateway_component_pin_matches_current_bootstrap_contract(self):
        component = self.manifest["desired_state"]["components"]["github-agent-gateway"]
        gateway_config = json.loads((ROOT / ".github/agent-gateway.json").read_text(encoding="utf-8"))
        skill_lock = json.loads((ROOT / ".github/agent-gateway-skill.json").read_text(encoding="utf-8"))
        self.assertEqual(component["version"], gateway_config["gateway_skill_version"])
        self.assertEqual(component["version"], skill_lock["version"])
        self.assertEqual(component["commit"], gateway_config["gateway_ref"])
        self.assertEqual(component["commit"], skill_lock["source"]["ref"])
        normalized = TASK_WORKFLOW.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(
            component["contracts"]["task_workflow_normalized_sha1"],
            hashlib.sha1(normalized).hexdigest(),
        )
        blob = TASK_WORKFLOW.read_bytes()
        workflow_text = blob.decode("utf-8")
        trigger_block = workflow_text.split("on:", 1)[1].split("permissions:", 1)[0]
        validate_job = workflow_text.split("  validate:", 1)[1].split("  execute:", 1)[0]
        self.assertNotIn("issues:", trigger_block)
        self.assertNotIn("issue_comment:", trigger_block)
        self.assertIn("workflow_dispatch:", trigger_block)
        self.assertIn("Verify central Gateway dispatch provenance", workflow_text)
        self.assertIn(
            "run-name: Agent task / ${{ inputs.gateway_request_id || github.run_id }}",
            workflow_text,
        )
        self.assertIn(
            "group: agent-task-${{ github.repository }}-${{ inputs.gateway_request_id || github.run_id }}",
            workflow_text,
        )
        self.assertNotIn("\n    if:", validate_job)
        self.assertIn("Determine whether this event carries an authorized task", validate_job)
        self.assertIn("id: trigger", validate_job)
        self.assertIn("if: steps.trigger.outputs.authorized == 'true'", validate_job)
        self.assertIn('EVENT_ACTOR"] != "mojtaba-repository-automation[bot]"', validate_job)
        self.assertNotIn("github.event.issue", workflow_text)
        self.assertNotIn("github.event.comment", workflow_text)
        self.assertIn("Capture canonical Task-v1 policy digest before any runtime overlay", validate_job)
        self.assertIn("Build Task-v1 policy overlay for verified personal owner", validate_job)
        self.assertIn("Resolve Task-v1 policy path after optional Bootstrap overlay", validate_job)
        self.assertIn("GATEWAY_POLICY_PATH: ${{ steps.policy-path.outputs.path }}", validate_job)
        pending_workflow = (ROOT / ".github/workflows/pending-actions.yml").read_text(encoding="utf-8")
        self.assertIn(
            "run-name: Refresh pending work index / ${{ github.event_name == 'workflow_dispatch' && inputs.gateway_request_id || github.run_id }}",
            pending_workflow,
        )
        self.assertIn(
            "REQUEST_ID: ${{ github.event_name == 'workflow_dispatch' && inputs.gateway_request_id || github.run_id }}",
            pending_workflow,
        )
        pending_triggers = pending_workflow.split("on:", 1)[1].split("permissions:", 1)[0]
        self.assertIn("push:", pending_triggers)
        self.assertNotIn("schedule:", pending_triggers)
        self.assertIn("workflow_dispatch:", pending_triggers)
        self.assertIn("DEFAULT_BRANCH: ${{ github.event.repository.default_branch }}", pending_workflow)
        self.assertIn("def should_refresh_pending_work(event_name, ref, default_branch):", pending_workflow)
        self.assertIn('return branch == default_branch or "issue-" in branch', pending_workflow)
        self.assertIn("refresh = should_refresh_pending_work(event_name, ref, default_branch)", pending_workflow)
        self.assertNotIn("issues:", pending_triggers)
        self.assertNotIn("create:", pending_triggers)
        self.assertNotIn("delete:", pending_triggers)
        ci_workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        nightly_workflow = (ROOT / ".github/workflows/nightly-acceptance.yml").read_text(encoding="utf-8")
        guarded_run_name = (
            "run-name: ${{ (github.event_name == 'workflow_dispatch' && inputs.gateway_request_id) || github.run_id }}"
            "${{ github.event_name == 'workflow_dispatch' && inputs.gateway_request_id && ' ' || '' }}"
            "${{ github.workflow }} · ${{ github.event.schedule || github.event_name }}"
        )
        self.assertIn(guarded_run_name, ci_workflow)
        self.assertIn(guarded_run_name, nightly_workflow)

    def test_installed_gateway_child_files_match_manifest_digests(self):
        child = self.manifest["gateway"]["child_bundle"]
        self.assertEqual(child["status"], "INSTALLED_QUALIFIED")
        self.assertRegex(child["qualification_attestation_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(child["source_commit"], self.manifest["gateway"]["commit"])
        self.assertEqual(child["skill_version"], self.manifest["gateway"]["skill_version"])
        evidence = self.manifest["verification"]["evidence"]
        child_qualification = evidence["gateway_child_read_only_qualification"]
        self.assertEqual(child["qualification_attestation_sha256"], child_qualification["attestation_sha256"])
        self.assertEqual(
            child["files"][".github/agent-capabilities.md"],
            PREVIOUS_CAPABILITY_BASE_SHA256,
        )
        self.assertEqual(
            self.manifest["desired_state"]["managed_paths"][".github/agent-capabilities.md"]["owner"],
            "owner-managed",
        )
        for path, expected in child["files"].items():
            if path == ".github/agent-capabilities.md":
                continue
            actual = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            with self.subTest(path=path):
                self.assertEqual(actual, expected)

    def test_gateway_managed_file_hashes_match_the_manifest(self):
        managed = self.manifest["desired_state"]["managed_paths"]
        for path in (".github/agent-gateway.json", ".github/agent-gateway-skill.json"):
            actual = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            with self.subTest(path=path):
                self.assertEqual(actual, managed[path]["sha256"])
        self.assertEqual(managed[".github/workflows/agent-task.yml"]["owner"], "owner-managed")
        routing_docs = (ROOT / "docs/agent-task-routing.md").read_text(encoding="utf-8")
        routing_docs_lower = routing_docs.lower()
        self.assertIn("issue body", routing_docs_lower)
        self.assertIn("workflow_dispatch", routing_docs_lower)
        self.assertIn("gateway", routing_docs_lower)
        self.assertIn("comments are not task ingress", routing_docs_lower)

    def test_t02_evidence_release_contract_matches_the_pinned_gateway(self):
        gateway_config = json.loads((ROOT / ".github/agent-gateway.json").read_text(encoding="utf-8"))
        skill_lock = json.loads((ROOT / ".github/agent-gateway-skill.json").read_text(encoding="utf-8"))
        contract = (ROOT / "docs/agent/gateway-evidence-release-compatibility.md").read_text(encoding="utf-8")
        self.assertEqual(gateway_config["gateway_ref"], skill_lock["source"]["ref"])
        self.assertEqual(gateway_config["gateway_skill_version"], skill_lock["version"])
        self.assertIn(gateway_config["gateway_ref"], contract)
        self.assertIn("rest.releases.create_evidence", contract)
        self.assertIn("actions:read", contract)
        self.assertIn("contents:write", contract)
        self.assertIn("gateway-evidence-release:v1", contract)
    def test_gateway_task_v1_is_verified_through_the_central_issue_inbox(self):
        evidence = self.manifest["verification"]["evidence"]
        task = evidence["gateway_task_v1"]
        self.assertEqual(task["status"], "VERIFIED")
        self.assertEqual(task["end_to_end_gateway_status"], "VERIFIED")
        self.assertEqual([item["execution"] for item in task["tasks"]], ["VERIFIED", "VERIFIED", "VERIFIED"])
        qualification = evidence["gateway_instance_qualification"]
        child_qualification = evidence["gateway_child_read_only_qualification"]
        template_qualification = evidence["gateway_template_update_qualification"]
        component = self.manifest["desired_state"]["components"]["github-agent-gateway"]
        self.assertEqual(qualification["status"], "GATEWAY_INSTANCE_QUALIFIED")
        self.assertRegex(qualification["gateway_ref"], r"^[0-9a-f]{40}$")
        self.assertRegex(qualification["gateway_skill_version"], r"^\d+\.\d+\.\d+(?:-rc\.\d+)?$")
        self.assertEqual(child_qualification["status"], "GATEWAY_INSTANCE_QUALIFIED")
        self.assertEqual(child_qualification["gateway_ref"], component["commit"])
        self.assertEqual(child_qualification["gateway_skill_version"], component["version"])
        # The older instance and template-write qualifications remain historical evidence.
        self.assertEqual(qualification["gateway_ref"], "3a4c433942f0f35d253efb3114a7ec351d3f075b")
        self.assertEqual(qualification["gateway_skill_version"], "0.2.0")
        self.assertEqual(template_qualification["status"], "GATEWAY_INSTANCE_QUALIFIED")
        self.assertEqual(template_qualification["gateway_ref"], "3a4c433942f0f35d253efb3114a7ec351d3f075b")
        self.assertEqual(template_qualification["gateway_skill_version"], "0.2.0")
        self.assertEqual(qualification["previous_gateway_ref"], "4e860a14efc0376661e05930d1394481d61162fd")
        self.assertEqual(qualification["previous_gateway_skill_version"], "0.1.0-dev.19")
        self.assertEqual(qualification["permissions"], {"contents": "read", "metadata": "read"})
        self.assertEqual(child_qualification["permissions"], {"metadata": "read", "contents": "read"})

    def test_repository_administration_audit_is_recorded_without_mutation(self):
        administration = self.manifest["repository_administration"]
        self.assertEqual(administration["contract_version"], 1)
        self.assertEqual(administration["observed"]["status"], "OBSERVED")
        self.assertEqual(administration["observed"]["rulesets"], "PRESERVED")
        self.assertTrue(administration["observed"]["settings"]["allow_auto_merge"])
        self.assertTrue(administration["observed"]["settings"]["delete_branch_on_merge"])
        evidence = administration["observed"]["evidence"]
        self.assertEqual(evidence["source_merged_pr_number"], 1094)
        self.assertEqual(
            evidence["source_merge_sha"],
            "4efe98e4f2cb52e5d49c2e856f47d213638cfd1c",
        )
        self.assertEqual(administration["reconciliation"]["status"], "NOT_REQUESTED")
        self.assertEqual(administration["reconciliation"]["readback"], "MATCH")

    def test_operational_verification_is_verified_with_explicit_actor_trust(self):
        verification = self.manifest["verification"]
        self.assertEqual(verification["state"], "VERIFIED")
        evidence = verification["evidence"]
        self.assertEqual(
            evidence["gateway_instance_qualification"]["status"],
            "GATEWAY_INSTANCE_QUALIFIED",
        )
        self.assertEqual(
            evidence["gateway_task_v1"]["end_to_end_gateway_status"],
            "VERIFIED",
        )
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        self.assertEqual(policy["trusted_actor_ids"], [6056661])
        self.assertEqual(policy["enabled_task_types"], ["inspect", "test", "build"])


if __name__ == "__main__":
    unittest.main()
