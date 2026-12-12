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
        block = push.group(1)
        self.assertIn('"research/**"', block)
        self.assertNotIn("paths:", block)

    def test_push_validation_jobs_are_not_conditionally_skipped(self):
        for name in ("static-validation", "guard"):
            block = job_block(self.source, name)
            self.assertNotRegex(block, r"(?m)^    if:")
        static = job_block(self.source, "static-validation")
        self.assertNotIn("OLLAMA_IMAGE", static)
        self.assertNotIn("ollama pull", static.lower())
        self.assertNotIn("inference", static.lower())

    def test_manual_dispatch_exposes_only_the_three_separated_phases(self):
        trigger = trigger_block(self.source)
        self.assertIn("workflow_dispatch:", trigger)
        self.assertIn("options: [bootstrap, verify, trial]", trigger)
        self.assertIn("default: bootstrap", trigger)

    def test_gateway_dispatch_has_declared_request_id_and_exact_run_correlation(self):
        trigger = trigger_block(self.source)
        run_name = next(
            line for line in self.source.splitlines() if line.strip().startswith("run-name:")
        )
        self.assertIn("run-name: M3-007 /", self.source)
        self.assertRegex(
            run_name,
            r"\$\{\{[^}]*\binputs\.gateway_request_id\b[^}]*\}\}",
        )
        self.assertIn("github.workflow", run_name)
        self.assertIn("gateway_request_id:", trigger)
        self.assertIn("leave blank for manual dispatch", trigger)
        self.assertIn("required: false", trigger)

    def test_runbook_documents_gateway_bootstrap_correlation_and_manual_fallback(self):
        runbook = (ROOT / "research" / "M3_007_ALTERNATIVE_COHORT.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("GH-001 `workflow.dispatch`", runbook)
        self.assertIn("`request_id_input=gateway_request_id`", runbook)
        self.assertIn("read back that exact correlated run", runbook)
        self.assertIn("Manual fallback", runbook)
        normalized_runbook = " ".join(runbook.split())
        self.assertIn("exact run identity", normalized_runbook)
        self.assertIn("falls back to the workflow name", normalized_runbook)

    def test_cohort_waits_for_static_validation_and_dispatch_guard(self):
        block = job_block(self.source, "cohort")
        needs = re.search(r"(?m)^    needs:\s*(.+)$", block)
        self.assertIsNotNone(needs, "cohort must declare job dependencies")
        dependencies = {
            item.strip()
            for item in needs.group(1).strip().strip("[]").split(",")
        }
        self.assertEqual(dependencies, {"static-validation", "guard"})
        self.assertIn("needs.guard.outputs.allowed == 'true'", block)

    def test_guard_allows_only_manual_dispatch_on_canonical_branch(self):
        block = job_block(self.source, "guard")
        self.assertIn('GITHUB_EVENT_NAME" == "workflow_dispatch"', block)
        self.assertIn('GITHUB_REF" == "refs/heads/research/reboot-core"', block)
        self.assertIn('echo "allowed=false"', block)

    def test_push_cannot_enable_the_model_cohort(self):
        block = job_block(self.source, "cohort")
        guard = job_block(self.source, "guard")
        self.assertIn("needs: [static-validation, guard]", block)
        self.assertIn("GITHUB_EVENT_NAME", guard)
        self.assertIn("workflow_dispatch", guard)


    def test_manual_cohort_gate_checks_event_branch_and_guard(self):
        block = job_block(self.source, "cohort")
        self.assertIn("needs: [static-validation, guard]", block)
        self.assertIn("github.event_name == 'workflow_dispatch'", block)
        self.assertIn("github.ref == 'refs/heads/research/reboot-core'", block)
        self.assertIn("needs.guard.outputs.allowed == 'true'", block)

    def test_legacy_feasibility_does_not_watch_shared_smoke_harness(self):
        legacy = (ROOT / ".github" / "workflows" / "m3-model-feasibility.yml").read_text(
            encoding="utf-8"
        )
        push = re.search(
            r"(?ms)^  push:\n(.*?)(?=^  workflow_dispatch:)",
            legacy,
        )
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
        first_manifest_use = block.find("test -f \"$LOCK\"")
        self.assertGreaterEqual(checkout, 0, "cohort must checkout repository contents")
        self.assertGreaterEqual(first_manifest_use, 0, "cohort must validate the lock file")
        self.assertLess(checkout, first_manifest_use, "checkout must precede manifest access")
        self.assertIn("experiments/e007/model_candidates_v2.json", block)
        self.assertIn("experiments/e007/model-lock-v2.json", block)

    def test_bootstrap_passes_host_runner_capacity_evidence(self):
        block = job_block(self.source, "cohort")
        self.assertIn("--runner-info /out/runner-info.json", block)


if __name__ == "__main__":
    unittest.main()
