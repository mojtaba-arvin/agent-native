#!/usr/bin/env python3
"""Validate the shared PostgreSQL cancellation/ack lifecycle evidence contract.

This is deliberately a partial parity gate: Rust currently records the
authenticated stop-adapter lifecycle, while Go records the live supervisor
completion, cancellation, shutdown, and reclaim lifecycle. The script does not
claim full Rust live-supervisor parity until that trace is added.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any


CANCELLATION_STAGES = (
    "stop_command_created",
    "worker_stop_confirmed",
    "durable_acknowledgement_committed",
)
GO_REQUIRED_STAGES = (
    "job_admitted_via_http",
    "job_completed",
    "execution_handle_unregistered",
    "execution_claimed",
    "stop_command_created",
    "worker_stop_confirmed",
    "durable_acknowledgement_committed",
    "worker_shutdown_nonterminal",
    "lease_reclaimed",
    "job_completed_after_restart",
)


def read_records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise SystemExit(f"missing lifecycle evidence file: {path}")
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"invalid JSONL at {path}:{line_number}: {exc}") from exc
        if not isinstance(record, dict):
            raise SystemExit(f"non-object lifecycle record at {path}:{line_number}")
        records.append(record)
    if not records:
        raise SystemExit(f"empty lifecycle evidence file: {path}")
    return records


def postgres_major_minor(value: str) -> str:
    match = re.search(r"\b(\d+\.\d+)\b", value)
    if not match:
        raise SystemExit(f"cannot parse PostgreSQL version: {value!r}")
    return match.group(1)


def validate_records(
    records: list[dict[str, Any]], *, source_sha: str, runtime: str
) -> None:
    for record in records:
        if record.get("schema_version") != "e002.lifecycle.v1":
            raise SystemExit(f"{runtime} evidence has an unsupported schema version")
        if record.get("source_sha") != source_sha:
            raise SystemExit(
                f"{runtime} evidence source SHA mismatch: "
                f"{record.get('source_sha')!r} != {source_sha!r}"
            )
        for field in ("run_id", "workflow", "test_name", "schema", "postgres_version", "stage"):
            if not record.get(field):
                raise SystemExit(f"{runtime} evidence is missing {field}")


def ordered_stages(records: list[dict[str, Any]], expected: tuple[str, ...], runtime: str) -> None:
    stages = [str(record["stage"]) for record in records]
    positions: list[int] = []
    cursor = 0
    for stage in expected:
        try:
            position = stages.index(stage, cursor)
        except ValueError as exc:
            raise SystemExit(f"{runtime} evidence is missing or reorders stage {stage!r}: {stages}") from exc
        positions.append(position)
        cursor = position + 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path(os.environ.get("E002_LIFECYCLE_EVIDENCE_DIR", "")),
    )
    parser.add_argument(
        "--source-sha",
        default=os.environ.get("E002_SOURCE_SHA") or os.environ.get("GITHUB_SHA"),
    )
    args = parser.parse_args()
    if not str(args.directory):
        raise SystemExit("E002_LIFECYCLE_EVIDENCE_DIR or --directory is required")
    if not args.source_sha:
        raise SystemExit("E002_SOURCE_SHA, GITHUB_SHA, or --source-sha is required")

    rust_path = args.directory / "rust-authenticated_worker_postgres_stop_lifecycle.jsonl"
    go_path = args.directory / "go-supervisor-postgres-lifecycle.jsonl"
    rust_records = read_records(rust_path)
    go_records = read_records(go_path)
    validate_records(rust_records, source_sha=args.source_sha, runtime="Rust")
    validate_records(go_records, source_sha=args.source_sha, runtime="Go")

    rust_test = {record["test_name"] for record in rust_records}
    go_test = {record["test_name"] for record in go_records}
    if rust_test != {"authenticated_worker_postgres_stop_lifecycle"}:
        raise SystemExit(f"unexpected Rust lifecycle test identity: {rust_test}")
    if go_test != {"go_supervisor_postgres_lifecycle"}:
        raise SystemExit(f"unexpected Go lifecycle test identity: {go_test}")

    rust_run = {record["run_id"] for record in rust_records}
    go_run = {record["run_id"] for record in go_records}
    rust_workflow = {record["workflow"] for record in rust_records}
    go_workflow = {record["workflow"] for record in go_records}
    if rust_run != go_run or rust_workflow != go_workflow:
        raise SystemExit("Rust and Go evidence do not belong to the same workflow run")

    rust_versions = {postgres_major_minor(str(record["postgres_version"])) for record in rust_records}
    go_versions = {postgres_major_minor(str(record["postgres_version"])) for record in go_records}
    if rust_versions != go_versions:
        raise SystemExit(f"PostgreSQL versions differ: Rust={rust_versions}, Go={go_versions}")

    ordered_stages(rust_records, CANCELLATION_STAGES, "Rust")
    ordered_stages(go_records, CANCELLATION_STAGES, "Go")
    ordered_stages(go_records, GO_REQUIRED_STAGES, "Go")

    print(
        "PASS: Rust and Go share the authenticated cancellation/termination/"
        "durable-ack order on the same PostgreSQL version and exact source SHA."
    )
    print(
        "PASS: Go records successful execution/unregister, cancellation, "
        "nonterminal shutdown, lease reclaim, and post-restart completion."
    )
    print(
        "BOUNDARY: Full Rust live-supervisor completion/shutdown/reclaim trace "
        "is still outstanding; this partial parity gate does not close #565."
    )


if __name__ == "__main__":
    main()
