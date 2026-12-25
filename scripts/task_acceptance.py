#!/usr/bin/env python3
"""Classify and evaluate task-acceptance workflow runs.

An acceptance-only PR is a negative baseline test: its script must fail on the
current base. The required GitHub check succeeds only when that expected
failure is observed. Implementation PRs must run the same script successfully.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


T16_FOLLOWUP_ISSUE = 324
T16_FOLLOWUP_ACCEPTANCE_PATH = "acceptance/T16.sh"


def select_mode(context: dict[str, Any]) -> str:
    task_id = context.get("task_id")
    if task_id is None:
        code_issue = context.get("code_issue")
        if code_issue is not None:
            if not isinstance(code_issue, dict):
                raise ValueError("Code issue reference could not be resolved.")
            if code_issue.get("state") != "open":
                raise ValueError("Code issue must be open.")
            labels = set(code_issue.get("labels") or [])
            kinds = {label for label in labels if label.startswith("kind:")}
            if kinds != {"kind:code"} or "blocked" in labels:
                raise ValueError("Code issue must have exactly kind:code and must not be blocked.")
            if code_issue.get("has_scope") is not True or code_issue.get("has_acceptance") is not True:
                raise ValueError("Code issue must contain Scope and Acceptance sections.")
            paths = context.get("changed_paths") or []
            if not paths:
                raise ValueError("Code issue PR must change at least one file.")
            forbidden = [
                path for path in paths
                if (
                    path.startswith(("acceptance/", ".github/workflows/", "research/registry/", "research/archive/project-control-2026-12-26/"))
                    or path in {
                        "DECISIONS.json",
                        "scripts/task_acceptance.py",
                        "scripts/test_task_acceptance.py",
                    }
                )
            ]
            if forbidden:
                raise ValueError(
                    "Code issue PR may not change acceptance/workflow/frozen gate files: "
                    + ", ".join(sorted(forbidden))
                )
            return "skip-code"

        process_issue = context.get("process_issue")
        if process_issue is not None:
            if not isinstance(process_issue, dict):
                raise ValueError("Process issue reference could not be resolved.")
            if process_issue.get("state") != "open":
                raise ValueError("Process issue must be open.")
            labels = set(process_issue.get("labels") or [])
            kinds = {label for label in labels if label.startswith("kind:")}
            if kinds != {"kind:process"} or "blocked" in labels:
                raise ValueError("Process issue must have exactly kind:process and must not be blocked.")
            if process_issue.get("has_goal") is not True or process_issue.get("has_acceptance") is not True:
                raise ValueError("Process issue must contain Goal and Acceptance sections.")
            if process_issue.get("has_acceptance_script") is True:
                raise ValueError("Process issues with a task acceptance script must use Task: Txx.")
            return "skip-process"

        issue = context.get("research_issue")
        if not isinstance(issue, dict):
            raise ValueError("Research issue reference could not be resolved.")
        if issue.get("state") != "open":
            raise ValueError("Research issue must be open.")
        labels = set(issue.get("labels") or [])
        kinds = {label for label in labels if label.startswith("kind:")}
        if kinds != {"kind:research"} or "blocked" in labels:
            raise ValueError("Research issue must have exactly kind:research and must not be blocked.")
        if issue.get("has_goal") is not True or issue.get("has_acceptance") is not True:
            raise ValueError("Research issue must contain Goal and Acceptance sections.")
        paths = context.get("changed_paths") or []
        is_test = lambda path: (
            path.startswith("tests/")
            or "/tests/" in path
            or path.rsplit("/", 1)[-1].startswith("test_")
            or path.endswith(("_test.py", "_test.go", "_test.rs"))
            or ("/go/" in path and path.endswith(".go"))
            or ("/rust/" in path and path.endswith(".rs"))
            or ("/beam/" in path and path.endswith((".ex", ".exs")))
        )
        if not any(path.startswith(("experiments/", "research/")) for path in paths):
            raise ValueError("Research PR must include research artifacts.")
        if not any(is_test(path) for path in paths):
            raise ValueError("Research PR must include at least one test file.")

        t16_followup = issue.get("number") == T16_FOLLOWUP_ISSUE
        allowed = (".github/", "scripts/", "tests/", "experiments/", "research/", "docs/")
        bad = [
            path for path in paths
            if (
                path.startswith("acceptance/")
                and not (t16_followup and path == T16_FOLLOWUP_ACCEPTANCE_PATH)
            ) or (
                not path.startswith("acceptance/")
                and not path.startswith(allowed)
                and not path.endswith(".md")
            )
        ]
        if bad:
            raise ValueError("Research PR contains non-research paths: " + ", ".join(sorted(bad)))
        if any(path.startswith(("research/registry/", "research/archive/project-control-2026-12-26/")) or path == "DECISIONS.json" for path in paths):
            raise ValueError("Research PR may not modify frozen project state.")
        return "research-ci"
    if not isinstance(task_id, str) or len(task_id) != 3 or not task_id.startswith("T") or not task_id[1:].isdigit():
        raise ValueError("Task ID must have the form Txx.")

    labels = set(context.get("issue_labels") or [])
    paths = context.get("changed_paths") or []
    expected_script = f"acceptance/{task_id}.sh"
    has_acceptance = bool(context.get("has_acceptance"))

    if paths == [expected_script]:
        if not has_acceptance:
            raise ValueError(f"{expected_script} is changed but is not present at the PR head.")
        return "expect-failure"

    if "kind:process" in labels and not has_acceptance:
        return "skip-process"

    if not has_acceptance:
        raise ValueError(f"Missing {expected_script}; only workflow/gate-maintenance process PRs may omit acceptance.")

    return "normal"


def evaluate_exit_status(mode: str, exit_code: int) -> int:
    if mode == "expect-failure":
        if exit_code == 0:
            print("Acceptance PR failed its baseline test: the script unexpectedly passed before implementation.")
            return 1
        print(f"Expected baseline failure observed (acceptance script exit code {exit_code}).")
        return 0
    if mode == "skip-process":
        print("Acceptance script skipped: kind:process maintenance issue has no task acceptance script.")
        return 0
    if mode == "skip-code":
        print("Code issue validated; executable acceptance is enforced by repository CI.")
        return 0
    if mode in ("normal", "research-ci"):
        if exit_code == 0:
            print("Research CI acceptance passed." if mode == "research-ci" else "Implementation acceptance passed.")
        else:
            print(f"Acceptance failed (exit code {exit_code}).")
        return exit_code
    raise ValueError(f"Unknown acceptance mode: {mode}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context-file", type=Path)
    parser.add_argument("--mode", choices=("expect-failure", "skip-process", "skip-code", "normal", "research-ci"))
    parser.add_argument("--exit-code", type=int)
    args = parser.parse_args()

    if args.context_file is not None:
        if args.mode is not None or args.exit_code is not None:
            parser.error("--context-file cannot be combined with --mode or --exit-code")
        context = json.loads(args.context_file.read_text(encoding="utf-8"))
        print(select_mode(context))
        return 0

    if args.mode is None or args.exit_code is None:
        parser.error("provide --context-file or both --mode and --exit-code")
    return evaluate_exit_status(args.mode, args.exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
