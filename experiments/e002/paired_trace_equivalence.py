#!/usr/bin/env python3
"""Compare Rust and Go E-002 traces from a common seeded paired run."""
from __future__ import annotations
import argparse, collections, hashlib, json
from pathlib import Path
from typing import Any

TOP_LEVEL_FIELDS = (
    "sequence", "request_class", "method", "path", "expected_http_status",
    "http_status", "error_code", "denial_variant", "plan_valid", "passed",
    "audit_commit_acknowledged", "audit_row_count",
    "principal_id", "tenant_id", "violations",
)
AUDIT_FIELDS = (
    "schema_version", "principal_id", "tenant_id", "route", "method",
    "authz_decision", "validation_result", "validation_error_code",
    "admission_outcome", "execution_outcome", "execution_error_code",
    "http_status", "committed",
)
DIAGNOSTIC_AUDIT_FIELDS = ("authz_reason_code",)
IGNORED_FIELDS = (
    "top-level request_id", "top-level trace_id", "top-level latency_ms",
    "top-level response_sha256", "job_id value (presence is compared)",
    "resource_id value for POST /items (presence is compared; replay identity is candidate-local)",
    "audit_record.request_id", "audit_record.sequence (database sequence)",
    "audit_record.audit_written_at",
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line_number, line in enumerate(path.read_bytes().splitlines(), start=1):
        if not line:
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"{path.name}: line {line_number} is not a JSON object")
        rows.append(value)
    return rows


def load_candidate(label: str, root: Path, *, expected_runtime: str,
                   source_sha: str, seed: str, request_count: int,
                   trace_count: int) -> dict[str, Any]:
    manifest_path = root / "run_manifest.json"
    schedule_path = root / "request_schedule.json"
    trace_path = root / "raw_trace.jsonl"
    checksum_path = root / "run_manifest.sha256"
    for path in (manifest_path, schedule_path, trace_path, checksum_path):
        if not path.is_file():
            raise ValueError(f"{label}: required artifact file missing: {path.name}")

    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    manifest_hash = sha256(manifest_bytes)
    recorded_manifest_hash = checksum_path.read_text(encoding="ascii").split()[0]
    if manifest_hash != recorded_manifest_hash:
        raise ValueError(f"{label}: run_manifest.sha256 does not match run_manifest.json")

    schedule_bytes = schedule_path.read_bytes()
    canonical_schedule = schedule_bytes.rstrip(b"\n")
    schedule_hash = sha256(canonical_schedule)
    if manifest.get("schedule_sha256") != schedule_hash:
        raise ValueError(f"{label}: schedule_sha256 does not match request_schedule.json")

    trace_bytes = trace_path.read_bytes()
    trace_hash = sha256(trace_bytes)
    if manifest.get("raw_trace_sha256") != trace_hash:
        raise ValueError(f"{label}: raw_trace_sha256 does not match raw_trace.jsonl")

    schedule = json.loads(canonical_schedule)
    rows = read_jsonl(trace_path)
    checks = {
        "runtime": (manifest.get("runtime"), expected_runtime),
        "source_sha": (manifest.get("source_sha"), source_sha),
        "seed": (manifest.get("seed"), seed),
        "request_count": (manifest.get("request_count"), request_count),
        "raw_trace_count": (manifest.get("raw_trace_count"), trace_count),
        "actual_trace_count": (len(rows), trace_count),
        "schedule_seed": (schedule.get("seed"), seed),
        "schedule_count": (len(schedule.get("schedule", [])), request_count),
        "status": (manifest.get("status"), "pass"),
        "failure_count": (manifest.get("failure_count"), 0),
        "measurement_class": (manifest.get("measurement_class"), "functional_conformance_only"),
        "capacity_score": (manifest.get("capacity_score"), None),
        "controlled_benchmark_host": (manifest.get("controlled_benchmark_host"), False),
    }
    for field, (actual, expected) in checks.items():
        if actual != expected:
            raise ValueError(f"{label}: {field} expected {expected!r}, got {actual!r}")

    indexed: dict[int, dict[str, Any]] = {}
    for row in rows:
        sequence = row.get("sequence")
        if type(sequence) is not int:
            raise ValueError(f"{label}: trace record has invalid sequence {sequence!r}")
        if sequence in indexed:
            raise ValueError(f"{label}: duplicate trace sequence {sequence}")
        indexed[sequence] = row
    return {
        "label": label, "manifest": manifest, "manifest_sha256": manifest_hash,
        "schedule_bytes": canonical_schedule, "schedule": schedule,
        "schedule_sha256": schedule_hash, "trace_sha256": trace_hash,
        "rows": indexed, "trace_count": len(rows),
    }


