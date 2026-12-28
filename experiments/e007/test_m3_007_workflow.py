import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "m3-007-alternative-models.yml"


def job_block(source: str, name: str) -> str:
    match = re.search(
        rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)",
        source,
    )
    if not match:
        raise AssertionError(f"workflow job {name!r} is missing")
    return match.group(1)


def trigger_block(source: str) -> str:
    match = re.search(r"(?ms)^on:\n(.*?)(?=^permissions:)", source)
    if not match:
        raise AssertionError("workflow event triggers are missing")
    return match.group(1)


class M3007WorkflowContractTests(unittest.TestCase):
    def setUp(self):
        self.source = WORKFLOW.read_text(encoding="utf-8")

    def test_static_validation_is_a_real_job(self):
        block = job_block(self.source, "static-validation")
        self.assertIn("runs-on: ubuntu-latest", block)
        self.assertIn("test_m3_alt_model_cohort.py", block)
        self.assertIn("test_m3_007_workflow.py", block)
        self.assertIn("timeout-minutes: 10", block)

    def test_push_trigger_is_unconditional_for_research_namespace(self):
        push = re.search(
            r"(?ms)^  push:\n(.*?)(?=^  workflow_dispatch:)",
            trigger_block(self.source),
        )
        self.assertIsNotNone(push, "push trigger must exist")
        self.assertIn('"research/**"', push.group(1))
        self.assertNotIn("paths:", push.group(1))

    def test_push_validation_jobs_are_not_conditionally_skipped(self):
        for name in ("static-validation", "guard"):
            self.assertNotRegex(job_block(self.source, name), r"(?m)^    if:")
        static = job_block(self.source, "static-validation")
        self.assertNotIn("OLLAMA_IMAGE", static)
        self.assertNotIn("ollama pull", static.lower())
        self.assertNotIn("inference", static.lower())

    def test_gateway_dispatch_inputs_are_required(self):
        trigger = trigger_block(self.source)
        for field in ("gateway_request_id", "gateway_source_issue_number", "gateway_target_issue_number", "gateway_requester_id", "gateway_requester_login"):
            self.assertRegex(trigger, rf"(?ms){field}:\n\s+description:.*?\n\s+required: true")
        self.assertIn("execution_authorized:", trigger)
        self.assertIn("default: false", trigger)
        self.assertNotIn("leave blank for manual dispatch", trigger)

    def test_gateway_auth_validates_app_actor_owner_and_source_issue(self):
        block = job_block(self.source, "gateway-dispatch-auth")
        self.assertIn('GATEWAY_ACTOR" == "mojtaba-repository-automation[bot]"', block)
        self.assertIn('GATEWAY_DISPATCH_ACTOR_ID" == "365439602"', block)
        self.assertIn('GATEWAY_SOURCE_ISSUE_NUMBER" =~ ^[1-9][0-9]*$', block)
        self.assertIn('GATEWAY_TARGET_ISSUE_NUMBER" == "564"', block)
        self.assertIn('GATEWAY_REQUESTER_ID" == "6056661"', block)
        self.assertIn('GATEWAY_REQUESTER_LOGIN" == "mojtaba-arvin"', block)
        self.assertIn("agentnative-m3-007-", block)

    def test_trial_requires_explicit_execution_authorization(self):
        trigger = trigger_block(self.source)
        auth = job_block(self.source, "gateway-dispatch-auth")
        self.assertIn("execution_authorized:", trigger)
        self.assertIn('PHASE" == "trial" && "$EXECUTION_AUTHORIZED" != "true"', auth)
        self.assertIn('PHASE" != "trial" && "$EXECUTION_AUTHORIZED" == "true"', auth)
        self.assertIn("execution_authorized=true", auth)

    def test_cohort_waits_for_static_validation_guard_and_gateway_auth(self):
        block = job_block(self.source, "cohort")
        needs = re.search(r"(?m)^    needs:\s*(.+)$", block)
        self.assertIsNotNone(needs, "cohort must declare job dependencies")
        dependencies = {item.strip() for item in needs.group(1).strip().strip("[]").split(",")}
        self.assertEqual(dependencies, {"static-validation", "guard", "gateway-dispatch-auth"})
        self.assertIn("needs.guard.outputs.allowed == 'true'", block)
        self.assertIn("needs.gateway-dispatch-auth.result == 'success'", block)

    def test_guard_allows_only_workflow_dispatch_on_canonical_branch(self):
        block = job_block(self.source, "guard")
        self.assertIn('GITHUB_EVENT_NAME" == "workflow_dispatch"', block)
        self.assertIn('GITHUB_REF" == "refs/heads/main"', block)
        self.assertIn('echo "allowed=false"', block)

    def test_push_cannot_enable_the_model_cohort(self):
        block = job_block(self.source, "cohort")
        self.assertIn("needs: [static-validation, guard, gateway-dispatch-auth]", block)
        self.assertIn("github.event_name == 'workflow_dispatch'", block)
        self.assertIn("needs.gateway-dispatch-auth.result == 'success'", block)

    def test_dispatch_provenance_is_written_and_verification_artifact_includes_it(self):
        block = job_block(self.source, "cohort")
        self.assertIn("gateway-dispatch-provenance.json", block)
        self.assertIn("GATEWAY_REQUEST_ID", block)
        self.assertIn("inference_executed", block)
        self.assertIn("GATEWAY_TARGET_ISSUE_NUMBER", block)
        verify = block.split("Upload offline verification evidence", 1)[1]
        self.assertIn(".runner-temp/m3-007-output/", verify)
        self.assertNotIn("verification-report.json", verify.split("retention-days:", 1)[0])

    def test_runbook_documents_gateway_only_bootstrap_and_explicit_trial_gate(self):
        runbook = (ROOT / "research" / "M3_007_ALTERNATIVE_COHORT.md").read_text(encoding="utf-8")
        self.assertIn("Gateway-only", runbook)
        self.assertIn("execution_authorized=true", runbook)
        self.assertIn("exact correlated run", runbook)
        self.assertNotIn("Manual fallback", runbook)
        self.assertNotIn("gh workflow run", runbook)

    def test_legacy_feasibility_does_not_watch_shared_smoke_harness(self):
        legacy = (ROOT / ".github" / "workflows" / "m3-model-feasibility.yml").read_text(encoding="utf-8")
        push = re.search(r"(?ms)^  push:\n(.*?)(?=^  workflow_dispatch:)", legacy)
        self.assertIsNotNone(push, "legacy push trigger must exist")
        block = push.group(1)
        self.assertIn("experiments/e007/model_candidates.json", block)
        self.assertIn("experiments/e007/model-lock.json", block)
        self.assertIn("experiments/e009/local_agent.py", block)
        self.assertIn("experiments/e009/agent_gateway.py", block)
        self.assertNotIn("m3_model_smoke.py", block)

    def test_cohort_checks_out_repository_before_reading_manifests(self):
        block = job_block(self.source, "cohort")
        checkout = block.find("uses: actions/checkout@")
        first_manifest_use = block.find('test -f "$LOCK"')
        self.assertGreaterEqual(checkout, 0, "cohort must checkout repository contents")
        self.assertGreaterEqual(first_manifest_use, 0, "cohort must validate the lock file")
        self.assertLess(checkout, first_manifest_use)
        self.assertIn("experiments/e007/model_candidates_v2.json", block)
        self.assertIn("experiments/e007/model-lock-v2.json", block)

    def test_bootstrap_passes_host_runner_capacity_evidence(self):
        block = job_block(self.source, "cohort")
        self.assertIn("--runner-info /out/runner-info.json", block)


