import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "m3-007-alternative-models-v3.yml"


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


class M3007WorkflowV3ContractTests(unittest.TestCase):
    def setUp(self):
        self.source = WORKFLOW.read_text(encoding="utf-8")

    def test_static_validation_is_a_real_job(self):
        block = job_block(self.source, "static-validation")
        self.assertIn("runs-on: ubuntu-26.04", block)
        self.assertIn("test_m3_alt_model_cohort.py", block)
        self.assertIn("test_m3_007_workflow_v3.py", block)
        self.assertIn("timeout-minutes: 10", block)

    def test_push_trigger_covers_legacy_and_canonical_issue_branch(self):
        push = re.search(
            r"(?ms)^  push:\n(.*?)(?=^  workflow_dispatch:)",
            trigger_block(self.source),
        )
        self.assertIsNotNone(push, "push trigger must exist")
        self.assertIn('"research/**"', push.group(1))
        self.assertIn('"test/issue-1319-m3-007-v3"', push.group(1))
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

    def test_v3_target_issue_is_separate_from_protected_m3_issue(self):
        block = job_block(self.source, "gateway-dispatch-auth")
        self.assertIn('GATEWAY_TARGET_ISSUE_NUMBER" == "1319"', block)
        self.assertNotIn('GATEWAY_TARGET_ISSUE_NUMBER" == "564"', block)
        draft = json.loads((ROOT / "experiments" / "e007" / "m3-cohort-draft-postgres.json").read_text())
        self.assertEqual(set(draft.get("model_tiers", {})), {"strong", "medium", "weak"})
        self.assertTrue(all(value is None for value in draft["model_tiers"].values()))
        self.assertIsNone(draft.get("immutable_model_versions"))

    def test_pull_requests_run_static_validation_without_dispatching_cohort(self):
        trigger = trigger_block(self.source)
        self.assertIn("pull_request:", trigger)
        self.assertIn('".github/workflows/m3-007-alternative-models-v3.yml"', trigger)
        guard = job_block(self.source, "guard")
        self.assertIn('GITHUB_EVENT_NAME" == "workflow_dispatch"', guard)
        cohort = job_block(self.source, "cohort")
        self.assertIn("github.event_name == 'workflow_dispatch'", cohort)

    def test_gateway_auth_validates_app_actor_owner_and_source_issue(self):
        block = job_block(self.source, "gateway-dispatch-auth")
        self.assertIn('GATEWAY_ACTOR" == "mojtaba-repository-automation[bot]"', block)
        self.assertIn('GATEWAY_DISPATCH_ACTOR_ID" == "365439602"', block)
        self.assertIn('GATEWAY_SOURCE_ISSUE_NUMBER" =~ ^[1-9][0-9]*$', block)
        self.assertIn('GATEWAY_TARGET_ISSUE_NUMBER" == "1319"', block)
        self.assertIn('GATEWAY_REQUESTER_ID" == "6056661"', block)
        self.assertIn('GATEWAY_REQUESTER_LOGIN" == "mojtaba-arvin"', block)
        self.assertIn("agentnative-m3-007-v3-", block)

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
        self.assertIn(".runner-temp/m3-007-v3-output/", verify)
        self.assertNotIn("verification-report.json", verify.split("retention-days:", 1)[0])

    def test_runbook_documents_gateway_only_bootstrap_and_explicit_trial_gate(self):
        runbook = (ROOT / "research" / "M3_007_ALTERNATIVE_COHORT.md").read_text(encoding="utf-8")
        self.assertIn("Gateway-only", runbook)
        self.assertIn("execution_authorized=true", runbook)
        self.assertIn("exact correlated run", runbook)
        self.assertNotIn("Manual fallback", runbook)
        self.assertNotIn("gh workflow run", runbook)
        self.assertIn("#52235554586", runbook)
        self.assertIn("#52236278834", runbook)
        self.assertIn("#53104376590", runbook)
        self.assertIn("#53104596793", runbook)
        self.assertIn("#53104768215", runbook)
        self.assertIn("0/6 cells verified", runbook)
        self.assertIn("inference_executed=false", runbook)
        self.assertIn("No model is qualified", runbook)


    def test_readme_keeps_m3_007_feasibility_separate_from_qwen3_factorial(self):
        readme = (ROOT / "experiments" / "e007" / "README.md").read_text(encoding="utf-8")
        self.assertIn("No E-007 Qwen3 v2 factorial model dispatch has occurred.", readme)
        self.assertIn("#53104768215", readme)
        self.assertIn("0/6 cells verified", readme)
        self.assertIn("No model is selected or qualified", readme)
        self.assertIn("offline verification runs (#53104376590 and #53104596793)", readme)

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
        self.assertIn("experiments/e007/model_candidates_v3.json", block)
        self.assertIn("experiments/e007/model-lock-v3.json", block)

    def test_bootstrap_passes_host_runner_capacity_evidence(self):
        block = job_block(self.source, "cohort")
        self.assertIn("--runner-info /out/runner-info.json", block)


    def test_v3_candidate_set_is_exact_and_fail_closed(self):
        import json
        candidates = json.loads((ROOT / "experiments" / "e007" / "model_candidates_v3.json").read_text())
        self.assertEqual(candidates["cohort"], "m3-007-alternative-cpu-v2")
        self.assertEqual(
            {item["tag"]: item["tier"] for item in candidates["models"]},
            {"llama3.1:8b": "weak", "granite4.2:8b": "medium", "qwen3:8b": "strong"},
        )
        self.assertTrue(candidates["no_apply"])
        self.assertFalse(candidates["policy"]["apply_enabled"])
        self.assertFalse(candidates["policy"]["gpu_allowed"])
        self.assertEqual(candidates["policy"]["paid_api_usd_ceiling"], 0)
        self.assertEqual(candidates["policy"]["inference_network"], "none")

    def test_v3_workflow_has_a_separate_non_inference_seal_phase(self):
        trigger = trigger_block(self.source)
        self.assertIn("options: [bootstrap, seal, verify, trial]", trigger)
        self.assertIn("bootstrap_run_id:", trigger)
        seal = job_block(self.source, "seal")
        self.assertIn("phase == 'seal'", seal)
        self.assertIn("m3_alt_model_cohort.py seal", seal)
        self.assertIn("--lock-filename model-lock-v3.json", seal)
        self.assertIn("inference_executed", seal)
        self.assertIn("execution_authorized", seal)

    def test_v3_workflow_pins_the_runner_os_family(self):
        for name in ("static-validation", "guard", "gateway-dispatch-auth", "cohort", "seal"):
            self.assertIn("runs-on: ubuntu-26.04", job_block(self.source, name))
            self.assertNotIn("ubuntu-latest", job_block(self.source, name))

    def test_v3_preregistration_gate_precedes_model_download(self):
        block = job_block(self.source, "cohort")
        gate = block.index("verify_model_lock_v3.py")
        download = block.index("Pull pinned runtime images")
        self.assertLess(gate, download)
        self.assertIn("M3-007-ALTERNATE-CPU-CANDIDATES-20270101-V1", block)
        self.assertIn("M3-007-ALTERNATE-CPU-LOCK-20270101-V1", block)


    def test_e007_factorial_preflight_excludes_m3_007_candidate_paths(self):
        preflight = (ROOT / ".github" / "workflows" / "e007-preflight.yml").read_text(encoding="utf-8")
        self.assertIn('"experiments/e007/**"', preflight)
        self.assertIn('"experiments/e009/**"', preflight)
        self.assertNotIn('".github/workflows/e007-preflight.yml"', preflight)
        for path in (
            "!experiments/e007/README.md",
            "!experiments/e007/m3_alt_model_cohort.py",
            "!experiments/e007/model_candidates_v3.json",
            "!experiments/e007/model-lock-v3.json",
            "!experiments/e007/model-lock-v3.sha256",
            "!experiments/e007/verify_model_lock_v3.py",
            "!experiments/e007/test_m3_007_*.py",
            "!experiments/e007/test_m3_alt_model_cohort.py",
            "!experiments/e007/test_model_lock_v3.py",
            "!experiments/e007/test_public_preflight_docs.py",
        ):
            self.assertIn(f'"{path}"', preflight)


if __name__ == "__main__":
    unittest.main()
