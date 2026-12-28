import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import task_gate as gate

BASE_TASK = {
    "state": "open",
    "labels": ["v1", "kind:code"],
    "deps_closed": True,
    "attempts": 0,
    "budget": 3,
}


def make_context(files, kind="code", **overrides):
    task = copy.deepcopy(BASE_TASK)
    task["labels"] = ["v1", f"kind:{kind}"]
    context = {
        "files": files,
        "body": "Task: T07\n\nok",
        "task": task,
        "acceptance_exists": True,
        "paused": False,
    }
    for key, value in overrides.items():
        if key in task:
            task[key] = value
        else:
            context[key] = value
    return context



def make_research_context(files, **overrides):
    context = {
        "files": files,
        "body": "Research issue: #290\n\nM3-007 implementation",
        "research_issue": {
            "number": 290,
            "title": "[M3-007] Preregister alternative zero-cost CPU model feasibility cohort",
            "state": "open",
            "labels": ["kind:research"],
            "has_goal": True,
            "has_acceptance": True,
        },
        "paused": False,
    }
    context.update(overrides)
    return context


def make_process_context(files, **overrides):
    context = {
        "files": files,
        "body": "Process issue: #667",
        "process_issue": {
            "number": 667,
            "title": "[T31] process task",
            "state": "open",
            "labels": ["kind:process"],
            "has_goal": True,
            "has_acceptance": True,
        },
        "paused": False,
    }
    context.update(overrides)
    return context


def make_t02_process_context(files, issue_number=1156):
    context = make_process_context(files)
    context["body"] = f"Process issue: #{issue_number}"
    context["process_issue"]["number"] = issue_number
    return context


def make_main_branch_migration_context(files, owner=True, issue_number=572):
    context = make_process_context(files)
    context["body"] = f"Process issue: #{issue_number}"
    context["process_issue"]["number"] = issue_number
    context["repository_owner_is_pr_author"] = owner
    return context


def make_code_issue_context(files, **overrides):
    context = {
        "files": files,
        "body": "Issue: #665",
        "code_issue": {
            "number": 665,
            "title": "fix: bounded cancellation reason classes",
            "state": "open",
            "labels": ["kind:code"],
            "has_scope": True,
            "has_acceptance": True,
        },
        "paused": False,
    }
    context.update(overrides)
    return context


