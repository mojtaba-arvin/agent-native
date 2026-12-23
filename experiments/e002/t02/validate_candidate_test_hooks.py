#!/usr/bin/env python3
"""Prove T02 test instrumentation leaves accepted production candidates unchanged.

The accepted Go/Rust candidate revisions are immutable. This validator permits
only explicitly test-only crash hooks: a Go file guarded by the e002test build
tag, and Rust code guarded by cfg(test) / the opt-in e002test feature. It rejects
any other candidate-tree drift and compares normalized Rust production source
byte-for-byte with the accepted revision.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GO_HOOK = "experiments/e002/go/job_execution_crash_testhooks.go"
RUST_MANIFEST = "experiments/e002/rust/Cargo.toml"
RUST_SOURCE = "experiments/e002/rust/src/job_execution.rs"
ALLOWED = {GO_HOOK, RUST_MANIFEST, RUST_SOURCE}


def git_show(revision: str, path: str) -> str:
    result = subprocess.run(
        ["git", "show", f"{revision}:{path}"],
        cwd=ROOT,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return result.stdout


def git_changed_paths(base: str, head: str, scope: str) -> set[str]:
    result = subprocess.run(
        ["git", "diff", "--name-only", base, head, "--", scope],
        cwd=ROOT,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    return {line for line in result.stdout.splitlines() if line}


def remove_rust_crash_hook(source: str) -> str:
    marker = '#[cfg(test)]\nasync fn pause_after_page_for_process_crash_test() {'
    following = '\n#[cfg(test)]\nmod postgres_supervisor_tests'
    start = source.find(marker)
    if start < 0:
        raise ValueError("rust_test_crash_hook_missing")
    end = source.find(following, start)
    if end < 0:
        raise ValueError("rust_test_crash_hook_boundary_missing")
    return source[:start] + source[end + 1:]


def normalize_rust(source: str) -> str:
    source = source.replace(
        '#[cfg(any(test, feature = "e002test"))]',
        "#[cfg(test)]",
    )
    source = remove_rust_crash_hook(source)
    test_module = "\\n#[cfg(test)]\\nmod postgres_supervisor_tests {"
    start = source.find(test_module)
    if start < 0:
        raise ValueError("rust_postgres_test_module_missing")
    return source[:start]


def validate_go_hook(source: str) -> None:
    if not source.startswith("//go:build e002test\n"):
        raise ValueError("go_crash_hook_must_be_e002test_only")
    if not re.search(r"(?m)^package main$", source):
        raise ValueError("go_crash_hook_package_invalid")
    declarations = re.findall(r"(?m)^(?:func|var|const|type|init\s*\()", source)
    if declarations != ["func"]:
        raise ValueError("go_crash_hook_must_contain_only_one_function")
    if not re.search(
        r"(?m)^func pauseGoSupervisorAfterPageForProcessCrashTest\(\) \{",
        source,
    ):
        raise ValueError("go_crash_hook_function_missing")


def validate(rust_sha: str, go_sha: str, source_sha: str) -> None:
    for label, value in (("rust", rust_sha), ("go", go_sha), ("source", source_sha)):
        if not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ValueError(f"{label}_source_sha_invalid")

    rust_changes = git_changed_paths(rust_sha, source_sha, "experiments/e002/rust")
    go_changes = git_changed_paths(go_sha, source_sha, "experiments/e002/go")
    changed = rust_changes | go_changes
    if not changed <= ALLOWED:
        raise ValueError(
            "accepted_candidate_source_changed_outside_test_hooks:"
            + ",".join(sorted(changed - ALLOWED))
        )

    accepted_manifest = git_show(rust_sha, RUST_MANIFEST)
    current_manifest = git_show(source_sha, RUST_MANIFEST)
    feature_block = "\n[features]\ne002test = []\n"
    if current_manifest.count(feature_block) != 1:
        raise ValueError("rust_e002test_feature_declaration_invalid")
    if current_manifest.replace(feature_block, "\n", 1) != accepted_manifest:
        raise ValueError("rust_manifest_changed_beyond_test_feature")

    accepted_rust = git_show(rust_sha, RUST_SOURCE)
    current_rust = git_show(source_sha, RUST_SOURCE)
    if normalize_rust(current_rust) != normalize_rust(accepted_rust):
        raise ValueError("rust_candidate_source_changed_beyond_test_only_hook")

    current_go_hook = git_show(source_sha, GO_HOOK)
    validate_go_hook(current_go_hook)
    if GO_HOOK not in go_changes:
        raise ValueError("go_test_hook_change_not_present_in_candidate_diff")

    print(
        "T02 candidate pins valid: production Rust/Go source is unchanged; "
        "only e002test-gated crash instrumentation differs."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rust-sha", required=True)
    parser.add_argument("--go-sha", required=True)
    parser.add_argument("--source-sha", required=True)
    args = parser.parse_args()
    try:
        validate(args.rust_sha, args.go_sha, args.source_sha)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"T02 candidate pin validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