def compare_pair(rust_dir: Path, go_dir: Path, *, source_sha: str, seed: str,
                 request_count: int = 5000, trace_count: int = 5006,
                 accepted_rust_source_sha: str | None = None,
                 accepted_go_source_sha: str | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "schema_version": 1,
        "comparison": "e002-rust-go-paired-semantic-trace-v1",
        "source_sha": source_sha, "seed": seed,
        "request_count": request_count, "expected_trace_count": trace_count,
        "accepted_candidate_source_shas": {
            "rust": accepted_rust_source_sha, "go": accepted_go_source_sha,
        },
        "status": "invalid", "semantic_equivalence": False,
        "runtime_selection": "No Selection", "capacity_score": None,
        "performance_claim": False, "measurement_class": "functional_conformance_only",
        "ignored_fields": list(IGNORED_FIELDS),
        "blocking_mismatches_by_field": {}, "blocking_mismatch_count": 0,
        "blocking_samples": [], "diagnostic_differences_by_field": {},
        "diagnostic_samples": [], "metadata_errors": [], "candidates": {},
    }
    try:
        rust = load_candidate("rust", rust_dir, expected_runtime="rust",
                              source_sha=source_sha, seed=seed,
                              request_count=request_count, trace_count=trace_count)
        go = load_candidate("go", go_dir, expected_runtime="go",
                            source_sha=source_sha, seed=seed,
                            request_count=request_count, trace_count=trace_count)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        report["metadata_errors"].append(str(exc))
        return report

    report["candidates"] = {
        name: {
            "runtime": item["manifest"].get("runtime"),
            "source_sha": item["manifest"].get("source_sha"),
            "seed": item["manifest"].get("seed"),
            "github_run_id": item["manifest"].get("github_run_id"),
            "github_run_attempt": item["manifest"].get("github_run_attempt"),
            "binary_sha256": item["manifest"].get("binary_sha256"),
            "manifest_sha256": item["manifest_sha256"],
            "raw_trace_sha256": item["trace_sha256"],
            "schedule_sha256": item["schedule_sha256"],
            "fixture_sha256": item["manifest"].get("fixture_sha256"),
            "workload_spec_sha256": item["manifest"].get("workload_spec_sha256"),
            "trace_count": item["trace_count"],
        }
        for name, item in (("rust", rust), ("go", go))
    }

    blocking = collections.Counter()
    diagnostics = collections.Counter()
    blocking_samples: list[dict[str, Any]] = []
    diagnostic_samples: list[dict[str, Any]] = []

    def mismatch(field: str, sequence: int | None, request_class: str | None,
                 rust_value: Any, go_value: Any) -> None:
        blocking[field] += 1
        if len(blocking_samples) < 100:
            blocking_samples.append({
                "field": field, "sequence": sequence, "request_class": request_class,
                "rust": rust_value, "go": go_value,
            })

    def diagnostic(field: str, sequence: int | None, request_class: str | None,
                   rust_value: Any, go_value: Any) -> None:
        diagnostics[field] += 1
        if len(diagnostic_samples) < 100:
            diagnostic_samples.append({
                "field": field, "sequence": sequence, "request_class": request_class,
                "rust": rust_value, "go": go_value,
            })

    for field in ("fixture_sha256", "workload_spec_sha256", "schedule_sha256"):
        rv, gv = rust["manifest"].get(field), go["manifest"].get(field)
        if rv != gv:
            mismatch(f"manifest.{field}", None, None, rv, gv)
    if rust["schedule_bytes"] != go["schedule_bytes"]:
        mismatch("request_schedule.content", None, None,
                 rust["schedule_sha256"], go["schedule_sha256"])

    rust_sequences, go_sequences = set(rust["rows"]), set(go["rows"])
    for sequence in sorted(rust_sequences - go_sequences):
        mismatch("trace.sequence_missing_from_go", sequence,
                 rust["rows"][sequence].get("request_class"), True, False)
    for sequence in sorted(go_sequences - rust_sequences):
        mismatch("trace.sequence_missing_from_rust", sequence,
                 go["rows"][sequence].get("request_class"), False, True)

    for sequence in sorted(rust_sequences & go_sequences):
        rr, gr = rust["rows"][sequence], go["rows"][sequence]
        request_class = rr.get("request_class")
        if rr.get("request_class") != gr.get("request_class"):
            mismatch("trace.request_class", sequence, request_class,
                     rr.get("request_class"), gr.get("request_class"))
            continue
        for field in TOP_LEVEL_FIELDS:
            if rr.get(field) != gr.get(field):
                mismatch(f"trace.{field}", sequence, request_class,
                         rr.get(field), gr.get(field))
        if (rr.get("job_id") is None) != (gr.get("job_id") is None):
            mismatch("trace.job_id_presence", sequence, request_class,
                     rr.get("job_id") is not None, gr.get("job_id") is not None)
        if (rr.get("resource_id") is None) != (gr.get("resource_id") is None):
            mismatch("trace.resource_id_presence", sequence, request_class,
                     rr.get("resource_id") is not None, gr.get("resource_id") is not None)
        elif not (rr.get("method") == "POST" and rr.get("path") == "/items"):
            if rr.get("resource_id") != gr.get("resource_id"):
                mismatch("trace.resource_id", sequence, request_class,
                         rr.get("resource_id"), gr.get("resource_id"))

        ra, ga = rr.get("audit_record"), gr.get("audit_record")
        rust_audit_count = rr.get("audit_row_count", 0)
        go_audit_count = gr.get("audit_row_count", 0)
        if rust_audit_count > 0:
            if not isinstance(ra, dict) or not ra:
                mismatch("rust.audit_record_missing_for_commit", sequence,
                         request_class, "committed audit record", ra)
            elif ra.get("request_id") != rr.get("request_id"):
                mismatch("rust.audit_request_id_binding", sequence, request_class,
                         rr.get("request_id"), ra.get("request_id"))
        elif ra not in (None, {}):
            mismatch("rust.audit_record_without_commit", sequence,
                     request_class, None, ra)
        if go_audit_count > 0:
            if not isinstance(ga, dict) or not ga:
                mismatch("go.audit_record_missing_for_commit", sequence,
                         request_class, "committed audit record", ga)
            elif ga.get("request_id") != gr.get("request_id"):
                mismatch("go.audit_request_id_binding", sequence, request_class,
                         gr.get("request_id"), ga.get("request_id"))
        elif ga not in (None, {}):
            mismatch("go.audit_record_without_commit", sequence,
                     request_class, None, ga)

        if rust_audit_count == 0 or go_audit_count == 0:
            continue
        for field in AUDIT_FIELDS:
            if ra.get(field) != ga.get(field):
                mismatch(f"audit.{field}", sequence, request_class,
                         ra.get(field), ga.get(field))
        for field in DIAGNOSTIC_AUDIT_FIELDS:
            if ra.get(field) != ga.get(field):
                diagnostic(f"audit.{field}", sequence, request_class,
                           ra.get(field), ga.get(field))

        for label, candidate_row, audit in (("rust", rr, ra), ("go", gr, ga)):
            outcome, execution = audit.get("admission_outcome"), audit.get("execution_outcome")
            if outcome == "admitted" and request_class in {
                "authorized_read", "validate_plan", "durable_job_admission"
            } and execution != "completed":
                mismatch(f"contract.{label}.admitted_handler_must_complete", sequence,
                         request_class, "completed", execution)
            if outcome in {
                "replayed", "rejected_idempotency_conflict", "rejected_authz",
                "rejected_validation", "rejected_parse", "rejected_principal",
            } and execution != "not_executed":
                mismatch(f"contract.{label}.non_owner_or_rejected_request_not_executed",
                         sequence, request_class, "not_executed", execution)
            if outcome == "rejected_idempotency_conflict" and candidate_row.get("error_code") != "CONFLICT":
                mismatch(f"contract.{label}.idempotency_conflict_error_code", sequence,
                         request_class, "CONFLICT", candidate_row.get("error_code"))

    report["blocking_mismatches_by_field"] = dict(sorted(blocking.items()))
    report["blocking_mismatch_count"] = sum(blocking.values())
    report["blocking_samples"] = blocking_samples
    report["diagnostic_differences_by_field"] = dict(sorted(diagnostics.items()))
    report["diagnostic_samples"] = diagnostic_samples
    report["matched_sequence_count"] = len(rust_sequences & go_sequences)
    report["rust_only_sequences"] = sorted(rust_sequences - go_sequences)[:100]
    report["go_only_sequences"] = sorted(go_sequences - rust_sequences)[:100]
    report["semantic_equivalence"] = report["blocking_mismatch_count"] == 0
    report["status"] = "equivalent" if report["semantic_equivalence"] else "mismatch"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rust-dir", type=Path, required=True)
    parser.add_argument("--go-dir", type=Path, required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--seed", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--accepted-rust-source-sha")
    parser.add_argument("--accepted-go-source-sha")
    args = parser.parse_args()
    report = compare_pair(
        args.rust_dir, args.go_dir, source_sha=args.source_sha, seed=args.seed,
        accepted_rust_source_sha=args.accepted_rust_source_sha,
        accepted_go_source_sha=args.accepted_go_source_sha,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(report, sort_keys=True, indent=2).encode("utf-8") + b"\n"
    args.output.write_bytes(encoded)
    digest = sha256(encoded)
    args.output.with_suffix(args.output.suffix + ".sha256").write_text(
        f"{digest}  {args.output.name}\n", encoding="ascii"
    )
    print(json.dumps({
        "status": report["status"],
        "semantic_equivalence": report["semantic_equivalence"],
        "blocking_mismatch_count": report["blocking_mismatch_count"],
        "blocking_mismatches_by_field": report["blocking_mismatches_by_field"],
        "diagnostic_differences_by_field": report["diagnostic_differences_by_field"],
        "metadata_errors": report["metadata_errors"],
        "report": str(args.output), "report_sha256": digest,
    }, sort_keys=True))
    return 0 if report["semantic_equivalence"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