if __name__ == "__main__":
    unittest.main()
, block)
        self.assertIn('GATEWAY_TARGET_ISSUE_NUMBER" == "564"', block)
        self.assertIn('GATEWAY_REQUESTER_ID" == "6056661"', block)
        self.assertIn('GATEWAY_REQUESTER_LOGIN" == "mojtaba-arvin"', block)
        self.assertIn("agentnative-m3-007-", block)

    def test_trial_requires_explicit_execution_authorization(self):
        trigger = trigger_block(self.source)
        auth = job_block(self.source, "gateway-dispatch-auth")
        self.assertIn("execution_authorized:", trigger)
        self.assertIn('PHASE" == "trial" && "$EXECUTION_AUTHORIZED" != "true"', auth)
        self.assertIn('PHASE" != "trial" && "$EXECUTION_AUTHORIZED" == "true"', auth)
        self.assertIn("execution_authorized=true", auth)

    def test_cohort_waits_for_static_validation_guard_and_gateway_auth(self):
        block = job_block(self.source, "cohort")
        needs = re.search(r"(?m)^    needs:\s*(.+)$", block)
        self.assertIsNotNone(needs, "cohort must declare job dependencies")
        dependencies = {item.strip() for item in needs.group(1).strip().strip("[]").split(",")}
        self.assertEqual(dependencies, {"static-validation", "guard", "gateway-dispatch-auth"})
        self.assertIn("needs.guard.outputs.allowed == 'true'", block)
        self.assertIn("needs.gateway-dispatch-auth.result == 'success'", block)

    def test_guard_allows_only_workflow_dispatch_on_canonical_branch(self):
        block = job_block(self.source, "guard")
        self.assertIn('GITHUB_EVENT_NAME" == "workflow_dispatch"', block)
        self.assertIn('GITHUB_REF" == "refs/heads/main"', block)
        self.assertIn('echo "allowed=false"', block)

    def test_push_cannot_enable_the_model_cohort(self):
        block = job_block(self.source, "cohort")
        self.assertIn("needs: [static-validation, guard, gateway-dispatch-auth]", block)
        self.assertIn("github.event_name == 'workflow_dispatch'", block)
        self.assertIn("needs.gateway-dispatch-auth.result == 'success'", block)

    def test_dispatch_provenance_is_written_and_verification_artifact_includes_it(self):
        block = job_block(self.source, "cohort")
        self.assertIn("gateway-dispatch-provenance.json", block)
        self.assertIn("GATEWAY_REQUEST_ID", block)
        self.assertIn("inference_executed", block)
        verify = block.split("Upload offline verification evidence", 1)[1]
        self.assertIn(".runner-temp/m3-007-output/", verify)
        self.assertNotIn("verification-report.json", verify.split("retention-days:", 1)[0])

    def test_runbook_documents_gateway_only_bootstrap_and_explicit_trial_gate(self):
        runbook = (ROOT / "research" / "M3_007_ALTERNATIVE_COHORT.md").read_text(encoding="utf-8")
        self.assertIn("Gateway-only", runbook)
        self.assertIn("execution_authorized=true", runbook)
        self.assertIn("exact correlated run", runbook)
        self.assertNotIn("Manual fallback", runbook)
        self.assertNotIn("gh workflow run", runbook)

    def test_legacy_feasibility_does_not_watch_shared_smoke_harness(self):
        legacy = (ROOT / ".github" / "workflows" / "m3-model-feasibility.yml").read_text(encoding="utf-8")
        push = re.search(r"(?ms)^  push:\n(.*?)(?=^  workflow_dispatch:)", legacy)
        self.assertIsNotNone(push, "legacy push trigger must exist")
        block = push.group(1)
        self.assertIn("experiments/e007/model_candidates.json", block)
        self.assertIn("experiments/e007/model-lock.json", block)
        self.assertIn("experiments/e009/local_agent.py", block)
        self.assertIn("experiments/e009/agent_gateway.py", block)
        self.assertNotIn("m3_model_smoke.py", block)

    def test_cohort_checks_out_repository_before_reading_manifests(self):
        block = job_block(self.source, "cohort")
        checkout = block.find("uses: actions/checkout@")
        first_manifest_use = block.find('test -f "$LOCK"')
        self.assertGreaterEqual(checkout, 0, "cohort must checkout repository contents")
        self.assertGreaterEqual(first_manifest_use, 0, "cohort must validate the lock file")
        self.assertLess(checkout, first_manifest_use)
        self.assertIn("experiments/e007/model_candidates_v2.json", block)
        self.assertIn("experiments/e007/model-lock-v2.json", block)

    def test_bootstrap_passes_host_runner_capacity_evidence(self):
        block = job_block(self.source, "cohort")
        self.assertIn("--runner-info /out/runner-info.json", block)


if __name__ == "__main__":
    unittest.main()
