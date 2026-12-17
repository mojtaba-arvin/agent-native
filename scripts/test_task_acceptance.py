import json
import re
import unittest
from pathlib import Path

from task_acceptance import evaluate_exit_status, select_mode


class TaskAcceptanceTests(unittest.TestCase):
    def context(self, *, labels=("v1", "kind:code"), paths=("src/runtime.py",), has_acceptance=True):
        return {
            "task_id": "T07",
            "issue_labels": list(labels),
            "changed_paths": list(paths),
            "has_acceptance": has_acceptance,
        }

    def research_context(self, *, number=290, labels=("kind:research",), state="open",
                         has_goal=True, has_acceptance=True,
                         paths=("experiments/e007/m3_alt_model_cohort.py",
                                "experiments/e007/test_m3_alt_model_cohort.py",
                                "research/M3_007_ALTERNATIVE_COHORT.md")):
        return {
            "task_id": None,
            "research_issue": {
                "number": number,
                "state": state,
                "labels": list(labels),
                "has_goal": has_goal,
                "has_acceptance": has_acceptance,
            },
            "changed_paths": list(paths),
        }

    def code_context(self, *, number=665, labels=("kind:code",), state="open",
                     has_scope=True, has_acceptance=True,
                     paths=("internal/worker/observability.go",
                            "internal/worker/observability_test.go",
                            "experiments/e002/worker-observability-contract.md")):
        return {
            "task_id": None,
            "code_issue": {
                "number": number,
                "state": state,
                "labels": list(labels),
                "has_scope": has_scope,
                "has_acceptance": has_acceptance,
            },
            "changed_paths": list(paths),
        }

    def process_context(self, *, number=651, labels=("kind:process",), state="open",
                         has_goal=True, has_acceptance=True, has_acceptance_script=False):
        return {
            "task_id": None,
            "process_issue": {
                "number": number,
                "state": state,
                "labels": list(labels),
                "has_goal": has_goal,
                "has_acceptance": has_acceptance,
                "has_acceptance_script": has_acceptance_script,
            },
            "changed_paths": ["project-control/PREREGISTRATIONS.json"],
        }

    def test_code_issue_selects_skip_code_mode(self):
        self.assertEqual(select_mode(self.code_context()), "skip-code")

    def test_code_issue_requires_open_exact_kind_and_unblocked_state(self):
        with self.assertRaisesRegex(ValueError, "open"):
            select_mode(self.code_context(state="closed"))
        with self.assertRaisesRegex(ValueError, "kind:code"):
            select_mode(self.code_context(labels=("kind:research",)))
        with self.assertRaisesRegex(ValueError, "kind:code"):
            select_mode(self.code_context(labels=("kind:code", "kind:research")))
        with self.assertRaisesRegex(ValueError, "kind:code"):
            select_mode(self.code_context(labels=("kind:code", "blocked")))

    def test_code_issue_requires_scope_and_acceptance(self):
        with self.assertRaisesRegex(ValueError, "Scope and Acceptance"):
            select_mode(self.code_context(has_scope=False))
        with self.assertRaisesRegex(ValueError, "Scope and Acceptance"):
            select_mode(self.code_context(has_acceptance=False))

    def test_code_issue_rejects_empty_or_frozen_gate_paths(self):
        with self.assertRaisesRegex(ValueError, "at least one file"):
            select_mode(self.code_context(paths=()))
        for path in (
            "acceptance/T16.sh",
            ".github/workflows/task-acceptance.yml",
            "project-control/PREREGISTRATIONS.json",
            "DECISIONS.json",
            "scripts/task_acceptance.py",
            "scripts/test_task_acceptance.py",
        ):
            with self.subTest(path=path):
                with self.assertRaisesRegex(ValueError, "acceptance/workflow/frozen gate"):
                    select_mode(self.code_context(paths=(path,)))

    def test_process_issue_selects_skip_process_mode(self):
        self.assertEqual(select_mode(self.process_context()), "skip-process")

    def test_process_issue_requires_open_exact_kind_and_unblocked_state(self):
        with self.assertRaisesRegex(ValueError, "open"):
            select_mode(self.process_context(state="closed"))
        with self.assertRaisesRegex(ValueError, "kind:process"):
            select_mode(self.process_context(labels=("kind:docs",)))
        with self.assertRaisesRegex(ValueError, "kind:process"):
            select_mode(self.process_context(labels=("kind:process", "kind:research")))
        with self.assertRaisesRegex(ValueError, "kind:process"):
            select_mode(self.process_context(labels=("kind:process", "blocked")))

    def test_process_issue_requires_goal_and_acceptance(self):
        with self.assertRaisesRegex(ValueError, "Goal and Acceptance"):
            select_mode(self.process_context(has_goal=False))
        with self.assertRaisesRegex(ValueError, "Goal and Acceptance"):
            select_mode(self.process_context(has_acceptance=False))

    def test_process_issue_with_acceptance_script_must_use_task_reference(self):
        with self.assertRaisesRegex(ValueError, "must use Task"):
            select_mode(self.process_context(has_acceptance_script=True))

    def test_research_issue_selects_test_backed_research_ci_mode(self):
        self.assertEqual(select_mode(self.research_context()), "research-ci")

    def test_research_issue_requires_open_unblocked_research_label(self):
        with self.assertRaisesRegex(ValueError, "open"):
            select_mode(self.research_context(state="closed"))
        with self.assertRaisesRegex(ValueError, "kind:research"):
            select_mode(self.research_context(labels=("kind:docs",)))
        with self.assertRaisesRegex(ValueError, "kind:research"):
            select_mode(self.research_context(labels=("kind:research", "kind:docs")))
        with self.assertRaisesRegex(ValueError, "kind:research"):
            select_mode(self.research_context(labels=("kind:research", "blocked")))

    def test_research_issue_requires_goal_and_acceptance(self):
        with self.assertRaisesRegex(ValueError, "Goal and Acceptance"):
            select_mode(self.research_context(has_acceptance=False))

    def test_research_issue_requires_research_and_test_files(self):
        with self.assertRaisesRegex(ValueError, "research artifacts"):
            select_mode(self.research_context(paths=("tests/test_only.py",)))
        with self.assertRaisesRegex(ValueError, "test file"):
            select_mode(self.research_context(paths=("research/only.md",)))

    def test_native_go_and_rust_sources_count_as_test_inputs(self):
        context = self.research_context(paths=(
            "experiments/e002/go/storage/postgres.go",
            "experiments/e002/rust/src/storage.rs",
        ))
        self.assertEqual(select_mode(context), "research-ci")

    def test_native_beam_sources_count_as_test_inputs(self):
        context = self.research_context(paths=(
            "experiments/e002/beam/lib/agent_native_e002_beam/server.ex",
        ))
        self.assertEqual(select_mode(context), "research-ci")

    def test_research_issue_rejects_product_and_frozen_state_paths(self):
        with self.assertRaisesRegex(ValueError, "non-research paths"):
            select_mode(self.research_context(paths=("src/agent_native/runtime.py",
                                                     "experiments/e007/test_x.py")))
        with self.assertRaisesRegex(ValueError, "frozen project state"):
            select_mode(self.research_context(paths=("experiments/e007/test_x.py",
                                                     "project-control/HANDOFF.md")))

    def test_issue_324_can_change_only_exact_t16_acceptance_path(self):
        context = self.research_context(
            number=324,
            paths=("acceptance/T16.sh",
                   "experiments/e002/t16/release_discovery.py",
                   "experiments/e002/t16/tests/test_release_discovery.py",
                   "research/T16_RELEASE_DISCOVERY.md"),
        )
        self.assertEqual(select_mode(context), "research-ci")

    def test_t16_acceptance_exception_rejects_other_issue_numbers(self):
        context = self.research_context(
            number=325,
            paths=("acceptance/T16.sh",
                   "experiments/e002/t16/release_discovery.py",
                   "experiments/e002/t16/tests/test_release_discovery.py"),
        )
        with self.assertRaisesRegex(ValueError, "acceptance/T16.sh"):
            select_mode(context)

    def test_t16_acceptance_exception_rejects_every_other_acceptance_path(self):
        for path in ("acceptance/T17.sh", "acceptance/T16.sh.md",
                     "acceptance/nested/T16.sh", "acceptance/T16.sh.extra"):
            with self.subTest(path=path):
                context = self.research_context(
                    number=324,
                    paths=(path,
                           "acceptance/T16.sh",
                           "experiments/e002/t16/release_discovery.py",
                           "experiments/e002/t16/tests/test_release_discovery.py"),
                )
                with self.assertRaisesRegex(ValueError, "non-research paths"):
                    select_mode(context)

    def test_research_issue_rejects_t16_path_without_exact_issue_binding(self):
        context = self.research_context(
            number=324,
            paths=("acceptance/T16.sh.md",
                   "experiments/e002/t16/release_discovery.py",
                   "experiments/e002/t16/tests/test_release_discovery.py"),
        )
        with self.assertRaisesRegex(ValueError, "non-research paths"):
            select_mode(context)

    def test_research_ci_exit_status_is_the_acceptance_result(self):
        self.assertEqual(evaluate_exit_status("research-ci", 0), 0)
        self.assertEqual(evaluate_exit_status("research-ci", 3), 3)

    def test_acceptance_only_pr_is_expected_failure_mode(self):
        ctx = self.context(paths=("acceptance/T07.sh",))
        self.assertEqual(select_mode(ctx), "expect-failure")

    def test_acceptance_only_pr_requires_script_at_head(self):
        ctx = self.context(paths=("acceptance/T07.sh",), has_acceptance=False)
        with self.assertRaisesRegex(ValueError, "not present"):
            select_mode(ctx)

    def test_process_maintenance_can_omit_acceptance(self):
        ctx = self.context(labels=("v1", "kind:process"), has_acceptance=False)
        self.assertEqual(select_mode(ctx), "skip-process")

    def test_non_process_pr_cannot_omit_acceptance(self):
        ctx = self.context(has_acceptance=False)
        with self.assertRaisesRegex(ValueError, "Missing acceptance/T07.sh"):
            select_mode(ctx)

    def test_implementation_pr_uses_normal_mode(self):
        self.assertEqual(select_mode(self.context()), "normal")

    def test_expected_failure_is_a_successful_required_check(self):
        self.assertEqual(evaluate_exit_status("expect-failure", 1), 0)
        self.assertEqual(evaluate_exit_status("expect-failure", 0), 1)

    def test_normal_mode_preserves_script_exit_code(self):
        self.assertEqual(evaluate_exit_status("normal", 0), 0)
        self.assertEqual(evaluate_exit_status("normal", 9), 9)

    def test_process_skip_is_successful(self):
        self.assertEqual(evaluate_exit_status("skip-process", 0), 0)

    def test_code_skip_is_successful(self):
        self.assertEqual(evaluate_exit_status("skip-code", 0), 0)

    def test_exact_acceptance_path_is_required_for_negative_mode(self):
        ctx = self.context(paths=("acceptance/T07.sh", "README.md"))
        self.assertEqual(select_mode(ctx), "normal")



