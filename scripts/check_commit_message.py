#!/usr/bin/env python3
"""Validate Agent Native commit subjects and PR titles without third-party dependencies."""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from scripts.check_commit_identity import AUTO_LABEL, GATEWAY_LOGIN, approved_gateway_branch_update
except ModuleNotFoundError:
    try:
        from check_commit_identity import AUTO_LABEL, GATEWAY_LOGIN, approved_gateway_branch_update
    except ModuleNotFoundError:
        AUTO_LABEL = "allow-automation-commits"
        GATEWAY_LOGIN = "mojtaba-repository-automation[bot]"
        approved_gateway_branch_update = None

ALLOWED_TYPES = {
    "feat", "fix", "docs", "test", "refactor", "perf", "ci", "build",
    "chore", "style", "audit", "security", "research", "experiment", "pilot",
    "evidence", "benchmark", "trace", "metrics", "harden", "semantics",
    "dispatch", "decisions", "durability", "evaluation", "governance",
    "integrate", "reset", "merge", "revert",
}
HEADER = re.compile(
    r"^(?P<type>[a-z][a-z0-9-]*)"
    r"(?:\((?P<scope>[a-z0-9]+(?:-[a-z0-9]+)*)\))?"
    r"(?P<breaking>!)?: (?P<summary>\S.*)$"
)
GITHUB_MERGE_SUBJECT = re.compile(r"^Merge pull request #(?P<number>[1-9][0-9]*) from (?P<owner>[A-Za-z0-9_.-]+)/(?P<branch>[A-Za-z0-9._/-]+)$")
LEGACY_CUTOFF = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


def validate_message(message: str, *, label: str = "message") -> list[str]:
    if not isinstance(message, str) or not message:
        return [f"{label}: message is empty"]
    lines = message.splitlines()
    subject = lines[0] if lines else ""
    errors: list[str] = []
    if not subject:
        return [f"{label}: subject is empty"]
    if subject != subject.strip():
        errors.append(f"{label}: subject has leading or trailing whitespace")
    if len(subject) > 100:
        errors.append(f"{label}: subject exceeds 100 characters ({len(subject)})")
    match = HEADER.fullmatch(subject)
    if not match:
        errors.append(f"{label}: subject must match '<type>(<optional-scope>)!: <summary>'")
        return errors
    if match.group("type") not in ALLOWED_TYPES:
        errors.append(f"{label}: unsupported type {match.group('type')!r}")
    if subject.endswith("."):
        errors.append(f"{label}: subject must not end with a period")

    breaking_lines = [
        (index, line)
        for index, line in enumerate(lines[1:], start=1)
        if line.startswith("BREAKING CHANGE:")
    ]
    marked = bool(match.group("breaking"))
    if marked and len(breaking_lines) != 1:
        errors.append(f"{label}: a breaking marker requires exactly one BREAKING CHANGE footer")
    if not marked and breaking_lines:
        errors.append(f"{label}: BREAKING CHANGE footer requires the header ! marker")
    if marked and len(breaking_lines) == 1:
        index, line = breaking_lines[0]
        if index < 2 or lines[index - 1].strip():
            errors.append(f"{label}: BREAKING CHANGE footer must follow a blank line")
        if not line.partition(":")[2].strip():
            errors.append(f"{label}: BREAKING CHANGE footer must be non-empty")
    return errors


def _parse_timestamp(value: Any, label: str) -> tuple[datetime | None, str | None]:
    if not isinstance(value, str) or not value:
        return None, f"{label}: missing authored_at timestamp"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None, f"{label}: malformed authored_at timestamp"
    if parsed.tzinfo is None:
        return None, f"{label}: authored_at timestamp must include a timezone"
    return parsed.astimezone(timezone.utc), None


def _commit_fields(item: dict[str, Any]) -> tuple[Any, Any, dict[str, Any]]:
    commit = item.get("commit")
    if isinstance(commit, dict):
        author = commit.get("author") or {}
        return commit.get("message"), author.get("date"), item.get("author") or {}
    return (
        item.get("message"),
        item.get("authored_at"),
        {
            "login": item.get("author_login"),
            "type": item.get("author_type"),
        },
    )


def _verified_github_merge_commit(
    item: dict[str, Any],
    message: Any,
    evidence_by_sha: dict[str, list[dict[str, Any]]],
) -> bool:
    sha = item.get("sha")
    if not isinstance(sha, str):
        return False
    parents = item.get("parents")
    if not isinstance(parents, list) or len(parents) != 2:
        return False
    parent_shas = [parent.get("sha") for parent in parents if isinstance(parent, dict)]
    if len(parent_shas) != 2 or not all(
        isinstance(parent_sha, str) and re.fullmatch(r"[0-9a-f]{40}", parent_sha)
        for parent_sha in parent_shas
    ):
        return False
    subject = message.splitlines()[0] if isinstance(message, str) and message else ""
    match = GITHUB_MERGE_SUBJECT.fullmatch(subject)
    if not match:
        return False
    for evidence in evidence_by_sha.get(sha, []):
        head_repo = evidence.get("head_repo_full_name")
        head_ref = evidence.get("head_ref")
        head_sha = evidence.get("head_sha")
        if (
            evidence.get("merge_commit_sha") == sha
            and type(evidence.get("pull_number")) is int
            and evidence["pull_number"] == int(match.group("number"))
            and isinstance(evidence.get("merged_at"), str)
            and bool(evidence["merged_at"])
            and isinstance(head_repo, str)
            and head_repo.split("/", 1)[0].casefold() == match.group("owner").casefold()
            and head_ref == match.group("branch")
            and head_sha == parent_shas[1]
            and evidence.get("parent_shas") == parent_shas
        ):
            return True
    return False


