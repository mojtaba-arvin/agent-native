from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "e002.lifecycle.v1"
MANIFEST_VERSION = "e002.lifecycle.manifest.v1"
SENSITIVE_KEY_PARTS = (
    "authorization", "bearer", "password", "secret", "credential",
    "dsn", "hmac", "access_token", "refresh_token",
)


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_") or "unknown"


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, child in value.items():
            lowered = str(key).lower()
            if any(part in lowered for part in SENSITIVE_KEY_PARTS):
                cleaned[str(key)] = "[REDACTED]"
            else:
                cleaned[str(key)] = _redact(child)
        return cleaned
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def record(
    test_name: str,
    schema: str,
    postgres_version: str,
    stage: str,
    details: dict[str, Any],
) -> None:
    directory = os.environ.get("E002_LIFECYCLE_EVIDENCE_DIR")
    if not directory:
        return
    source_sha = os.environ.get("E002_SOURCE_SHA") or os.environ.get("GITHUB_SHA")
    if not source_sha:
        raise RuntimeError("E002_SOURCE_SHA or GITHUB_SHA is required when evidence is enabled")
    run_id = os.environ.get("GITHUB_RUN_ID", "local")
    workflow = os.environ.get("GITHUB_WORKFLOW", "local")
    now_ms = int(time.time() * 1000)
    item = {
        "schema_version": SCHEMA_VERSION,
        "source_sha": source_sha,
        "run_id": run_id,
        "workflow": workflow,
        "trace_id": f"{run_id}:{test_name}",
        "test_name": test_name,
        "schema": schema,
        "postgres_version": postgres_version,
        "stage": stage,
        "observed_at_ms": now_ms,
        "details": _redact(details),
    }
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    target = path / f"python-{_safe_name(test_name)}.jsonl"
    with target.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
        stream.write("\n")


def _collect_fixture_ids(value: Any, found: set[str]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).endswith("_id") and isinstance(child, (str, int)):
                found.add(str(child))
            elif key == "fixture_ids" and isinstance(child, list):
                found.update(str(item) for item in child)
            _collect_fixture_ids(child, found)
    elif isinstance(value, list):
        for child in value:
            _collect_fixture_ids(child, found)


def build_manifest(args: argparse.Namespace) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{40}", args.source_sha):
        raise ValueError("source SHA must be a full 40-character lowercase Git commit")
    directory = Path(args.directory)
    files = sorted(directory.glob("*.jsonl"))
    if not files:
        raise ValueError("no lifecycle JSONL artifacts were emitted")
    records: list[dict[str, Any]] = []
    digests = []
    for path in files:
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        file_records = []
        for line_number, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            item = json.loads(line)
            required = {
                "schema_version", "source_sha", "run_id", "workflow", "trace_id",
                "test_name", "schema", "postgres_version", "stage", "details",
            }
            missing = required - set(item)
            if missing:
                raise ValueError(f"{path.name}:{line_number}: missing fields {sorted(missing)}")
            if item["schema_version"] != SCHEMA_VERSION:
                raise ValueError(f"{path.name}:{line_number}: unsupported schema version")
            if item["source_sha"] != args.source_sha:
                raise ValueError(f"{path.name}:{line_number}: source SHA mismatch")
            if not isinstance(item["details"], dict):
                raise ValueError(f"{path.name}:{line_number}: details must be an object")
            file_records.append(item)
        if not file_records:
            raise ValueError(f"{path.name}: empty JSONL artifact")
        records.extend(file_records)
        digests.append({
            "path": path.name,
            "sha256": digest,
            "record_count": len(file_records),
        })

    test_names = sorted({item["test_name"] for item in records})
    missing_tests = sorted(set(args.require_test) - set(test_names))
    if missing_tests:
        raise ValueError(f"required lifecycle traces missing: {missing_tests}")
    source_shas = {item["source_sha"] for item in records}
    run_ids = {item["run_id"] for item in records}
    if run_ids != {args.run_id}:
        raise ValueError("lifecycle artifacts do not share the requested workflow run ID")
    if source_shas != {args.source_sha}:
        raise ValueError("lifecycle artifacts do not share the exact requested source SHA")
    postgres_versions = sorted({item["postgres_version"] for item in records})
    schemas = sorted({item["schema"] for item in records})
    fixture_ids: set[str] = set()
    for item in records:
        _collect_fixture_ids(item["details"], fixture_ids)

    manifest = {
        "manifest_schema_version": MANIFEST_VERSION,
        "source_sha": args.source_sha,
        "run_id": args.run_id,
        "workflow": args.workflow,
        "event_name": args.event_name,
        "test_command": args.test_command,
        "postgres_versions": postgres_versions,
        "schemas": schemas,
        "test_names": test_names,
        "fixture_ids": sorted(fixture_ids),
        "record_count": len(records),
        "artifacts": digests,
    }
    target = directory / "manifest.json"
    target.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Write and validate E-002 lifecycle evidence")
    subparsers = parser.add_subparsers(dest="command", required=True)
    manifest = subparsers.add_parser("manifest")
    manifest.add_argument("--directory", required=True)
    manifest.add_argument("--source-sha", required=True)
    manifest.add_argument("--run-id", required=True)
    manifest.add_argument("--workflow", required=True)
    manifest.add_argument("--event-name", required=True)
    manifest.add_argument("--test-command", required=True)
    manifest.add_argument("--require-test", action="append", default=[])
    args = parser.parse_args()
    if args.command == "manifest":
        try:
            result = build_manifest(args)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"lifecycle evidence validation failed: {error}", file=sys.stderr)
            return 1
        print(
            "validated lifecycle evidence: "
            f"{result['record_count']} records, "
            f"{len(result['artifacts'])} JSONL artifacts, "
            f"source {result['source_sha']}"
        )
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