class NightlyWorkflowContractTests(unittest.TestCase):
    def test_nightly_schedule_matches_t19_acceptance_contract(self):
        workflow = Path(".github/workflows/nightly-acceptance.yml").read_text(encoding="utf-8")
        acceptance = Path("acceptance/T19.sh").read_text(encoding="utf-8")
        expected = re.search(r'"daily schedule": \'cron: "([^"]+)"\'', acceptance)
        actual = re.findall(r'^\s+- cron: "([^"]+)"$', workflow, re.MULTILINE)
        self.assertIsNotNone(expected, "T19 must declare its expected daily schedule")
        self.assertEqual(actual, [expected.group(1)])

    def test_both_scheduled_workflows_support_gateway_dispatch_correlation(self):
        for path in (".github/workflows/ci.yml", ".github/workflows/nightly-acceptance.yml"):
            with self.subTest(path=path):
                workflow = Path(path).read_text(encoding="utf-8")
                self.assertIn(
                    "run-name: ${{ (github.event_name == 'workflow_dispatch' && inputs.gateway_request_id) || github.run_id }}",
                    workflow,
                )
                self.assertRegex(
                    workflow,
                    r"(?ms)^  workflow_dispatch:\n    inputs:\n      gateway_request_id:\n",
                )


    def test_nightly_process_health_uses_gateway_managed_pause_state(self):
        workflow = Path(".github/workflows/nightly-acceptance.yml").read_text(encoding="utf-8")
        self.assertIn("  contents: read", workflow)
        self.assertIn("  issues: write", workflow)
        self.assertNotIn("  actions: write", workflow)
        self.assertIn("CURRENT_PAUSE_STATE: ${{ vars.NEW_WORK_PAUSED }}", workflow)
        self.assertIn('if [[ "$CURRENT_PAUSE_STATE" == "true" ]]; then', workflow)
        self.assertIn("owner/Gateway must clear it", workflow)
        self.assertNotIn("gh api --method PATCH", workflow)
        self.assertNotIn('gh api --method POST "$variable_collection"', workflow)

    def test_nightly_t16_restore_and_process_ratio_are_reproducible(self):
        workflow = Path(".github/workflows/nightly-acceptance.yml").read_text(encoding="utf-8")
        self.assertIn("T16_EXPECTED_SOURCE_SHA: 9e7dff10fd7c70b1fbd687e49d38093131ca9bdb", workflow)
        self.assertIn('if ! git cat-file -e "$commit^" 2>/dev/null; then', workflow)
        self.assertIn('parent="$(git rev-parse --verify "$commit^")"', workflow)
        self.assertIn('echo "Docs/state file changes: $marked / $total ($percent%)', workflow)
        self.assertIn('commits="$(git rev-list --first-parent main)"', workflow)
        self.assertNotIn("git rev-list --first-parent -n 50 main", workflow)
        self.assertIn("across the complete first-parent history", workflow)

    def test_nightly_acceptance_failure_names_are_emitted_to_logs(self):
        workflow = Path(".github/workflows/nightly-acceptance.yml").read_text(encoding="utf-8")
        self.assertIn("RUNNING_ACCEPTANCE_SCRIPT=%s", workflow)
        self.assertIn("PASS_ACCEPTANCE_SCRIPT=%s", workflow)
        self.assertIn("FAIL_ACCEPTANCE_SCRIPT=%s", workflow)
        self.assertIn("FAILED_ACCEPTANCE_SCRIPTS=%s", workflow)
        self.assertIn("steps.acceptance.outputs.failed_scripts", workflow)

    def test_t05_crash_reconciliation_marker_matches_postgres_test(self):
        acceptance = Path("acceptance/T05.sh").read_text(encoding="utf-8")
        postgres = Path("experiments/e002/test_postgres_reference_adapter.py").read_text(encoding="utf-8")
        self.assertIn("test_commit_then_process_crash_before_response_reconciles", acceptance)
        self.assertIn("def test_commit_then_process_crash_before_response_reconciles", postgres)
        self.assertIn("test_sigkill_after_commit_before_response_reconciles", postgres)
        ci_workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn(
            "--require-test reference.test_commit_then_process_crash_before_response_reconciles",
            ci_workflow,
        )

    def test_agent_task_event_admission_runs_inside_validate_job(self):
        workflow = Path(".github/workflows/agent-task.yml").read_text(encoding="utf-8")
        manifest = json.loads(Path("bootstrap-manifest.json").read_text(encoding="utf-8"))
        component_version = manifest["desired_state"]["components"]["github-agent-gateway"]["version"]
        validate_job = workflow.split("  validate:", 1)[1].split("  execute:", 1)[0]
        trigger_block = workflow.split("on:", 1)[1].split("permissions:", 1)[0]
        if component_version == "0.1.0-rc.7":
            self.assertIn("\n    if: >-", validate_job)
            self.assertIn("github.ref == format('refs/heads/{0}', github.event.repository.default_branch)", validate_job)
            self.assertIn("github.event.issue.pull_request == null", validate_job)
            self.assertIn("!startsWith(github.event.issue.body || '', 'gateway-request:v1')", validate_job)
            self.assertIn("github.event_name == 'issues'", validate_job)
            self.assertIn("github.event_name == 'issue_comment'", validate_job)
            self.assertIn("github.actor == 'mojtaba-repository-automation[bot]'", validate_job)
            self.assertNotIn("Determine whether this event carries an authorized task", validate_job)
            self.assertNotIn("id: trigger", validate_job)
            self.assertIn("if: github.event_name == 'workflow_dispatch'", validate_job)
            self.assertIn("issues:", trigger_block)
            self.assertIn("types: [opened]", trigger_block)
            self.assertIn("issue_comment:", trigger_block)
            self.assertIn("types: [created]", trigger_block)
        else:
            self.assertNotIn("\n    if:", validate_job)
            self.assertIn("Determine whether this event carries an authorized task", validate_job)
            self.assertIn("id: trigger", validate_job)
            self.assertIn("if: steps.trigger.outputs.authorized == 'true'", validate_job)
            self.assertNotIn("issues:", trigger_block)
            self.assertNotIn("issue_comment:", trigger_block)
            self.assertIn('EVENT_ACTOR"] == "mojtaba-repository-automation[bot]"', validate_job)
        self.assertIn("workflow_dispatch:", trigger_block)
    def test_t19_acceptance_contract_matches_full_history_metric(self):
        workflow = Path(".github/workflows/nightly-acceptance.yml").read_text(encoding="utf-8")
        acceptance = Path("acceptance/T19.sh").read_text(encoding="utf-8")
        self.assertIn(
            '"complete first-parent history": "git rev-list --first-parent main"',
            acceptance,
        )
        self.assertNotIn("git rev-list --first-parent -n 50 main", workflow)
        self.assertIn('commits="$(git rev-list --first-parent main)"', workflow)
        self.assertIn("across the complete first-parent history", workflow)

if __name__ == "__main__":
    unittest.main()