def validate_payload(payload: dict[str, Any]) -> tuple[list[str], int, int]:
    errors: list[str] = []
    if not isinstance(payload, dict) or payload.get("complete") is not True:
        return ["payload: commit enumeration is not marked complete"], 0, 0
    title = payload.get("title")
    errors.extend(validate_message(title, label="PR title"))
    head_sha = payload.get("head_sha")
    commits = payload.get("commits")
    if not isinstance(head_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", head_sha):
        errors.append("payload: missing or malformed PR head SHA")
    if not isinstance(commits, list) or not commits:
        errors.append("payload: commit list is empty or malformed")
        return errors, 0, 0
    last_commit = commits[-1]
    if not isinstance(last_commit, dict) or last_commit.get("sha") != head_sha:
        errors.append("payload: final enumerated commit does not match the event PR head")

    gateway_commits = [
        item for item in commits
        if isinstance(item, dict)
        and (item.get("author") or {}).get("login") == GATEWAY_LOGIN
    ]
    pr_context = payload.get("pull_request")
    base_history_shas = set(payload.get("base_history_shas") or [])
    gateway_context_valid = True
    allow_auto = False
    if gateway_commits:
        if not isinstance(pr_context, dict):
            errors.append("payload: Gateway commit is missing pull-request provenance context")
            gateway_context_valid = False
        else:
            labels = pr_context.get("labels") or []
            allow_auto = any(
                isinstance(label, dict) and label.get("name") == AUTO_LABEL
                for label in labels
            )
            pr_head = pr_context.get("head") or {}
            if pr_head.get("sha") != head_sha:
                errors.append("payload: Gateway provenance head SHA does not match the event head")
                gateway_context_valid = False
        if payload.get("base_history_complete") is not True or not base_history_shas:
            errors.append("payload: Gateway base ancestry is incomplete")
            gateway_context_valid = False

    raw_merge_evidence = payload.get("merge_commit_evidence", [])
    if not isinstance(raw_merge_evidence, list):
        errors.append("payload: merge commit evidence is malformed")
        raw_merge_evidence = []
    merge_evidence_by_sha: dict[str, list[dict[str, Any]]] = {}
    for evidence in raw_merge_evidence:
        if isinstance(evidence, dict) and isinstance(evidence.get("commit_sha"), str):
            merge_evidence_by_sha.setdefault(evidence["commit_sha"], []).append(evidence)

    seen: set[str] = set()
    checked = legacy = 0
    for index, item in enumerate(commits):
        label = f"commit[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label}: malformed commit record")
            continue
        sha = item.get("sha")
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            errors.append(f"{label}: missing or malformed commit SHA")
            continue
        if sha in seen:
            errors.append(f"{label}: duplicate commit SHA {sha}")
            continue
        seen.add(sha)
        message, authored_at_value, author_account = _commit_fields(item)
        authored_at, timestamp_error = _parse_timestamp(authored_at_value, label)
        if timestamp_error:
            errors.append(timestamp_error)
            continue
        if authored_at < LEGACY_CUTOFF:
            legacy += 1
            continue
        checked += 1
        if _verified_github_merge_commit(item, message, merge_evidence_by_sha):
            continue
        if author_account.get("login") == GATEWAY_LOGIN:
            if (
                not gateway_context_valid
                or approved_gateway_branch_update is None
                or not approved_gateway_branch_update(
                    item, allow_auto, pr_context, commits, base_history_shas
                )
            ):
                errors.append(f"{sha[:12]}: Gateway branch-update commit has unverified provenance")
            continue
        errors.extend(validate_message(message, label=f"{sha[:12]}"))
    return errors, checked, legacy


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--message-file", type=Path)
    group.add_argument("--payload-file", type=Path)
    args = parser.parse_args()
    if args.message_file:
        message = args.message_file.read_text(encoding="utf-8")
        errors = validate_message(message)
        if errors:
            print("\n".join(f"ERROR: {error}" for error in errors))
            return 1
        print("PASS: commit message")
        return 0
    payload = json.loads(args.payload_file.read_text(encoding="utf-8"))
    errors, checked, legacy = validate_payload(payload)
    print(f"Checked PR title and {checked} post-cutoff commits; grandfathered {legacy} pre-cutoff commits.")
    if errors:
        print("\n".join(f"ERROR: {error}" for error in errors))
        return 1
    print("PASS: commit-message policy")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        print(f"ERROR: unable to read validation input: {error}", file=sys.stderr)
        raise SystemExit(2)
