#!/usr/bin/env python3
"""Run deterministic fast CI suites with path-aware selection."""

from __future__ import annotations
import argparse
import concurrent.futures
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

@dataclass(frozen=True)
class Suite:
    name: str
    command: tuple[str, ...]
    paths: tuple[str, ...]

SUITES = (
    Suite("e001-prototype", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e001/prototype", "-p", "test*.py"), ("experiments/e001/**",)),
    Suite("e002-python", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e002", "-p", "test*.py"), ("experiments/e002/**",)),
    Suite("e003-semantics", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e003", "-p", "test*.py"), ("experiments/e003/**",)),
    Suite("e004-security", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e004", "-p", "test*.py"), ("experiments/e004/**",)),
    Suite("e005-interface", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e005", "-p", "test*.py"), ("experiments/e005/**",)),
    Suite("e006-durable", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e006", "-p", "test*.py"), ("experiments/e006/**",)),
    Suite("e007-corpus", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e007", "-p", "test*.py"), ("experiments/e007/**",)),
    Suite("e008-outbox", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e008", "-p", "test*.py"), ("experiments/e008/**",)),
    Suite("e009-kernel", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e009", "-p", "test*.py"), ("experiments/e009/**",)),
    Suite("e010-apply", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e010", "-p", "test*.py"), ("experiments/e010/**",)),
    Suite("e011-semantics", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e011", "-p", "test*.py"), ("experiments/e011/**",)),
    Suite("e012-framework-baselines", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/e012", "-p", "test*.py"), ("experiments/e012/**",)),
    Suite("pilot-protocol", (sys.executable, "-m", "unittest", "discover", "-s", "experiments/pilot", "-p", "test*.py"), ("experiments/pilot/**",)),
    Suite("research-registry", (sys.executable, "scripts/check_preregistrations.py"), ("research/registry/**", "research/archive/project-control-2026-12-26/PROGRESS.json")),
    Suite("ci-runner", (sys.executable, "-m", "unittest", "discover", "-s", "scripts", "-p", "test*.py"), ("scripts/**",)),
    Suite("physical-acceptance-launcher", ("bash", "scripts/physical-acceptance/test-run-ghcr-acceptance.sh"), ("scripts/physical-acceptance/**",)),
    Suite("gateway-manifest", (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_gateway_manifest.py", "-v"), ("bootstrap-manifest.json", ".github/agent-gateway.json", ".github/agent-gateway-skill.json", ".github/agent-capabilities.md", ".github/workflows/agent-task.yml", "tests/test_gateway_manifest.py")),
    Suite("commit-message", (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_commit_message*.py"), ("tests/test_commit_message*.py",)),
    Suite("closed-pr-cancellation", (sys.executable, "-m", "unittest", "tests.test_closed_pr_cancellation_workflow", "-v"), (".github/workflows/bootstrap-cancel-closed-pr-runs.yml", "tests/test_closed_pr_cancellation_workflow.py")),
    Suite("v01-execution-status-docs", (sys.executable, "-m", "unittest", "tests.test_v01_execution_status_docs", "-v"), ("README.md", "docs/V01_RUNTIME_COMPLETION.md", "tests/test_v01_execution_status_docs.py", "research/v01-execution-status-2026-12-02.md")),
    Suite("m3-checkpoint-docs", (sys.executable, "-m", "unittest", "tests.test_m3_execution_checkpoint", "-v"), ("docs/M3_EXECUTION_CHECKPOINT.md", "tests/test_m3_execution_checkpoint.py")),
    Suite("t02-gateway-evidence-docs", (sys.executable, "-m", "unittest", "tests.test_t02_gateway_evidence_handoff_docs", "-v"), ("experiments/e002/t02/README.md", "tests/test_t02_gateway_evidence_handoff_docs.py")),
    Suite("security-mutation", (sys.executable, "scripts/mutation_security.py"), ("src/agent_native/security.py", "tests/test_authentication.py", "scripts/mutation_security.py")),
    Suite("agent-native-package", (sys.executable, "scripts/package_install_smoke.py"), ("src/agent_native/**", "tests/**", "pyproject.toml", "scripts/package_install_smoke.py", "services/**", "schemas/service-manifest-v1.schema.json", "schemas/service-manifest-v2.schema.json", "src/agent_native/handlers.py")),
)
DEPENDENCIES = {
    "experiments/e002/decision-matrix.md": {"research-registry"},
    "experiments/e001/": {"e001-prototype", "pilot-protocol"},
    "experiments/e004/": {"e004-security", "e009-kernel"},
    "experiments/e005/": {"e005-interface", "pilot-protocol"},
    "experiments/e009/": {"e009-kernel", "e010-apply"},
    "src/agent_native/security.py": {"security-mutation"},
}
ALWAYS_ALL = (".github/workflows/", "scripts/ci.py", "scripts/fast.sh")

def changed_paths(base: str) -> list[str]:
    result = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "--diff-filter=ACMRTD", f"{base}...HEAD"],
        cwd=ROOT, text=True, capture_output=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"cannot calculate changed paths against {base}: {result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line]

def selected_suites(paths: list[str] | None) -> list[Suite]:
    if paths is None or any(path == marker or path.startswith(marker) for path in paths for marker in ALWAYS_ALL):
        return list(SUITES)
    selected: set[str] = set()
    for path in paths:
        for suite in SUITES:
            if any(fnmatch.fnmatch(path, pattern) for pattern in suite.paths):
                selected.add(suite.name)
        for prefix, dependents in DEPENDENCIES.items():
            if path.startswith(prefix):
                selected.update(dependents)
    return [suite for suite in SUITES if suite.name in selected]

PRECHECKS = {
    "research-registry": ((sys.executable, "scripts/check_claims.py"),),
    "e012-framework-baselines": ((sys.executable, "-m", "py_compile", "experiments/e012/conformance.py", "experiments/e012/test_conformance.py", "experiments/e012/test_registry.py"),),
    "e002-python": ((sys.executable, "-m", "py_compile",
        "experiments/e002/conformance.py", "experiments/e002/benchmark.py",
        "experiments/e002/run_matrix.py", "experiments/e002/measure_artifacts.py"),),
    "e009-kernel": ((sys.executable, "-m", "py_compile",
        "experiments/e009/serve.py", "experiments/e009/performance_smoke.py"),),
    "e011-semantics": ((sys.executable, "-m", "py_compile",
        "experiments/e011/semantics.py", "experiments/e011/test_semantics.py"),),
}

def run_suite(suite: Suite) -> tuple[str, int, float, str]:
    started = time.monotonic()
    output = []
    commands = (*PRECHECKS.get(suite.name, ()), suite.command)
    try:
        for command in commands:
            result = subprocess.run(
                command, cwd=ROOT, text=True, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, timeout=45, check=False,
            )
            output.append(result.stdout)
            if result.returncode:
                return suite.name, result.returncode, time.monotonic() - started, "\n".join(output)
        if suite.name == "e001-prototype":
            command = (sys.executable, "experiments/e001/prototype/agent_native.py",
                       "experiments/e001/examples/catalog.an")
            first = subprocess.run(command, cwd=ROOT, capture_output=True, check=True, timeout=45)
            second = subprocess.run(command, cwd=ROOT, capture_output=True, check=True, timeout=45)
            if first.stdout != second.stdout:
                return suite.name, 1, time.monotonic() - started, "E-001 CLI output is not deterministic\n"
            output.append("E-001 CLI output determinism: PASS\n")
        return suite.name, 0, time.monotonic() - started, "\n".join(output)
    except subprocess.TimeoutExpired as exc:
        detail = exc.stdout or ""
        if isinstance(detail, bytes):
            detail = detail.decode(errors="replace")
        return suite.name, 124, time.monotonic() - started, "\n".join(output) + detail + "\nTIMEOUT: command exceeded 45 seconds\n"
    except subprocess.CalledProcessError as exc:
        return suite.name, exc.returncode, time.monotonic() - started, "\n".join(output) + (exc.stderr or "")

def parse_test_counts(output: str) -> tuple[int | None, int | None]:
    """Return None when unittest did not report counts; never turn unknown into zero."""
    test_runs = [int(value) for value in re.findall(r"Ran (\d+) tests?", output)]
    if not test_runs:
        return None, None
    skipped_runs = [int(value) for value in re.findall(r"\bskipped=(\d+)", output)]
    return sum(test_runs), sum(skipped_runs)


def parse_negative_self_test_count(output: str) -> int | None:
    values = [int(value) for value in re.findall(r"SELF-TEST PASS: (\d+) negative cases", output)]
    return sum(values) if values else None


def build_ci_summary(
    *,
    suites: list[Suite],
    results: list[tuple[str, int, float, str]],
    paths: list[str] | None,
    base_sha: str | None,
    elapsed_seconds: float,
) -> dict:
    by_name = {name: (code, duration, output) for name, code, duration, output in results}
    suite_records = []
    for suite in suites:
        code, duration, output = by_name[suite.name]
        tests, skipped = parse_test_counts(output)
        suite_records.append({
            "name": suite.name,
            "status": "passed" if code == 0 else "failed",
            "exit_code": code,
            "elapsed_seconds": round(duration, 6),
            "test_count": tests,
            "skipped_test_count": skipped,
            "negative_self_test_count": parse_negative_self_test_count(output),
            "test_count_source": "unittest-output" if tests is not None else "not-reported",
            "output_sha256": hashlib.sha256(output.encode("utf-8")).hexdigest(),
        })
    passed = sum(item["status"] == "passed" for item in suite_records)
    failed = len(suite_records) - passed
    source_sha = (
        os.environ.get("AGENT_NATIVE_SOURCE_SHA")
        or os.environ.get("GITHUB_SHA")
        or subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
        ).stdout.strip()
    )
    branch = (
        os.environ.get("AGENT_NATIVE_SOURCE_BRANCH")
        or os.environ.get("GITHUB_REF_NAME")
        or subprocess.run(
            ["git", "branch", "--show-current"], cwd=ROOT, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
        ).stdout.strip()
    )
    run_id = os.environ.get("GITHUB_RUN_ID")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT")
    known_test_counts = [item["test_count"] for item in suite_records if item["test_count"] is not None]
    known_skipped_counts = [item["skipped_test_count"] for item in suite_records if item["skipped_test_count"] is not None]
    unknown_suites = [item["name"] for item in suite_records if item["test_count"] is None]
    negative_self_tests = [item["negative_self_test_count"] for item in suite_records if item["negative_self_test_count"] is not None]
    return {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": {
            "repository": os.environ.get("GITHUB_REPOSITORY"),
            "commit_sha": source_sha or None,
            "checkout_sha": os.environ.get("GITHUB_SHA") or source_sha or None,
            "branch": branch or None,
            "base_sha": base_sha,
            "event_name": os.environ.get("GITHUB_EVENT_NAME"),
            "workflow_run_id": int(run_id) if run_id and run_id.isdigit() else None,
            "workflow_run_attempt": int(attempt) if attempt and attempt.isdigit() else None,
        },
        "selection": {
            "changed_paths": paths,
            "selected_suites": [suite.name for suite in suites],
            "selected_suite_count": len(suites),
        },
        "result": {
            "status": "passed" if failed == 0 else "failed",
            "passed_suites": passed,
            "failed_suites": failed,
            "elapsed_seconds": round(elapsed_seconds, 6),
        },
        "test_counts": {
            "total_known": sum(known_test_counts),
            "skipped_known": sum(known_skipped_counts),
            "complete": not unknown_suites,
            "unknown_suites": unknown_suites,
            "negative_self_test_cases": sum(negative_self_tests) if negative_self_tests else None,
            "by_suite": {
                item["name"]: {
                    "tests": item["test_count"],
                    "skipped": item["skipped_test_count"],
                    "negative_self_test_cases": item["negative_self_test_count"],
                    "source": item["test_count_source"],
                }
                for item in suite_records
            },
        },
        "suites": suite_records,
    }


def write_ci_summary(path: Path, summary: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layer", choices=("fast",), default="fast")
    parser.add_argument("--base", help="base git ref; only affected suites run")
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 2))
    parser.add_argument("--json-summary", type=Path, help="write machine-readable suite/test evidence")
    args = parser.parse_args()
    if args.base:
        os.environ["AGENT_NATIVE_BASE_SHA"] = args.base
    paths = changed_paths(args.base) if args.base else None
    suites = selected_suites(paths)
    if paths is not None:
        print(f"Changed paths: {len(paths)}; selected suites: {', '.join(s.name for s in suites) or 'none'}", flush=True)
    if not suites:
        print("No fast test suites are affected by this change.")
        if args.json_summary:
            write_ci_summary(args.json_summary, build_ci_summary(
                suites=[], results=[], paths=paths, base_sha=args.base, elapsed_seconds=0.0
            ))
        return 0
    started = time.monotonic()
    failures = []
    suite_results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(args.jobs, len(suites)))) as pool:
        futures = [pool.submit(run_suite, suite) for suite in suites]
        for future in concurrent.futures.as_completed(futures):
            name, code, elapsed, output = future.result()
            suite_results.append((name, code, elapsed, output))
            print(f"\n===== {name}: {'PASS' if code == 0 else 'FAIL'} ({elapsed:.2f}s) =====", flush=True)
            if output:
                print(output, end="" if output.endswith("\n") else "\n", flush=True)
            if code:
                failures.append((name, code))
    elapsed = time.monotonic() - started
    if args.json_summary:
        summary = build_ci_summary(
            suites=suites, results=suite_results, paths=paths,
            base_sha=args.base, elapsed_seconds=elapsed,
        )
        write_ci_summary(args.json_summary, summary)
        print(f"CI evidence summary: {args.json_summary}", flush=True)
    print(f"\nFast CI: {len(suites) - len(failures)}/{len(suites)} suites passed in {elapsed:.2f}s")
    if failures:
        print("Failed suites: " + ", ".join(f"{name} (exit {code})" for name, code in failures))
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