class TaskGateTests(unittest.TestCase):
    def assert_passes(self, context):
        self.assertEqual(gate.evaluate(context), [])

    def assert_fails(self, context, needle):
        violations = gate.evaluate(context)
        self.assertTrue(any(needle in item for item in violations), violations)

    def test_valid_code_pr(self):
        self.assert_passes(make_context(["src/agent_native/runtime.py", "tests/test_runtime.py"]))

    def test_missing_task_line(self):
        self.assert_fails({"files": ["src/a.py"], "body": "no task"}, "Task: T07")

    def test_duplicate_pr_task_lines_fail_closed(self):
        context = make_context(
            ["src/a.py", "tests/test_a.py"],
            body="Task: T07\nTask: T08",
        )
        self.assert_fails(context, "exactly one Task")

    def test_malformed_pr_task_line_fails_closed(self):
        context = make_context(
            ["src/a.py", "tests/test_a.py"],
            body="Task: T7",
        )
        self.assert_fails(context, "malformed")

    def test_canonical_issue_title_resolves_task_from_body(self):
        issue = {
            "number": 396,
            "title": "fix(governance): resolve task IDs from issue body",
            "body": "Task: T07\n\nAttempt budget: 3",
            "state": "open",
            "labels": ["v1", "kind:code"],
        }
        context = {
            "files": ["src/runtime.py", "tests/test_runtime.py"],
            "body": "Task: T07\n\nImplementation",
            "issues": [issue],
            "attempts": 0,
            "acceptance_exists": True,
            "paused": False,
        }
        self.assert_passes(context)

    def test_legacy_bracketed_title_remains_supported(self):
        issue = {
            "number": 7,
            "title": "[T07] legacy task title",
            "body": "Attempt budget: 3",
            "state": "open",
            "labels": ["v1", "kind:code"],
        }
        self.assertEqual(gate.resolve_task_issue([issue], "T07"), issue)

    def test_duplicate_task_body_lines_fail_closed(self):
        issue = {
            "number": 7,
            "title": "fix: canonical title",
            "body": "Task: T07\nTask: T07",
            "state": "open",
            "labels": ["v1", "kind:code"],
        }
        with self.assertRaisesRegex(ValueError, "multiple Task"):
            gate.resolve_task_issue([issue], "T07")

    def test_missing_task_identity_on_canonical_title_does_not_resolve(self):
        issue = {
            "number": 7,
            "title": "fix: canonical title",
            "body": "No task identifier",
            "state": "open",
            "labels": ["v1", "kind:code"],
        }
        self.assertIsNone(gate.resolve_task_issue([issue], "T07"))

    def test_duplicate_task_ids_across_issues_fail_closed(self):
        issues = [
            {"number": 7, "title": "first", "body": "Task: T07", "state": "open", "labels": ["v1"]},
            {"number": 8, "title": "second", "body": "Task: T07", "state": "open", "labels": ["v1"]},
        ]
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            gate.resolve_task_issue(issues, "T07")

    def test_body_and_legacy_title_task_id_conflict_fails_closed(self):
        issue = {
            "number": 7,
            "title": "[T08] legacy title",
            "body": "Task: T07",
            "state": "open",
            "labels": ["v1"],
        }
        with self.assertRaisesRegex(ValueError, "conflicts"):
            gate.resolve_task_issue([issue], "T07")

    def test_unknown_task_issue(self):
        self.assert_fails({"files": ["src/a.py"], "body": "Task: T07", "task": None}, "No unique v1 issue")

    def test_docs_only_pr_rejected_for_code_task(self):
        self.assert_fails(make_context(["README.md", "docs/status.md"]), "must change at least one")

    def test_status_files_frozen(self):
        self.assert_fails(make_context(["src/a.py", "research/archive/project-control-2026-12-26/HANDOFF.md"]), "frozen")
        self.assert_fails(make_context(["src/a.py", "research/archive/project-control-2026-12-26/TASKS.json"]), "frozen")

    def test_root_decision_registry_only_for_decision_kind(self):
        self.assert_passes(make_context(["DECISIONS.json", "docs/decision.md"], kind="decision"))
        self.assert_fails(make_context(["DECISIONS.json", "docs/decision.md"], kind="code"), "frozen")

    def test_project_control_decision_event_remains_frozen(self):
        self.assert_fails(
            make_context(
                ["research/registry/decision-events.jsonl", "docs/decision.md"],
                kind="decision",
            ),
            "frozen",
        )

    def test_t02_process_issue_allows_only_the_exact_operational_script_paths(self):
        files = [
            ".github/workflows/t02-end-to-end-ci-rehearsal.yml",
            "experiments/e002/t02/probe-t02-host.sh",
            "experiments/e002/t02/publish-measured-evidence.py",
            "experiments/e002/t02/publish-preflight-evidence.py",
            "experiments/e002/t02/run-t02-external.sh",
            "experiments/e002/t02/run-t02-local-preflight.sh",
            "experiments/e002/t02/test_ci_rehearsal_contract.py",
            "docs/T02_CONTROLLED_BENCHMARK.md",
        ]
        self.assert_passes(make_t02_process_context(files))
        self.assertEqual(
            gate.T02_PROCESS_IMPLEMENTATION_PATHS,
            frozenset({
                "experiments/e002/t02/probe-t02-host.sh",
                "experiments/e002/t02/publish-measured-evidence.py",
                "experiments/e002/t02/publish-preflight-evidence.py",
                "experiments/e002/t02/run-t02-external.sh",
                "experiments/e002/t02/run-t02-local-preflight.sh",
            }),
        )

    def test_t02_one_curl_process_issue_1254_allows_only_the_exact_owner_handoff_paths(self):
        files = [
            ".github/workflows/t02-end-to-end-ci-rehearsal.yml",
            ".github/workflows/t02-host-launcher.yml",
            ".github/workflows/t02-image.yml",
            "experiments/e002/t02/install-t02-host.sh",
            "experiments/e002/t02/run-t02-complete.sh",
            "experiments/e002/t02/run-t02-measured.sh",
            "experiments/e002/t02/failure_assertions.py",
            "experiments/e002/t02/probe-t02-host.sh",
            "experiments/e002/t02/publish-measured-evidence.py",
            "experiments/e002/t02/publish-preflight-evidence.py",
            "experiments/e002/t02/run-t02-external.sh",
            "experiments/e002/t02/run-t02-local-preflight.sh",
            "experiments/e002/t02/test_no_checkout_host_launcher.py",
            "tests/test_t02_installer_release_order.py",
            "docs/T02_CONTROLLED_BENCHMARK.md",
        ]
        self.assert_passes(make_t02_process_context(files, issue_number=1254))
        self.assertEqual(
            gate.T02_ONE_CURL_IMPLEMENTATION_PATHS,
            gate.T02_PROCESS_IMPLEMENTATION_PATHS | frozenset({
                "experiments/e002/t02/install-t02-host.sh",
                "experiments/e002/t02/run-t02-complete.sh",
                "experiments/e002/t02/run-t02-measured.sh",
                "experiments/e002/t02/failure_assertions.py",
            }),
        )

    def test_other_process_issues_cannot_use_one_curl_t02_paths(self):
        files = [
            ".github/workflows/ci.yml",
            "experiments/e002/t02/install-t02-host.sh",
            "experiments/e002/t02/run-t02-complete.sh",
            "tests/test_gate.py",
        ]
        self.assert_fails(
            make_t02_process_context(files, issue_number=1166),
            "Process PR may not change",
        )

    def test_t02_process_issue_does_not_allow_other_research_paths(self):
        files = [
            ".github/workflows/t02-end-to-end-ci-rehearsal.yml",
            "experiments/e002/t02/probe-t02-host.sh",
            "experiments/e002/t02/unlisted-research-artifact.md",
            "tests/test_t02.py",
        ]
        self.assert_fails(make_t02_process_context(files), "Process PR may not change")

    def test_other_process_issues_cannot_use_t02_script_exception(self):
        files = [
            ".github/workflows/ci.yml",
            "experiments/e002/t02/probe-t02-host.sh",
            "tests/test_gate.py",
        ]
        self.assert_fails(
            make_t02_process_context(files, issue_number=1166),
            "Process PR may not change",
        )

    def test_owner_authorized_issue_1101_can_retire_project_control_state(self):
        paths = [
            "project-control/STATE.json",
            "research/registry/preregistrations.json",
            "research/archive/project-control-2026-12-26/TASKS.json",
            "project_control.py",
            "scripts/test_project_control.py",
            "research/M3_PREFLIGHT.md",
            "experiments/e007/verify_model_lock_v2.py",
            "acceptance/T19.sh",
            "scripts/task_gate.py",
            "tests/test_task_gate.py",
            ".github/workflows/ci.yml",
            "AGENTS.md",
            "docs/V1_PLAN.md",
        ]
        context = make_process_context(paths)
        context["body"] = "Process issue: #1101"
        context["process_issue"]["number"] = 1101
        context["owner_authorized_governance"] = True
        self.assertEqual(gate.evaluate(context), [])

        context["owner_authorized_governance"] = False
        self.assertTrue(any("frozen legacy state" in item for item in gate.evaluate(context)))

        context["owner_authorized_governance"] = True
        context["files"] = paths + ["DECISIONS.json"]
        self.assertTrue(any("DECISIONS.json is frozen" in item for item in gate.evaluate(context)))

    def test_owner_authorized_t29_governance_pin_is_narrowly_allowed(self):
        self.assert_passes(
            make_context(
                [
                    "research/registry/preregistrations.json",
                    "research/registry/decision-events.jsonl",
                ],
                kind="process",
                body="Task: T29",
                owner_authorized_governance=True,
                acceptance_exists=False,
            )
        )

    def test_governance_pin_requires_exact_owner_authorization(self):
        context = make_context(
            [
                "research/registry/preregistrations.json",
                "research/registry/decision-events.jsonl",
            ],
            kind="process",
            body="Task: T29",
            owner_authorized_governance=False,
            acceptance_exists=False,
        )
        self.assert_fails(context, "frozen")

    def test_governance_pin_exception_rejects_extra_paths_and_other_tasks(self):
        paths = [
            "research/registry/preregistrations.json",
            "research/registry/decision-events.jsonl",
            ".github/workflows/task-gate.yml",
            "research/archive/project-control-2026-12-26/HANDOFF.md",
        ]
        context = make_context(
            paths,
            kind="process",
            body="Task: T29",
            owner_authorized_governance=True,
            acceptance_exists=False,
        )
        self.assert_fails(context, "frozen")
        other_task = make_context(
            paths[:2],
            kind="process",
            body="Task: T30",
            owner_authorized_governance=True,
            acceptance_exists=False,
        )
        self.assert_fails(other_task, "frozen")


    def test_owner_authorization_event_is_bound_to_exact_head_and_repo_owner(self):
        head = "a" * 40
        event = {
            "repository": {"owner": {"login": "mojtaba-arvin"}},
            "pull_request": {
                "user": {"login": "mojtaba-arvin"},
                "head": {"sha": head},
                "body": f"Task: T29\n\nGovernance authorization: {head}",
            },
        }
        with tempfile.TemporaryDirectory() as temporary:
            event_path = Path(temporary) / "event.json"
            with patch.dict(os.environ, {"GITHUB_EVENT_PATH": str(event_path)}):
                event_path.write_text(json.dumps(event), encoding="utf-8")
                self.assertTrue(gate.owner_authorized_governance_from_event())

                stale = copy.deepcopy(event)
                stale["pull_request"]["body"] = "Task: T29\n\nGovernance authorization: " + "b" * 40
                event_path.write_text(json.dumps(stale), encoding="utf-8")
                self.assertFalse(gate.owner_authorized_governance_from_event())

                non_owner = copy.deepcopy(event)
                non_owner["pull_request"]["user"]["login"] = "contributor"
                event_path.write_text(json.dumps(non_owner), encoding="utf-8")
                self.assertFalse(gate.owner_authorized_governance_from_event())

    def test_owner_authorization_event_fails_closed_when_missing_or_malformed(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(gate.owner_authorized_governance_from_event())
        with tempfile.TemporaryDirectory() as temporary:
            event_path = Path(temporary) / "event.json"
            event_path.write_text("{", encoding="utf-8")
            with patch.dict(os.environ, {"GITHUB_EVENT_PATH": str(event_path)}):
                self.assertFalse(gate.owner_authorized_governance_from_event())

    def test_t30_governance_policy_allowlist_is_exact(self):
        self.assertEqual(
            gate.GOVERNANCE_POLICY_PATHS,
            frozenset({
                "research/archive/project-control-2026-12-26/OWNER_ACTIONS.md",
                "research/archive/project-control-2026-12-26/POLICY.json",
                "research/archive/project-control-2026-12-26/ROADMAP.json",
                "research/archive/project-control-2026-12-26/PROGRESS.json",
                "research/archive/project-control-2026-12-26/TASKS.json",
                "research/archive/project-control-2026-12-26/BLOCKERS.json",
                "research/archive/project-control-2026-12-26/README.md",
                "research/archive/project-control-2026-12-26/HANDOFF.md",
            }),
        )

    def test_owner_authorized_t30_policy_update_is_narrowly_allowed(self):
        paths = [
            ".github/workflows/ci.yml",
            "scripts/task_gate.py",
            "scripts/test_task_gate.py",
            "AGENTS.md",
            "docs/governance/evidence-gated-pr-merge.md",
            "research/archive/project-control-2026-12-26/OWNER_ACTIONS.md",
            "research/archive/project-control-2026-12-26/POLICY.json",
            "research/archive/project-control-2026-12-26/ROADMAP.json",
            "research/archive/project-control-2026-12-26/PROGRESS.json",
            "research/archive/project-control-2026-12-26/TASKS.json",
            "research/archive/project-control-2026-12-26/BLOCKERS.json",
            "research/archive/project-control-2026-12-26/README.md",
            "research/archive/project-control-2026-12-26/HANDOFF.md",
        ]
        self.assert_passes(
            make_context(
                paths,
                kind="process",
                body="Task: T30\nGovernance authorization: #308",
                owner_authorized_policy_change=True,
                acceptance_exists=False,
            )
        )

    def test_t30_policy_update_requires_owner_authorization_and_exact_paths(self):
        paths = [
            ".github/workflows/ci.yml",
            "scripts/task_gate.py",
            "scripts/test_task_gate.py",
            "research/archive/project-control-2026-12-26/POLICY.json",
        ]
        unauthorized = make_context(
            paths,
            kind="process",
            body="Task: T30\nGovernance authorization: #308",
            owner_authorized_policy_change=False,
            acceptance_exists=False,
        )
        self.assert_fails(unauthorized, "frozen")
        extra_state = make_context(
            paths + ["research/archive/project-control-2026-12-26/STATE.json"],
            kind="process",
            body="Task: T30\nGovernance authorization: #308",
            owner_authorized_policy_change=True,
            acceptance_exists=False,
        )
        self.assert_fails(extra_state, "frozen")

    def test_policy_change_authorization_is_owner_and_issue_bound(self):
        event = {
            "repository": {"owner": {"login": "mojtaba-arvin"}},
            "pull_request": {
                "user": {"login": "mojtaba-arvin"},
                "body": "Task: T30\nGovernance authorization: #308",
            },
        }
        with tempfile.TemporaryDirectory() as temporary:
            event_path = Path(temporary) / "event.json"
            with patch.dict(os.environ, {"GITHUB_EVENT_PATH": str(event_path)}):
                event_path.write_text(json.dumps(event), encoding="utf-8")
                self.assertTrue(gate.owner_authorized_policy_change_from_event())
                stale = copy.deepcopy(event)
                stale["pull_request"]["body"] = "Task: T30\nGovernance authorization: #309"
                event_path.write_text(json.dumps(stale), encoding="utf-8")
                self.assertFalse(gate.owner_authorized_policy_change_from_event())
                non_owner = copy.deepcopy(event)
                non_owner["pull_request"]["user"]["login"] = "contributor"
                event_path.write_text(json.dumps(non_owner), encoding="utf-8")
                self.assertFalse(gate.owner_authorized_policy_change_from_event())

    def test_repository_owner_authorization_requires_owner_authorship(self):
        event = {
            "repository": {"owner": {"login": "mojtaba-arvin"}},
            "pull_request": {"user": {"login": "mojtaba-arvin"}, "body": "Process issue: #572"},
        }
        with tempfile.TemporaryDirectory() as temporary:
            event_path = Path(temporary) / "event.json"
            with patch.dict(os.environ, {"GITHUB_EVENT_PATH": str(event_path)}):
                event_path.write_text(json.dumps(event), encoding="utf-8")
                self.assertTrue(gate.repository_owner_is_pr_author_from_event())
                non_owner = copy.deepcopy(event)
                non_owner["pull_request"]["user"]["login"] = "contributor"
                event_path.write_text(json.dumps(non_owner), encoding="utf-8")
                self.assertFalse(gate.repository_owner_is_pr_author_from_event())
                missing_owner = copy.deepcopy(event)
                missing_owner["repository"].pop("owner")
                event_path.write_text(json.dumps(missing_owner), encoding="utf-8")
                self.assertFalse(gate.repository_owner_is_pr_author_from_event())

    def test_acceptance_pr_must_be_separate(self):
        self.assert_passes(make_context(["acceptance/T07.sh"], acceptance_exists=False))
        self.assert_fails(make_context(["acceptance/T07.sh", "src/a.py"]), "only touch acceptance/T07")
        self.assert_fails(make_context(["acceptance/T08.sh"]), "only touch acceptance/T07")

    def test_implementation_needs_acceptance_first(self):
        self.assert_fails(make_context(["src/a.py"], acceptance_exists=False), "merged to the base branch first")

    def test_process_kind_exempt_from_acceptance(self):
        self.assert_passes(make_context([".github/workflows/x.yml", "scripts/task_gate.py"], kind="process", acceptance_exists=False))

    def test_process_rules_only_exception_is_exact(self):
        self.assert_passes(
            make_context(["docs/V1_PLAN.md"], kind="process", acceptance_exists=False)
        )
        self.assert_fails(
            make_context(
                ["docs/V1_PLAN.md", "README.md"],
                kind="process",
                acceptance_exists=False,
            ),
            "must change at least one",
        )

    def test_process_kind_cannot_touch_product(self):
        self.assert_fails(make_context([".github/workflows/x.yml", "src/a.py"], kind="process"), "may not change")

    def test_owner_only_main_branch_migration_can_update_t19_acceptance(self):
        self.assert_passes(make_main_branch_migration_context([
            "acceptance/T19.sh",
            ".github/workflows/task-gate.yml",
            "scripts/test_task_gate.py",
        ]))

    def test_non_owner_cannot_update_t19_acceptance_for_migration(self):
        self.assert_fails(make_main_branch_migration_context([
            "acceptance/T19.sh",
            ".github/workflows/task-gate.yml",
            "scripts/test_task_gate.py",
        ], owner=False), "Process PR may not change")

    def test_t19_exception_is_limited_to_issues_572_and_931_and_exact_path(self):
        self.assert_fails(make_main_branch_migration_context([
            "acceptance/T20.sh",
            ".github/workflows/task-gate.yml",
            "scripts/test_task_gate.py",
        ]), "Process PR may not change")
        self.assert_fails(make_main_branch_migration_context([
            "acceptance/T19.sh",
            ".github/workflows/task-gate.yml",
            "scripts/test_task_gate.py",
        ], issue_number=573), "Process PR may not change")

    def test_t19_exception_does_not_replace_required_ci_and_test_files(self):
        self.assert_fails(make_main_branch_migration_context([
            "acceptance/T19.sh",
            "README.md",
        ]), "must include at least one CI or test file")

    def test_bootstrap_pending_actions_schema_is_ci_control_artifact(self):
        self.assertEqual(gate.classify("schemas/pending-actions-v2.schema.json"), "ci")
        self.assertEqual(gate.classify("schemas/unrelated.json"), "product")

    def test_process_pr_may_update_bootstrap_pending_actions_schema(self):
        self.assert_passes(
            make_process_context([
                "schemas/pending-actions-v2.schema.json",
                ".github/workflows/pending-actions.yml",
            ])
        )

    def test_blocked_closed_deps_budget(self):
        self.assert_fails(make_context(["src/a.py"], state="closed"), "not open")
        self.assert_fails(make_context(["src/a.py"], labels=["v1", "kind:code", "blocked"]), "blocked")
        self.assert_fails(make_context(["src/a.py"], deps_closed=False), "Dependencies")
        self.assert_fails(make_context(["src/a.py"], attempts=3), "budget")

    def test_exactly_one_kind(self):
        self.assert_fails(make_context(["src/a.py"], labels=["v1"]), "exactly one label")
        self.assert_fails(make_context(["src/a.py"], labels=["v1", "kind:code", "kind:docs"]), "exactly one label")

    def test_legacy_pause_context_is_ignored_for_all_task_kinds(self):
        self.assert_passes(make_context(["src/a.py", "tests/test_a.py"], paused=True))
        self.assert_passes(make_research_context([
            "experiments/e007/implementation.py",
            "experiments/e007/test_implementation.py",
        ], paused=True))
        self.assert_passes(make_code_issue_context(
            ["src/runtime.py", "tests/test_runtime.py"], paused=True
        ))

    def test_docs_kind_allows_docs_only(self):
        self.assert_passes(make_context(["docs/prd.md"], kind="docs"))
        self.assert_fails(make_context(["docs/prd.md", "src/a.py"], kind="docs"), "may not change")

    def test_empty_pr(self):
        self.assert_fails(make_context([]), "no files")


    def test_valid_research_issue_pr(self):
        self.assert_passes(make_research_context([
            "experiments/e007/m3_alt_model_cohort.py",
            "experiments/e007/test_m3_alt_model_cohort.py",
            ".github/workflows/m3-007-alternative-models.yml",
            "research/M3_007_ALTERNATIVE_COHORT.md",
        ]))

    def test_research_issue_requires_exact_reference_and_resolved_issue(self):
        self.assert_fails(
            {"files": ["research/a.md"], "body": "Research issue: #290", "research_issue": None},
            "could not be resolved",
        )
        self.assert_fails(
            make_research_context(["research/a.md"], body="Research issue: #0"),
            "positive issue number",
        )

    def test_research_issue_must_be_open_research_and_unblocked(self):
        context = make_research_context(["research/a.md"])
        context["research_issue"]["state"] = "closed"
        self.assert_fails(context, "not open")
        context = make_research_context(["research/a.md"])
        context["research_issue"]["labels"] = ["kind:docs"]
        self.assert_fails(context, "kind:research")
        context = make_research_context(["research/a.md"])
        context["research_issue"]["labels"] = ["kind:research", "blocked"]
        self.assert_fails(context, "labeled blocked")

    def test_native_source_and_script_test_paths_satisfy_research_test_requirement(self):
        for path in (
            "experiments/e002/go/storage/conformance_test.go",
            "experiments/e002/rust/src/storage.rs",
            "scripts/test_task_gate.py",
            "experiments/e002/beam/lib/agent_native_e002_beam/server.ex",
        ):
            with self.subTest(path=path):
                self.assert_passes(make_research_context(["research/a.md", path]))

    def test_research_issue_requires_goal_and_acceptance_sections(self):
        context = make_research_context(["research/a.md"])
        context["research_issue"]["has_acceptance"] = False
        self.assert_fails(context, "Goal and Acceptance")

    def test_research_issue_file_allowlist_and_evidence_requirements(self):
        self.assert_fails(make_research_context(["src/agent_native/runtime.py"]), "may not change")
        self.assert_fails(make_research_context(["research/a.md"]), "test file")
        self.assert_fails(
            make_research_context(["experiments/a.py", "research/archive/project-control-2026-12-26/HANDOFF.md"]),
            "frozen legacy state",
        )

    def test_t16_acceptance_followup_exception_is_issue_and_path_scoped(self):
        context = make_research_context([
            "acceptance/T16.sh",
            "experiments/e002/t16/release_discovery.py",
            "experiments/e002/t16/tests/test_release_discovery.py",
        ])
        context["body"] = "Research issue: #324"
        context["research_issue"]["number"] = 324
        self.assert_passes(context)

        wrong_issue = copy.deepcopy(context)
        wrong_issue["body"] = "Research issue: #325"
        wrong_issue["research_issue"]["number"] = 325
        self.assert_fails(wrong_issue, "may not change: acceptance/T16.sh")

        for wrong_path in (
            "acceptance/T17.sh",
            "acceptance/T16.sh.md",
            "acceptance/nested/T16.sh",
            "acceptance/T16.sh.extra",
        ):
            with self.subTest(path=wrong_path):
                wrong = copy.deepcopy(context)
                wrong["files"][0] = wrong_path
                self.assert_fails(wrong, f"may not change: {wrong_path}")

        extra_acceptance_path = copy.deepcopy(context)
        extra_acceptance_path["files"].append("acceptance/T17.sh")
        self.assert_fails(extra_acceptance_path, "may not change: acceptance/T17.sh")

    def test_legacy_pause_context_does_not_block_research_issue_prs(self):
        self.assert_passes(make_research_context([
            "experiments/e007/implementation.py",
            "experiments/e007/test_implementation.py",
        ], paused=True))

    def test_v1_task_path_still_takes_precedence_and_requires_task_issue(self):
        context = make_context(["src/a.py"], body="Task: T07\nResearch issue: #290")
        self.assert_passes(context)

    def test_classify(self):
        self.assertEqual(gate.classify("scripts/test_x.py"), "test")
        self.assertEqual(gate.classify("tests/a.py"), "test")
        self.assertEqual(gate.classify("src/a/test_b.py"), "test")
        self.assertEqual(gate.classify("services/x/service.an"), "product")
        self.assertEqual(gate.classify("experiments/e1/x.py"), "research")
        self.assertEqual(gate.classify("DECISIONS.json"), "state")
        self.assertEqual(gate.classify("README.md"), "docs")
        self.assertEqual(gate.classify("Makefile"), "ci")


    def test_bootstrap_adoption_control_artifacts_are_process_ci(self):
        paths = [
            ".codex/hooks.json",
            "bootstrap-manifest.json",
            "bootstrap-manifest.schema.json",
            "policies/engineering-baseline/v1/engineering-policy.json",
            "policies/engineering-baseline/v1/engineering-policy.schema.json",
            "schemas/adoption-execution-v1.schema.json",
            ".agents/skills/issue-naming/scripts/check_issue_title.py",
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(gate.classify(path), "ci")
        self.assert_passes(make_process_context(paths + [
            ".github/workflows/agent-task.yml",
            "scripts/task_gate.py",
            "docs/architecture/bootstrap-adoption-architecture.md",
        ]))

    def test_bootstrap_adoption_classification_does_not_expand_to_unrelated_artifacts(self):
        self.assertEqual(gate.classify("schemas/unrelated.schema.json"), "product")
        self.assertEqual(gate.classify("unrelated-manifest.json"), "other")
        self.assertEqual(gate.classify(".codex/other.json"), "other")
        self.assertEqual(gate.classify(".agents/skills/other/scripts/check.py"), "other")
        self.assert_fails(make_process_context([
            "schemas/unrelated.schema.json",
            "scripts/test_task_gate.py",
        ]), "Process PR may not change")

    def test_valid_process_issue_pr(self):
        self.assert_passes(make_process_context([
            ".github/workflows/task-gate.yml",
            "scripts/task_gate.py",
            "scripts/test_task_gate.py",
            "Makefile",
        ]))

    def test_owner_authorized_process_governance_pin_is_narrowly_allowed(self):
        paths = sorted(gate.GOVERNANCE_PIN_PATHS)
        self.assert_passes(
            make_process_context(paths, owner_authorized_governance=True)
        )

    def test_process_governance_pin_requires_exact_owner_authorization_and_scope(self):
        paths = sorted(gate.GOVERNANCE_PIN_PATHS)
        unauthorized = make_process_context(
            paths, owner_authorized_governance=False
        )
        self.assert_fails(unauthorized, "frozen")

        extra_state_path = make_process_context(
            paths + ["research/archive/project-control-2026-12-26/HANDOFF.md"],
            owner_authorized_governance=True,
        )
        self.assert_fails(extra_state_path, "frozen")

        mixed_path = make_process_context(
            paths + ["scripts/task_gate.py"],
            owner_authorized_governance=True,
        )
        self.assert_fails(mixed_path, "frozen")

    def test_process_issue_rejects_closed_blocked_or_wrong_kind(self):
        for changes, needle in (
            ({"process_issue": {"number": 667, "state": "closed", "labels": ["kind:process"], "has_goal": True, "has_acceptance": True}}, "not open"),
            ({"process_issue": {"number": 667, "state": "open", "labels": ["kind:docs"], "has_goal": True, "has_acceptance": True}}, "kind:process"),
            ({"process_issue": {"number": 667, "state": "open", "labels": ["kind:process", "blocked"], "has_goal": True, "has_acceptance": True}}, "blocked"),
        ):
            context = make_process_context(["scripts/task_gate.py", "scripts/test_task_gate.py"], **changes)
            self.assert_fails(context, needle)

    def test_process_issue_requires_goal_acceptance_and_process_paths(self):
        context = make_process_context(
            ["scripts/task_gate.py", "scripts/test_task_gate.py"],
            process_issue={"number": 667, "state": "open", "labels": ["kind:process"], "has_goal": False, "has_acceptance": True},
        )
        self.assert_fails(context, "Goal and Acceptance")
        self.assert_fails(
            make_process_context(["src/runtime.py", "tests/test_runtime.py"]),
            "Process PR may not change",
        )

    def test_process_issue_931_allows_only_owner_authorized_t36_acceptance_repair(self):
        files = ["acceptance/T36.sh", "scripts/task_gate.py", "scripts/test_task_gate.py"]
        context = make_process_context(files)
        context["process_issue"]["number"] = 931
        context["body"] = "Process issue: #931"
        context["repository_owner_is_pr_author"] = True
        self.assert_passes(context)

        non_owner = copy.deepcopy(context)
        non_owner["repository_owner_is_pr_author"] = False
        self.assert_fails(non_owner, "Process PR may not change: acceptance/T36.sh")

        other_issue = copy.deepcopy(context)
        other_issue["process_issue"]["number"] = 572
        other_issue["body"] = "Process issue: #572"
        self.assert_fails(other_issue, "Process PR may not change: acceptance/T36.sh")

        extra_acceptance = make_process_context(
            files + ["acceptance/T37.sh"],
            body="Process issue: #931",
            process_issue={
                "number": 931,
                "state": "open",
                "labels": ["kind:process"],
                "has_goal": True,
                "has_acceptance": True,
            },
            repository_owner_is_pr_author=True,
        )
        self.assert_fails(extra_acceptance, "acceptance/T37.sh")


    def test_process_issue_931_allows_only_owner_authorized_t19_acceptance_repair(self):
        files = ["acceptance/T19.sh", "scripts/task_gate.py", "scripts/test_task_gate.py"]
        context = make_process_context(files)
        context["process_issue"]["number"] = 931
        context["body"] = "Process issue: #931"
        context["repository_owner_is_pr_author"] = True
        self.assert_passes(context)

        non_owner = copy.deepcopy(context)
        non_owner["repository_owner_is_pr_author"] = False
        self.assert_fails(non_owner, "Process PR may not change: acceptance/T19.sh")

        other_issue = copy.deepcopy(context)
        other_issue["process_issue"]["number"] = 573
        other_issue["body"] = "Process issue: #573"
        self.assert_fails(other_issue, "Process PR may not change: acceptance/T19.sh")

        extra_acceptance = make_process_context(
            files + ["acceptance/T20.sh"],
            body="Process issue: #931",
            process_issue={
                "number": 931,
                "state": "open",
                "labels": ["kind:process"],
                "has_goal": True,
                "has_acceptance": True,
            },
            repository_owner_is_pr_author=True,
        )
        self.assert_fails(extra_acceptance, "acceptance/T20.sh")

    def test_process_issue_is_not_special_cased_by_retired_pause(self):
        self.assert_passes(make_process_context(
            ["scripts/task_gate.py", "scripts/test_task_gate.py"],
            paused=True,
        ))

    def test_valid_code_issue_pr(self):
        self.assert_passes(make_code_issue_context([
            "src/agent_native/runtime.py",
            "tests/test_runtime.py",
        ]))

    def test_code_issue_rejects_closed_blocked_or_wrong_kind(self):
        for changes, needle in (
            ({"code_issue": {"number": 665, "state": "closed", "labels": ["kind:code"], "has_scope": True, "has_acceptance": True}}, "not open"),
            ({"code_issue": {"number": 665, "state": "open", "labels": ["kind:docs"], "has_scope": True, "has_acceptance": True}}, "kind:code"),
            ({"code_issue": {"number": 665, "state": "open", "labels": ["kind:code", "blocked"], "has_scope": True, "has_acceptance": True}}, "blocked"),
        ):
            context = make_code_issue_context(["src/runtime.py", "tests/test_runtime.py"], **changes)
            self.assert_fails(context, needle)

    def test_code_issue_can_update_contract_research_files_with_product_and_test(self):
        self.assert_passes(make_code_issue_context([
            "experiments/e002/worker-observability-contract.json",
            "experiments/e002/worker-observability-contract.md",
            "research/e002-worker-observability-contract.md",
            "src/agent_native/runtime.py",
            "tests/test_runtime.py",
        ]))

    def test_code_issue_classifies_e002_runtime_sources_as_product(self):
        self.assert_passes(make_code_issue_context([
            "experiments/e002/go/worker_observability.go",
            "experiments/e002/go/worker_observability_test.go",
            "experiments/e002/rust/src/job_execution.rs",
            "experiments/e002/rust/src/worker_observability.rs",
            "experiments/e002/test_worker_observability_contract.py",
            "experiments/e002/worker-observability-contract.json",
            "experiments/e002/worker-observability-contract.md",
            "research/e002-worker-observability-contract.md",
        ]))

    def test_code_issue_classifies_only_t02_external_launcher_as_product(self):
        self.assert_passes(make_code_issue_context([
            "experiments/e002/t02/run-t02-external.sh",
            "tests/test_t02_protected_postgres_lifecycle.py",
        ]))
        self.assert_fails(
            make_code_issue_context(["experiments/e002/t02/run-t02-external.sh"]),
            "both product and test",
        )
        self.assertEqual(gate.classify("experiments/e002/t02/run-t02-external.sh"), "research")
        self.assert_fails(
            make_code_issue_context([
                "experiments/e002/t02/another-tool.sh",
                "tests/test_t02_protected_postgres_lifecycle.py",
            ]),
            "both product and test",
        )

    def test_code_issue_requires_scope_acceptance_product_and_test(self):
        context = make_code_issue_context(
            ["src/runtime.py", "tests/test_runtime.py"],
            code_issue={"number": 665, "state": "open", "labels": ["kind:code"], "has_scope": False, "has_acceptance": True},
        )
        self.assert_fails(context, "Scope and Acceptance")
        self.assert_fails(
            make_code_issue_context(["tests/test_runtime.py"]),
            "both product and test",
        )

    def test_code_issue_cannot_modify_workflows_state_or_acceptance(self):
        for path in (".github/workflows/ci.yml", "research/archive/project-control-2026-12-26/PROGRESS.json", "acceptance/T07.sh", "scripts/task_acceptance.py"):
            with self.subTest(path=path):
                self.assert_fails(
                    make_code_issue_context(["src/runtime.py", "tests/test_runtime.py", path]),
                    "outside the code-issue skip scope",
                )

    def test_legacy_pause_context_does_not_block_code_or_process_issue(self):
        self.assert_passes(
            make_code_issue_context(["src/runtime.py", "tests/test_runtime.py"], paused=True)
        )
        self.assert_passes(
            make_process_context(["scripts/task_gate.py", "scripts/test_task_gate.py"], paused=True)
        )

    def test_multiple_issue_reference_modes_fail_closed(self):
        context = make_process_context(["scripts/task_gate.py", "scripts/test_task_gate.py"])
        context["body"] = "Process issue: #667\nIssue: #665"
        self.assert_fails(context, "exactly one supported reference line")


if __name__ == "__main__":
    unittest.main()
