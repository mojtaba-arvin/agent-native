#!/usr/bin/env python3
"""Task gate: mechanical rules every PR must satisfy before it can merge.

evaluate() is a pure function (unit tested). main() reads a JSON context file
passed via CLI argument, so it works without gh. The workflow gathers GitHub
data and writes that JSON.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

TASK_LINE = re.compile(r"^Task:[ \t]*(T\d{2})[ \t]*$", re.M)
RESEARCH_ISSUE_LINE = re.compile(r"^Research issue:[ \t]*#([1-9]\d*)[ \t]*$", re.M)
PROCESS_ISSUE_LINE = re.compile(r"^Process issue:[ \t]*#([1-9]\d*)[ \t]*$", re.M)
CODE_ISSUE_LINE = re.compile(r"^Issue:[ \t]*#([1-9]\d*)[ \t]*$", re.M)
DEPENDS_LINE = re.compile(r"^Depends:[ \t]*(.*)$", re.M)
BUDGET_LINE = re.compile(r"^Attempt budget:[ \t]*(\d+)[ \t]*$", re.M)
LEGACY_TASK_TITLE = re.compile(r"^\[(T\d{2})\](?:\s|$)")

PRODUCT_PREFIXES = (
    "src/", "services/", "schemas/", "runtime/", "crates/",
    "cmd/", "pkg/", "migrations/", "deploy/", "docker/",
)
KINDS = ("code", "docs", "decision", "research", "process")
DECISION_FILE = "DECISIONS.json"
GOVERNANCE_PIN_PATHS = frozenset({
    "research/registry/preregistrations.json",
    "research/registry/decision-events.jsonl",
})
BOOTSTRAP_ADOPTION_CONTROL_ARTIFACTS = frozenset({
    ".codex/hooks.json",
    "bootstrap-manifest.json",
    "bootstrap-manifest.schema.json",
    "policies/engineering-baseline/v1/engineering-policy.json",
    "policies/engineering-baseline/v1/engineering-policy.schema.json",
    "schemas/adoption-execution-v1.schema.json",
    "schemas/pending-actions-v2.schema.json",
    ".agents/skills/issue-naming/scripts/check_issue_title.py",
})

T02_PROCESS_IMPLEMENTATION_PATHS = frozenset({
    "experiments/e002/t02/probe-t02-host.sh",
    "experiments/e002/t02/publish-measured-evidence.py",
    "experiments/e002/t02/publish-preflight-evidence.py",
    "experiments/e002/t02/run-t02-external.sh",
    "experiments/e002/t02/run-t02-local-preflight.sh",
})

# Issue #1254 extends the same T02 process rehearsal to the one-curl
# installer/orchestrator and the host-side publisher import it requires.
# Keep this exact path exception issue-scoped; other process issues cannot
# reclassify arbitrary experiments/ files as CI.
T02_ONE_CURL_IMPLEMENTATION_PATHS = T02_PROCESS_IMPLEMENTATION_PATHS | frozenset({
    "experiments/e002/t02/install-t02-host.sh",
    "experiments/e002/t02/run-t02-complete.sh",
    "experiments/e002/t02/run-t02-measured.sh",
    "experiments/e002/t02/failure_assertions.py",
})

GOVERNANCE_POLICY_PATHS = frozenset({
    "research/archive/project-control-2026-12-26/OWNER_ACTIONS.md",
    "research/archive/project-control-2026-12-26/POLICY.json",
    "research/archive/project-control-2026-12-26/ROADMAP.json",
    "research/archive/project-control-2026-12-26/PROGRESS.json",
    "research/archive/project-control-2026-12-26/TASKS.json",
    "research/archive/project-control-2026-12-26/BLOCKERS.json",
    "research/archive/project-control-2026-12-26/README.md",
    "research/archive/project-control-2026-12-26/HANDOFF.md",
})

KIND_RULES: dict[str, tuple[set[str], set[str]]] = {
    "code": ({"product", "test", "docs", "other"}, {"product", "test"}),
    "research": ({"research", "test", "ci", "docs"}, {"research", "test"}),
    "docs": ({"docs"}, {"docs"}),
    "decision": ({"docs", "state"}, {"state"}),
    "process": ({"ci", "test", "docs"}, {"ci", "test"}),
}


def classify(path: str) -> str:
    if path.startswith("acceptance/"):
        return "acceptance"
    if path == DECISION_FILE:
        return "state"
    if path in {"project_control.py", "scripts/test_project_control.py"}:
        return "state"
    if path.startswith(("project-control/", "research/registry/", "research/archive/project-control-2026-12-26/")):
        return "state"
    if path in BOOTSTRAP_ADOPTION_CONTROL_ARTIFACTS:
        return "ci"
    name = path.rsplit("/", 1)[-1]
    if (
        path.startswith("tests/")
        or "/tests/" in path
        or (name.startswith("test_") and name.endswith(".py"))
        or name.endswith(("_test.go", "_test.py", "_test.rs"))
        or ("/go/" in path and name.endswith(".go"))
        or ("/rust/" in path and name.endswith(".rs"))
        or ("/beam/" in path and name.endswith((".ex", ".exs")))
    ):
        return "test"
    if path == "Makefile":
        return "ci"
    if path.startswith((".github/", "scripts/")):
        return "ci"
    if path.startswith(PRODUCT_PREFIXES):
        return "product"
    if path.startswith(("experiments/", "research/")):
        return "research"
    if path.startswith("docs/") or name.endswith(".md"):
        return "docs"
    return "other"



def owner_authorized_governance_from_event() -> bool:
    """Verify a repository-owner authorization bound to this exact PR head."""
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path:
        return False
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(event, dict):
        return False
    pull = event.get("pull_request")
    repository = event.get("repository")
    if not isinstance(pull, dict) or not isinstance(repository, dict):
        return False
    owner_record = repository.get("owner")
    author_record = pull.get("user")
    head_record = pull.get("head")
    if not all(isinstance(value, dict) for value in (owner_record, author_record, head_record)):
        return False
    owner = owner_record.get("login")
    author = author_record.get("login")
    head_sha = head_record.get("sha")
    body = pull.get("body")
    if (
        not isinstance(owner, str)
        or not owner
        or not isinstance(author, str)
        or author.lower() != owner.lower()
        or not isinstance(head_sha, str)
        or not re.fullmatch(r"[0-9a-f]{40}", head_sha)
        or not isinstance(body, str)
    ):
        return False
    expected_marker = f"Governance authorization: {head_sha}"
    return expected_marker in body.splitlines()



def repository_owner_is_pr_author_from_event() -> bool:
    """Return true only when the repository owner authored this exact PR event."""
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path:
        return False
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(event, dict):
        return False
    pull = event.get("pull_request")
    repository = event.get("repository")
    if not isinstance(pull, dict) or not isinstance(repository, dict):
        return False
    owner_record = repository.get("owner")
    author_record = pull.get("user")
    if not isinstance(owner_record, dict) or not isinstance(author_record, dict):
        return False
    owner = owner_record.get("login")
    author = author_record.get("login")
    return (
        isinstance(owner, str)
        and bool(owner)
        and isinstance(author, str)
        and author.casefold() == owner.casefold()
    )


def owner_authorized_policy_change_from_event() -> bool:
    """Verify the repository owner authorized the narrowly scoped T30 policy change."""
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path:
        return False
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(event, dict):
        return False
    pull = event.get("pull_request")
    repository = event.get("repository")
    if not isinstance(pull, dict) or not isinstance(repository, dict):
        return False
    owner_record = repository.get("owner")
    author_record = pull.get("user")
    if not isinstance(owner_record, dict) or not isinstance(author_record, dict):
        return False
    owner = owner_record.get("login")
    author = author_record.get("login")
    body = pull.get("body")
    if (
        not isinstance(owner, str)
        or not owner
        or not isinstance(author, str)
        or author.lower() != owner.lower()
        or not isinstance(body, str)
    ):
        return False
    task = TASK_LINE.search(body)
    return (
        task is not None
        and task.group(1) == "T30"
        and "Governance authorization: #308" in body.splitlines()
    )


def evaluate_research_issue(ctx: dict[str, Any], issue_number: int) -> list[str]:
    files: list[str] = list(ctx.get("files") or [])
    issue = ctx.get("research_issue")
    if not isinstance(issue, dict) or issue.get("number") != issue_number:
        return [f"Research issue #{issue_number} could not be resolved as a repository issue."]
    if not files:
        return ["PR changes no files."]
    labels = set(issue.get("labels") or [])
    violations: list[str] = []
    if issue.get("state") != "open":
        violations.append(f"Research issue #{issue_number} is not open.")
    kinds = {label for label in labels if label.startswith("kind:")}
    if kinds != {"kind:research"}:
        violations.append(f"Research issue #{issue_number} must have exactly one kind:research label.")
    if "blocked" in labels:
        violations.append(f"Research issue #{issue_number} is labeled blocked; replan instead of retrying.")
    if issue.get("has_goal") is not True or issue.get("has_acceptance") is not True:
        violations.append(f"Research issue #{issue_number} must contain Goal and Acceptance sections.")
    classes = {path: classify(path) for path in files}
    for path, file_class in classes.items():
        if file_class == "state":
            violations.append(f"{path} is frozen legacy state; do not edit status or progress files.")
    allowed, _ = KIND_RULES["research"]
    t16_acceptance_followup = issue_number == 324
    bad = sorted(
        path
        for path, file_class in classes.items()
        if file_class not in allowed
        and file_class != "state"
        and not (t16_acceptance_followup and path == "acceptance/T16.sh")
    )
    if bad:
        violations.append("Research PR may not change: " + ", ".join(bad))
    class_set = set(classes.values())
    if "research" not in class_set:
        violations.append("Research PR must include at least one research artifact.")
    if "test" not in class_set:
        violations.append("Research PR must include at least one test file.")
    return violations


def evaluate_process_issue(ctx: dict[str, Any], issue_number: int) -> list[str]:
    files: list[str] = list(ctx.get("files") or [])
    issue = ctx.get("process_issue")
    if not isinstance(issue, dict) or issue.get("number") != issue_number:
        return [f"Process issue #{issue_number} could not be resolved as a repository issue."]
    if not files:
        return ["PR changes no files."]
    labels = set(issue.get("labels") or [])
    violations: list[str] = []
    if issue.get("state") != "open":
        violations.append(f"Process issue #{issue_number} is not open.")
    kinds = {label for label in labels if label.startswith("kind:")}
    if kinds != {"kind:process"}:
        violations.append(f"Process issue #{issue_number} must have exactly one kind:process label.")
    if "blocked" in labels:
        violations.append(f"Process issue #{issue_number} is labeled blocked; replan instead of retrying.")
    if issue.get("has_goal") is not True or issue.get("has_acceptance") is not True:
        violations.append(f"Process issue #{issue_number} must contain Goal and Acceptance sections.")
    classes = {path: classify(path) for path in files}
    # Issue #1156 owns the original T02 CI rehearsal script set. Issue
    # #1254 extends that same process with the one-curl host installer and
    # complete orchestrator. Reclassify only the exact issue-specific
    # allowlists as CI; every other experiments/ path remains research.
    allowed_t02_process_paths = (
        T02_PROCESS_IMPLEMENTATION_PATHS if issue_number == 1156
        else T02_ONE_CURL_IMPLEMENTATION_PATHS if issue_number == 1254
        else frozenset()
    )
    for path in files:
        if path in allowed_t02_process_paths:
            classes[path] = "ci"
    # The repository owner may authorize only the exact immutable preregistration
    # pins for a process issue, with the PR-head-bound authorization marker.
    # This exception does not cover any other state file or additional path.
    owner_authorized_governance_pin = (
        ctx.get("owner_authorized_governance") is True
        and set(files) == GOVERNANCE_PIN_PATHS
    )
    # One-time, repository-owner-authorized retirement of the former
    # project-control state directory. The authorization is bound to this PR
    # head and cannot authorize unrelated state, product, or acceptance files.
    owner_authorized_project_control_retirement = (
        issue_number == 1101
        and ctx.get("owner_authorized_governance") is True
    )
    def is_project_control_retirement_state_path(path: str) -> bool:
        return (
            path.startswith((
                "project-control/",
                "research/registry/",
                "research/archive/project-control-2026-12-26/",
            ))
            or path in {"project_control.py", "scripts/test_project_control.py"}
        )
    # Issue #572 authorized the main-branch migration T19 update; issue #931
    # may make the same exact-path repair after the full-history metric change.
    owner_authorized_t19_acceptance = (
        issue_number in {572, 931}
        and ctx.get("repository_owner_is_pr_author") is True
        and "acceptance/T19.sh" in files
    )
    # Issue #931 may include only the T36 acceptance assertion repair when the
    # repository owner authors the PR; no other acceptance path is exempted.
    owner_authorized_t36_acceptance = (
        issue_number == 931
        and ctx.get("repository_owner_is_pr_author") is True
        and "acceptance/T36.sh" in files
    )
    for path, file_class in classes.items():
        if file_class == "state" and not (
            (owner_authorized_governance_pin and path in GOVERNANCE_PIN_PATHS)
            or (
                owner_authorized_project_control_retirement
                and is_project_control_retirement_state_path(path)
            )
        ):
            violations.append(f"{path} is frozen legacy state; do not edit status or progress files.")
    allowed, required = KIND_RULES["process"]
    bad = sorted(
        path for path, file_class in classes.items()
        if file_class not in allowed
        and file_class != "state"
        and not (owner_authorized_t19_acceptance and path == "acceptance/T19.sh")
        and not (owner_authorized_t36_acceptance and path == "acceptance/T36.sh")
        and not (
            owner_authorized_project_control_retirement
            and (
                (file_class == "research" and path.startswith(("research/", "experiments/e007/")))
                or (file_class == "acceptance" and path == "acceptance/T19.sh")
            )
        )
    )
    if bad:
        violations.append("Process PR may not change: " + ", ".join(bad))
    if not (set(classes.values()) & required) and not owner_authorized_governance_pin:
        violations.append("Process PR must include at least one CI or test file.")
    return violations


def evaluate_code_issue(ctx: dict[str, Any], issue_number: int) -> list[str]:
    files: list[str] = list(ctx.get("files") or [])
    issue = ctx.get("code_issue")
    if not isinstance(issue, dict) or issue.get("number") != issue_number:
        return [f"Code issue #{issue_number} could not be resolved as a repository issue."]
    if not files:
        return ["PR changes no files."]
    labels = set(issue.get("labels") or [])
    violations: list[str] = []
    if issue.get("state") != "open":
        violations.append(f"Code issue #{issue_number} is not open.")
    kinds = {label for label in labels if label.startswith("kind:")}
    if kinds != {"kind:code"}:
        violations.append(f"Code issue #{issue_number} must have exactly one kind:code label.")
    if "blocked" in labels:
        violations.append(f"Code issue #{issue_number} is labeled blocked; replan instead of retrying.")
    if issue.get("has_scope") is not True or issue.get("has_acceptance") is not True:
        violations.append(f"Code issue #{issue_number} must contain Scope and Acceptance sections.")
    classes = {path: classify(path) for path in files}
    # Experimental runtime source is product code for ordinary code-issue PRs.
    # Keep this contextual override local to code issues so research/process
    # issue path policies retain their existing classification.
    for path in files:
        name = path.rsplit("/", 1)[-1]
        if (
            path.startswith("experiments/e002/go/")
            and name.endswith(".go")
            and not name.endswith("_test.go")
        ):
            classes[path] = "product"
        elif (
            path.startswith("experiments/e002/rust/src/")
            and name.endswith(".rs")
            and not name.endswith("_test.rs")
        ):
            classes[path] = "product"
        elif path in {
            "experiments/e002/t02/run-t02-external.sh",
            "experiments/e002/t02/publish-measured-evidence.py",
        }:
            classes[path] = "product"
    for path, file_class in classes.items():
        if file_class in {"state", "acceptance", "ci"}:
            violations.append(f"{path} is outside the code-issue skip scope.")
    allowed, required = KIND_RULES["code"]
    # Contract artifacts under experiments/ and research/ may accompany a
    # code issue only when the PR also changes product and test files. This
    # exception is intentionally scoped to Issue: #N, not Task-kind:code.
    allowed = set(allowed) | {"research"}
    bad = sorted(path for path, file_class in classes.items() if file_class not in allowed)
    if bad:
        violations.append("Code PR may not change: " + ", ".join(bad))
    if not required.issubset(set(classes.values())):
        violations.append("Code PR must include both product and test files.")
    return violations



def issue_task_id(issue: dict[str, Any]) -> str | None:
    """Resolve canonical body Task ID, retaining legacy title compatibility."""
    body = issue.get("body") or ""
    title = issue.get("title") or ""
    task_lines = [line for line in body.splitlines() if line.startswith("Task:")]
    if len(task_lines) > 1:
        raise ValueError("issue has multiple Task: lines")
    body_id = None
    if task_lines:
        match = re.fullmatch(r"Task:[ \t]*(T\d{2})[ \t]*", task_lines[0])
        if not match:
            raise ValueError("issue has a malformed Task: line")
        body_id = match.group(1)
    legacy_match = LEGACY_TASK_TITLE.match(title)
    legacy_id = legacy_match.group(1) if legacy_match else None
    if body_id and legacy_id and body_id != legacy_id:
        raise ValueError("issue body Task ID conflicts with legacy title prefix")
    return body_id or legacy_id


def resolve_task_issue(issues: list[dict[str, Any]], task_id: str) -> dict[str, Any] | None:
    """Resolve exactly one v1 issue; ambiguous and malformed identities fail closed."""
    matches: list[dict[str, Any]] = []
    relevant_errors: list[str] = []
    for issue in issues:
        try:
            resolved_id = issue_task_id(issue)
        except ValueError as error:
            body = issue.get("body") or ""
            title = issue.get("title") or ""
            task_lines = [line for line in body.splitlines() if line.startswith("Task:")]
            if any(task_id in line for line in task_lines) or title.startswith(f"[{task_id}]"):
                relevant_errors.append(f"Issue #{issue.get('number', '?')}: {error}")
            continue
        if resolved_id == task_id:
            matches.append(issue)
    if relevant_errors:
        raise ValueError("; ".join(relevant_errors))
    if len(matches) > 1:
        numbers = sorted(str(item.get("number", "?")) for item in matches)
        raise ValueError(f"Task {task_id} is ambiguous across issues #{', #'.join(numbers)}")
    return matches[0] if matches else None


def build_task_context(ctx: dict[str, Any], task_id: str) -> dict[str, Any] | None:
    """Build gate context from repository v1 issues, not title-based lookup."""
    issues = ctx.get("issues")
    if not isinstance(issues, list):
        return ctx.get("task")
    issue = resolve_task_issue(issues, task_id)
    if issue is None:
        return None
    issue_body = issue.get("body") or ""
    dep_match = DEPENDS_LINE.search(issue_body)
    dependencies = re.findall(r"T\d{2}", dep_match.group(1)) if dep_match else []
    deps_closed = True
    for dependency in dependencies:
        if not re.fullmatch(r"T\d{2}", dependency):
            continue
        dependency_issue = resolve_task_issue(issues, dependency)
        if dependency_issue is None or dependency_issue.get("state") != "closed":
            deps_closed = False
    budget_match = BUDGET_LINE.search(issue_body)
    return {
        "state": issue.get("state"),
        "labels": issue.get("labels") or [],
        "deps_closed": deps_closed,
        "attempts": ctx.get("attempts", 0),
        "budget": int(budget_match.group(1)) if budget_match else 3,
    }

def evaluate(ctx: dict[str, Any]) -> list[str]:
    files: list[str] = list(ctx.get("files") or [])
    body = ctx.get("body") or ""
    reference_prefixes = ("Task:", "Research issue:", "Process issue:", "Issue:")
    reference_lines = [
        line for line in body.splitlines()
        if line.startswith(reference_prefixes)
    ]
    task_lines = [line for line in reference_lines if line.startswith("Task:")]
    if len(task_lines) > 1:
        return ["PR description must contain exactly one Task: line."]

    if task_lines:
        prefix, separator, raw_value = task_lines[0].partition(":")
        value = raw_value.strip()
        if not separator or len(value) != 3 or value[0] != "T" or not value[1:].isdigit():
            return ["PR Task: line is malformed; expected exactly 'Task: T07'."]
        tid = value
        try:
            task = build_task_context(ctx, tid)
        except ValueError as error:
            return [f"Task {tid} could not be resolved safely: {error}"]
        if not task:
            return [f"No unique v1 issue with Task: {tid} (or a legacy [{tid}] title) exists."]
        if not files:
            return ["PR changes no files."]

        violations: list[str] = []
        labels = set(task.get("labels") or [])
        kinds = [label[5:] for label in labels if label.startswith("kind:")]
        kind = kinds[0] if len(kinds) == 1 and kinds[0] in KINDS else None
        if kind is None:
            violations.append(f"Issue [{tid}] needs exactly one label kind:{'|'.join(KINDS)}.")
        if task.get("state") != "open":
            violations.append(f"Issue [{tid}] is not open.")
        if "blocked" in labels:
            violations.append(f"Issue [{tid}] is labeled blocked; replan instead of retrying.")
        if not task.get("deps_closed", False):
            violations.append(f"Dependencies of [{tid}] are not all closed.")
        if task.get("attempts", 0) >= task.get("budget", 3):
            violations.append(f"Attempt budget of [{tid}] is exhausted; mark it blocked and replan.")

        classes = {path: classify(path) for path in files}
        owner_authorized_governance_pin = (
            tid == "T29"
            and kind == "process"
            and ctx.get("owner_authorized_governance") is True
            and set(files) == GOVERNANCE_PIN_PATHS
        )
        policy_state_paths = {path for path, file_class in classes.items() if file_class == "state"}
        owner_authorized_governance_policy = (
            tid == "T30"
            and kind == "process"
            and ctx.get("owner_authorized_policy_change") is True
            and policy_state_paths.issubset(GOVERNANCE_POLICY_PATHS)
        )

        for path, file_class in classes.items():
            if file_class == "state" and not (
                (path == DECISION_FILE and kind == "decision")
                or (owner_authorized_governance_pin and path in GOVERNANCE_PIN_PATHS)
                or (owner_authorized_governance_policy and path in GOVERNANCE_POLICY_PATHS)
            ):
                violations.append(f"{path} is frozen legacy state; do not edit status or progress files.")

        if any(file_class == "acceptance" for file_class in classes.values()):
            stray = [path for path in files if not path.startswith(f"acceptance/{tid}")]
            if stray:
                violations.append(
                    f"An acceptance PR may only touch acceptance/{tid}*; also touches: "
                    + ", ".join(sorted(stray))
                )
            return violations

        if kind in KIND_RULES and kind != "process" and not ctx.get("acceptance_exists"):
            violations.append(f"acceptance/{tid}.sh must be merged to the base branch first, in its own PR.")

        if kind in KIND_RULES:
            allowed, required = KIND_RULES[kind]
            bad = sorted(path for path, file_class in classes.items() if file_class not in allowed and file_class != "state")
            if bad:
                violations.append(f"kind:{kind} may not change: " + ", ".join(bad))
            rules_only_process_pr = kind == "process" and files == ["docs/V1_PLAN.md"]
            if not (set(classes.values()) & required) and not rules_only_process_pr and not owner_authorized_governance_pin:
                violations.append(
                    f"kind:{kind} PR must change at least one of: "
                    + ", ".join(sorted(required)) + " files."
                )
        return violations

    if len(reference_lines) != 1:
        return [
            "PR description needs exactly one supported reference line: "
            "'Task: T07', 'Research issue: #292', 'Process issue: #667', or 'Issue: #665'."
        ]
    prefix, separator, raw_value = reference_lines[0].partition(":")
    value = raw_value.strip()
    if not separator or not value.startswith("#") or len(value) < 2 or value[1] == "0" or not value[1:].isdigit():
        return [f"{prefix} reference is malformed; expected a positive issue number such as '#292'."]
    issue_number = int(value[1:])
    if prefix == "Research issue":
        return evaluate_research_issue(ctx, issue_number)
    if prefix == "Process issue":
        return evaluate_process_issue(ctx, issue_number)
    return evaluate_code_issue(ctx, issue_number)

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--context", required=True, help="Path to JSON context file")
    args = parser.parse_args()
    with open(args.context, encoding="utf-8") as context_file:
        context = json.load(context_file)
    context["owner_authorized_governance"] = owner_authorized_governance_from_event()
    context["owner_authorized_policy_change"] = owner_authorized_policy_change_from_event()
    context["repository_owner_is_pr_author"] = repository_owner_is_pr_author_from_event()
    violations = evaluate(context)
    summary = "Task gate: PASS" if not violations else "Task gate: FAIL\n- " + "\n- ".join(violations)
    print(summary)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary_file:
            summary_file.write(summary + "\n")
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
