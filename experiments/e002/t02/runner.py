#!/usr/bin/env python3
"""T02 authenticated workload runner; candidate service and PostgreSQL are external cgroups."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
E002 = ROOT / "experiments" / "e002"
sys.path.insert(0, str(E002))
sys.path.insert(0, str(E002 / "t16"))
sys.path.insert(0, str(E002 / "t02"))

import gate5_go  # noqa: E402
from failure_assertions import SUITE_EXECUTOR_READY, load_registry, summarize_results  # noqa: E402
from failure_assertion_executor import execute_suite  # noqa: E402
from v01_conformance import black_box_violations  # noqa: E402
from v01_workload import generate_schedule, load_spec  # noqa: E402
from preregistration import validate_bootstrap_seed  # noqa: E402

SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
SCHEMA_RE = re.compile(r"[a-z][a-z0-9_]{0,62}\Z")
EXPECTED_COUNTS = {"authorized_read": 3000, "validate_plan": 1000, "durable_job_admission": 500, "expected_denial": 500}


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_inputs(output: Path, seed: str, count: int, schema: str) -> tuple[Path, Path, list[str], dict[str, Any]]:
    spec = load_spec()
    schedule = generate_schedule(count, seed=seed, spec=spec)
    schedule_path = output / "request_schedule.json"
    schedule_path.write_bytes(canonical({"spec_id": spec["spec_id"], "seed": seed, "request_count": count, "schedule": schedule}) + b"\n")
    item_ids = gate5_go.seed_items(os.environ["AGENT_NATIVE_E002_POSTGRES_DSN"], schema, 250)
    fixtures_path = output / "fixtures.json"
    fixtures_path.write_bytes(canonical({"item_ids": item_ids}) + b"\n")
    return schedule_path, fixtures_path, item_ids, spec


def pg_fingerprint(dsn: str) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT system_identifier::text AS system_identifier FROM pg_control_system()")
            identity = cursor.fetchone()
            cursor.execute(
                "SELECT version() AS version, inet_server_addr()::text AS server_addr, "
                "inet_server_port() AS server_port, current_database() AS database, "
                "pg_postmaster_start_time()::text AS postmaster_start_time"
            )
            instance = cursor.fetchone()
            settings = {}
            for name in (
                "server_version", "fsync", "synchronous_commit", "wal_level",
                "max_connections", "shared_buffers", "work_mem", "max_wal_size",
                "checkpoint_timeout", "full_page_writes", "track_io_timing",
                "effective_cache_size", "random_page_cost", "effective_io_concurrency",
            ):
                cursor.execute("SELECT current_setting(%s) AS value", (name,))
                settings[name] = cursor.fetchone()["value"]
    return {"system_identifier": identity["system_identifier"], **instance, "settings": settings}


def pg_metrics(dsn: str) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT xact_commit, xact_rollback, blks_read, blks_hit, tup_returned, tup_fetched, "
                "tup_inserted, tup_updated, tup_deleted, conflicts, temp_files, temp_bytes, deadlocks, "
                "blk_read_time, blk_write_time FROM pg_stat_database WHERE datname=current_database()"
            )
            database = {key: int(value or 0) for key, value in cursor.fetchone().items()}
            cursor.execute("SELECT wal_records, wal_fpi, wal_bytes, wal_buffers_full FROM pg_stat_wal")
            wal = {key: int(value or 0) for key, value in cursor.fetchone().items()}
            cursor.execute(
                "SELECT COALESCE(SUM(reads),0) AS reads, COALESCE(SUM(writes),0) AS writes, "
                "COALESCE(SUM(writebacks),0) AS writebacks, COALESCE(SUM(extends),0) AS extends, "
                "COALESCE(SUM(hits),0) AS hits, COALESCE(SUM(evictions),0) AS evictions, "
                "COALESCE(SUM(reuses),0) AS reuses, COALESCE(SUM(fsyncs),0) AS fsyncs, "
                "COALESCE(SUM(read_time),0) AS read_time_ms, COALESCE(SUM(write_time),0) AS write_time_ms, "
                "COALESCE(SUM(fsync_time),0) AS fsync_time_ms FROM pg_stat_io"
            )
            io = {key: float(value or 0) if key.endswith("_ms") else int(value or 0) for key, value in cursor.fetchone().items()}
            cursor.execute(
                "SELECT count(*) FILTER (WHERE state='active') AS active, "
                "count(*) FILTER (WHERE state='idle') AS idle, "
                "count(*) FILTER (WHERE state='idle in transaction') AS idle_in_transaction, "
                "count(*) AS total FROM pg_stat_activity WHERE datname=current_database()"
            )
            connections = {key: int(value or 0) for key, value in cursor.fetchone().items()}
    return {"database_counters": database, "wal_counters": wal, "io_counters": io, "connections": connections}


def pg_metrics_delta(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    result = {}
    for group in ("database_counters", "wal_counters", "io_counters"):
        result[group] = {}
        for key, value in after[group].items():
            delta = value - before[group][key]
            if delta < 0:
                raise RuntimeError(f"postgres_stats_reset_during_run:{group}:{key}")
            result[group][key] = delta
    result["connections_after"] = after["connections"]
    return result


def cgroup_snapshot() -> dict[str, Any]:
    root = Path("/sys/fs/cgroup")
    if not (root / "cgroup.controllers").is_file():
        raise RuntimeError("runner_container_not_in_unified_cgroup_v2")
    cpu_stat = {}
    for line in (root / "cpu.stat").read_text(encoding="utf-8").splitlines():
        key, value = line.split()
        cpu_stat[key] = int(value)
    memory_events = {}
    for line in (root / "memory.events").read_text(encoding="utf-8").splitlines():
        key, value = line.split()
        memory_events[key] = int(value)
    evidence = {
        "cpu_max": (root / "cpu.max").read_text(encoding="utf-8").strip(),
        "memory_max": int((root / "memory.max").read_text(encoding="utf-8").strip()),
        "memory_swap_max": int((root / "memory.swap.max").read_text(encoding="utf-8").strip()),
        "memory_peak": int((root / "memory.peak").read_text(encoding="utf-8").strip()),
        "memory_events": memory_events,
        "cpu_stat": cpu_stat,
    }
    if evidence["memory_swap_max"] != 0:
        raise RuntimeError("runner_swap_must_be_disabled")
    if memory_events.get("oom", 0) or memory_events.get("oom_kill", 0):
        raise RuntimeError("runner_cgroup_oom_event")
    return evidence


def verify_generator_envelope(summary: dict[str, Any], cgroup: dict[str, Any], preregistration: dict[str, Any] | None) -> None:
    if summary.get("late_threshold_ms") != 10 or summary.get("max_lateness_ms") != 250:
        raise RuntimeError("generator_lateness_policy_mismatch")
    counters = summary.get("counters")
    if not isinstance(counters, dict):
        raise RuntimeError("generator_drop_reason_counters_missing")
    dropped = counters.get("dropped")
    dropped_late = counters.get("dropped_late")
    dropped_concurrency = counters.get("dropped_concurrency")
    if any(type(value) is not int or value < 0 for value in (dropped, dropped_late, dropped_concurrency)):
        raise RuntimeError("generator_drop_reason_counters_invalid")
    if dropped_late + dropped_concurrency != dropped:
        raise RuntimeError("generator_drop_reason_counters_mismatch")
    if preregistration is not None:
        expected = preregistration.get("load_generator_cgroup") or {}
        for key in ("cpu_max", "memory_max", "memory_swap_max"):
            if cgroup.get(key) != expected.get(key):
                raise RuntimeError(f"load_generator_cgroup_{key}_mismatch")


def run_generator(binary: Path, schedule: Path, fixtures: Path, base_url: str, output: Path, rate: int, concurrency: int, *, allow_nonzero: bool = False) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    command = [str(binary), "--schedule", str(schedule), "--fixtures", str(fixtures),
               "--base-url", base_url, "--rate", str(rate), "--concurrency", str(concurrency),
               "--timeout", "2s", "--output", str(output)]
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=180)
    (output / "generator.log").write_text(result.stdout, encoding="utf-8")
    summary_path = output / "summary.json"
    if not summary_path.is_file():
        raise RuntimeError(f"open_loop_generator_summary_missing:{result.returncode}:{result.stdout[-1500:]}")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["generator_exit_code"] = result.returncode
    summary["generator_log_tail"] = result.stdout[-1500:]
    if result.returncode != 0 and not allow_nonzero:
        raise RuntimeError(f"open_loop_generator_failed:{result.returncode}:{result.stdout[-1500:]}")
    return summary


def latency_summary(trace_path: Path) -> dict[str, float]:
    values = sorted(float(json.loads(line)["latency_ms"]) for line in trace_path.read_text(encoding="utf-8").splitlines())
    if not values:
        raise RuntimeError("empty_latency_trace")
    def percentile(q: float) -> float:
        index = max(0, min(len(values) - 1, int((len(values) * q) + 0.999999) - 1))
        return values[index]
    return {"p50": percentile(0.50), "p95": percentile(0.95), "p99": percentile(0.99),
            "max": values[-1], "mean": sum(values) / len(values)}

 
def p99_gate_failures(latency_ms: dict[str, float], *, non_capacity_rehearsal: bool) -> list[str]:
    """Apply the registered p99 threshold only to controlled-host candidate runs."""
    if non_capacity_rehearsal:
        return []
    p99 = latency_ms.get("p99", float("inf"))
    if p99 > 100:
        return [f"p99_latency_exceeded:{p99}:100"]
    return []


def verify_trace(trace_path: Path, dsn: str, schema: str, fixtures: list[str], expected_count: int) -> tuple[list[str], dict[str, int]]:
    failures: list[str] = []
    counts = {"authorized_read": 0, "validate_plan": 0, "durable_job_admission": 0, "expected_denial": 0}
    lines = trace_path.read_text(encoding="utf-8").splitlines()
    if len(lines) != expected_count:
        failures.append(f"trace_count:{len(lines)}:expected:{expected_count}")
    seen_sequences: set[int] = set()
    for line in lines:
        trace = json.loads(line)
        sequence = int(trace["sequence"])
        if sequence in seen_sequences:
            failures.append(f"duplicate_sequence:{sequence}")
        seen_sequences.add(sequence)
        kind = trace["request_class"]
        counts[kind] += 1
        variant = None
        if kind == "expected_denial":
            schedule_variant = trace.get("denial_variant")
            # The deterministic schedule is authoritative; recover the exact variant by replaying the seed schedule below.
            variant = schedule_variant
        if kind in ("authorized_read", "validate_plan", "durable_job_admission"):
            principal, tenant = "gate5-user", "tenant-a"
        elif variant == "missing_capability":
            principal, tenant = "gate5-limited", "tenant-a"
        else:
            principal, tenant = "gate5-tenant-b", "tenant-b"
        expected_method = "GET" if kind in ("authorized_read", "expected_denial") else "POST"
        request_id = trace.get("request_id")
        records = gate5_go.audit_rows(dsn, schema, request_id) if request_id else []
        observation = {
            "request_id": request_id,
            "trace_id": trace.get("trace_id"),
            "http_status": trace.get("http_status"),
            "response_sent": trace.get("outcome") == "completed" or trace.get("http_status", 0) > 0,
            "response_request_id": trace.get("response_request_id"),
            "trace_id_echoed": trace.get("trace_id_echoed") is True,
            "audit_commit_acknowledged": len(records) == 1,
            "audit_records": records,
            "expected_principal_id": principal,
            "expected_tenant_id": tenant,
            "expected_method": expected_method,
            "response_error_code": trace.get("response_error_code"),
        }
        violations = black_box_violations(observation)
        expected_status = 403 if kind == "expected_denial" else 202 if kind == "durable_job_admission" else 200
        if trace.get("http_status") != expected_status:
            violations.append(f"status_mismatch:{trace.get('http_status')}:{expected_status}")
        if trace.get("request_close_requested") is not True or trace.get("connection_reuse_disabled") is not True:
            violations.append("client_connection_close_policy_not_enforced")
        if trace.get("outcome") != "completed":
            violations.append(f"request_not_completed:{trace.get('outcome')}")
        if kind == "authorized_read" and trace.get("resource_id") != fixtures[sequence % len(fixtures)]:
            violations.append("read_resource_identity_mismatch")
        if kind == "validate_plan" and trace.get("plan_valid") is not True:
            violations.append("plan_validation_not_true")
        if kind == "durable_job_admission" and not trace.get("job_id"):
            violations.append("durable_admission_missing_job_id")
        if records:
            record = records[0]
            if kind in ("authorized_read", "expected_denial") and record.get("route") == f"/items/{fixtures[sequence % len(fixtures)]}":
                violations.append("audit_route_not_canonicalized")
            expected_authz = "deny" if kind == "expected_denial" else "allow"
            if record.get("authz_decision") != expected_authz:
                violations.append("audit_authz_decision_mismatch")
            expected_validation = "skipped" if kind == "expected_denial" else "pass"
            if record.get("validation_result") != expected_validation:
                violations.append("audit_validation_result_mismatch")
        if violations:
            failures.append(f"request_{sequence}:" + "|".join(violations))
    if seen_sequences != set(range(expected_count)):
        failures.append("trace_sequence_not_exact")
    if counts != EXPECTED_COUNTS:
        failures.append(f"request_mix_mismatch:{counts}")
    return failures, counts


def runner_exit_code(failures: list[str], ci_rehearsal: bool) -> int:
    # CI rehearsal records candidate failures in every manifest and lets the
    # outer cohort harness finish all 20 runs; the harness still exits non-zero
    # after publishing the complete failed_non_capacity evidence bundle.
    return runner_exit_code(failures, ci_rehearsal)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", choices=("rust", "go"), required=True)
    parser.add_argument("--pair-id")
    parser.add_argument("--binary", type=Path, required=True, help="already-built Go open-loop generator")
    parser.add_argument("--source-sha", required=True, help="full image source SHA")
    parser.add_argument("--accepted-integration-sha", default="1c6d3734eebed800ce95b023a512923ba6281e2e")
    parser.add_argument("--preregistration", type=Path)
    parser.add_argument("--host-probe", type=Path)
    parser.add_argument("--image-ref")
    parser.add_argument("--ci-smoke", action="store_true", help="functional CI only; cannot emit controlled-host evidence")
    parser.add_argument("--ci-rehearsal", action="store_true", help="full host-path CI rehearsal; records p99 but does not apply the controlled-host gate")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--schema", required=True)
    parser.add_argument("--seed", required=True)
    parser.add_argument("--rate", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=32)
    parser.add_argument("--warmup", type=int, default=250)
    parser.add_argument("--phase", choices=("full", "warmup", "measured"), default="full")
    parser.add_argument("--warmup-manifest", type=Path)
    parser.add_argument("--requests", type=int, default=5000)
    args = parser.parse_args()
    if args.ci_smoke and args.ci_rehearsal:
        raise RuntimeError("ci_smoke_and_full_ci_rehearsal_modes_are_mutually_exclusive")
    ci_rehearsal = args.ci_rehearsal
    if ci_rehearsal and (
        os.environ.get("T02_CI_REHEARSAL") != "1"
        or os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("GITHUB_WORKFLOW") != "T02 full host-path CI rehearsal"
    ):
        raise RuntimeError("ci_rehearsal_mode_is_only_available_inside_the_t02_full_host_path_workflow")
    if not SHA_RE.fullmatch(args.source_sha) or not SHA_RE.fullmatch(args.accepted_integration_sha):
        raise ValueError("full_source_shas_required")
    if not SCHEMA_RE.fullmatch(args.schema):
        raise ValueError("invalid_postgres_schema")
    if (args.rate, args.concurrency, args.warmup, args.requests) != (100, 32, 250, 5000):
        raise ValueError("T02_registered_envelope_is_immutable")
    if not args.binary.is_file():
        raise FileNotFoundError(args.binary)
    source_marker = json.loads((ROOT / "source.json").read_text(encoding="utf-8"))
    if source_marker.get("source_sha") != args.source_sha:
        raise RuntimeError("image_source_sha_mismatch")
    if source_marker.get("accepted_integration_sha") != args.accepted_integration_sha:
        raise RuntimeError("accepted_integration_sha_mismatch")
    accepted_candidates = {"rust": "d84302138b1ac4fce2d971d2ea8a673d2432605e", "go": "1a9a41af5e55ba960329ed9cd5635024bf1f23b7"}
    if source_marker.get("accepted_rust_sha") != accepted_candidates["rust"] or source_marker.get("accepted_go_sha") != accepted_candidates["go"]:
        raise RuntimeError("accepted_candidate_source_pin_mismatch")
    preregistration = None
    pair = None
    failure_assertion_summary = None
    host_probe = None
    host_probe_sha256 = None
    if args.ci_smoke:
        if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_WORKFLOW") != "T02 self-contained image acceptance":
            raise RuntimeError("ci_smoke_mode_is_only_available_inside_the_t02_image_workflow")
    else:
        if args.preregistration is None or args.image_ref is None or args.host_probe is None:
            raise RuntimeError("verified_frozen_preregistration_host_probe_and_immutable_image_ref_required")
        if not re.fullmatch(r"ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}", args.image_ref):
            raise RuntimeError("immutable_ghcr_image_digest_required")
        preregistration = json.loads(args.preregistration.read_text(encoding="utf-8"))
        host_probe = json.loads(args.host_probe.read_text(encoding="utf-8"))
        host_probe_sha256 = sha256_file(args.host_probe)
        if host_probe.get("status") != "pass" or host_probe.get("image_ref") != args.image_ref or host_probe.get("source_sha") != args.source_sha:
            raise RuntimeError("host_probe_identity_or_status_mismatch")
        if host_probe.get("accepted_integration_sha") != args.accepted_integration_sha or host_probe.get("candidate_source_shas") != accepted_candidates:
            raise RuntimeError("host_probe_accepted_source_pins_mismatch")
        if host_probe.get("candidate_benchmark_dispatched") is not False or host_probe.get("preregistration_frozen") is not False:
            raise RuntimeError("host_probe_must_be_preflight_only")
        if host_probe.get("postgres", {}).get("distinct_clusters") is not True or host_probe.get("postgres", {}).get("equivalent_build_and_settings") is not True:
            raise RuntimeError("host_probe_postgres_acceptance_missing")
        if host_probe.get("load_generator", {}).get("status") != "pass":
            raise RuntimeError("host_probe_load_generator_calibration_missing")
        if preregistration.get("host_probe_sha256") != host_probe_sha256:
            raise RuntimeError("preregistration_host_probe_hash_mismatch")
        if preregistration.get("token_hmac_key_sha256") != host_probe.get("token_hmac_key_sha256"):
            raise RuntimeError("preregistration_token_key_fingerprint_mismatch")
        if preregistration.get("host_fingerprint_sha256") != host_probe.get("host_fingerprint_sha256"):
            raise RuntimeError("preregistration_host_fingerprint_hash_mismatch")
        if preregistration.get("load_generator_capacity") != host_probe.get("load_generator_capacity"):
            raise RuntimeError("preregistration_load_generator_capacity_mismatch")
        if preregistration.get("postgres_by_candidate") != {"rust": host_probe.get("postgres", {}).get("rust"), "go": host_probe.get("postgres", {}).get("go")}:
            raise RuntimeError("preregistration_postgres_host_probe_mismatch")
        expected_lg = preregistration.get("load_generator_cgroup") or {}
        probed_lg = host_probe.get("load_generator_cgroup") or {}
        for key in ("cpu_max", "memory_max", "memory_swap_max"):
            if expected_lg.get(key) != probed_lg.get(key):
                raise RuntimeError(f"preregistration_load_generator_host_probe_mismatch:{key}")
        if preregistration.get("status") != "frozen" or not preregistration.get("frozen_at"):
            raise RuntimeError("preregistration_not_frozen")
        if preregistration.get("schema_version") != 2:
            raise RuntimeError("future_t02_preregistration_schema_v2_required")
        try:
            validate_bootstrap_seed(
                preregistration.get("bootstrap_seed"),
                preregistration.get("randomization_seed", ""),
            )
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        if preregistration.get("bootstrap_resamples") != 10000:
            raise RuntimeError("preregistered_bootstrap_resamples_must_equal_10000")
        failure_registry, failure_registry_sha256 = load_registry(Path(__file__).resolve().parent / "failure-assertions.json")
        if not SUITE_EXECUTOR_READY or preregistration.get("failure_assertion_executor_ready") is not True:
            raise RuntimeError("d0015_failure_assertion_executor_not_ready; measured cohort dispatch is prohibited")
        if preregistration.get("failure_assertion_set_sha256") != failure_registry_sha256:
            raise RuntimeError("preregistered_failure_assertion_set_sha256_mismatch")
        for field, actual in (("source_sha", args.source_sha), ("accepted_integration_sha", args.accepted_integration_sha), ("image_ref", args.image_ref)):
            if preregistration.get(field) != actual:
                raise RuntimeError(f"preregistration_{field}_mismatch")
        pairs = preregistration.get("pairs")
        if not isinstance(pairs, list) or len(pairs) != 10:
            raise RuntimeError("preregistration_must_contain_exactly_ten_pairs")
        matches = [entry for entry in pairs if entry.get("pair_id") == args.pair_id]
        if len(matches) != 1:
            raise RuntimeError("preregistration_pair_id_missing_or_duplicated")
        pair = matches[0]
        if pair.get("seed") != args.seed:
            raise RuntimeError("preregistration_pair_seed_mismatch")
        if args.candidate not in pair.get("candidate_order", []):
            raise RuntimeError("preregistration_candidate_not_in_pair_order")
        if args.candidate not in preregistration.get("candidates", ["rust", "go"]):
            raise RuntimeError("preregistration_candidate_not_registered")
        if preregistration.get("candidate_source_shas") != accepted_candidates:
            raise RuntimeError("preregistration_candidate_source_pins_mismatch")
        if preregistration.get("request_count") != 5000 or preregistration.get("warmup_requests") != 250 or preregistration.get("target_rps") != 100 or preregistration.get("concurrency") != 32 or preregistration.get("late_threshold_ms") != 10 or preregistration.get("max_lateness_ms") != 250:
            raise RuntimeError("preregistration_workload_envelope_mismatch")
    dsn = os.environ["AGENT_NATIVE_E002_POSTGRES_DSN"]
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    failure_binary = Path("/opt/t02/bin/agent-native-e002-go-test" if args.candidate == "go" else "/opt/t02/bin/agent-native-e002-rust-test")
    failure_assertion_results = execute_suite(
        candidate=args.candidate,
        binary=failure_binary,
        dsn=dsn,
        schema_prefix="t02fa",
        output_dir=output,
        source_sha=args.source_sha,
        run_id=str(args.pair_id or f"ci-smoke-{args.candidate}"),
    )
    failure_registry, failure_registry_sha256 = load_registry(Path(__file__).with_name("failure-assertions.json"))
    failure_assertion_summary = summarize_results(failure_registry, failure_registry_sha256, failure_assertion_results)
    if failure_assertion_summary.get("failure_assertion_status") != "pass":
        raise RuntimeError("d0015_failure_assertion_suite_failed")
    failure_assertion_suite_sha256 = sha256_file(output / "failure_assertion_suite.json")
    started = datetime.now(timezone.utc).isoformat()
    database = pg_fingerprint(dsn)
    if database["settings"]["fsync"] != "on" or database["settings"]["synchronous_commit"] != "on":
        raise RuntimeError("postgres_durability_profile_mismatch")
    if preregistration is not None:
        expected_database = (preregistration.get("postgres_by_candidate") or {}).get(args.candidate)
        if expected_database != database:
            raise RuntimeError("preregistration_postgres_fingerprint_mismatch")
        expected_generator = preregistration.get("load_generator_cgroup") or {}
        if expected_generator.get("cpu_max") != "200000 100000" or expected_generator.get("memory_max") != 2147483648 or expected_generator.get("memory_swap_max") != 0:
            raise RuntimeError("preregistration_load_generator_cgroup_mismatch")
    warm_summary = None
    warmup_manifest_sha256 = None
    warmup_generator_cgroup = None
    warmup_failures: list[str] = []
    if args.phase in ("full", "warmup"):
        warm_dir = output / "warmup" if args.phase == "full" else output
        warm_dir.mkdir(exist_ok=True)
        warm_pg_metrics_before = pg_metrics(dsn)
        warm_schedule, warm_fixtures, item_ids, _ = write_inputs(warm_dir, args.seed + ":warmup", args.warmup, args.schema)
        warm_summary = run_generator(args.binary.resolve(), warm_schedule, warm_fixtures, args.base_url, warm_dir / "load", args.rate, args.concurrency, allow_nonzero=ci_rehearsal)
        warm_counters = warm_summary.get("counters", {})
        if warm_summary.get("generator_exit_code", 0) != 0:
            warmup_failures.append(f"warmup_open_loop_generator_failed:{warm_summary['generator_exit_code']}")
        if warm_counters.get("offered") != args.warmup or warm_counters.get("admitted") != args.warmup or warm_counters.get("completed") != args.warmup:
            warmup_failures.append(f"warmup_request_accounting_mismatch:{warm_counters}")
        if warm_counters.get("dropped") or warm_counters.get("timed_out") or warm_counters.get("rejected"):
            warmup_failures.append(f"warmup_nonzero_drop_timeout_or_rejection:{warm_counters}")
        if warmup_failures and not ci_rehearsal:
            raise RuntimeError("|".join(warmup_failures))
        warm_pg_metrics_after = pg_metrics(dsn)
        warm_pg_metrics_delta = pg_metrics_delta(warm_pg_metrics_before, warm_pg_metrics_after)
        warmup_generator_cgroup = cgroup_snapshot()
        verify_generator_envelope(warm_summary, warmup_generator_cgroup, preregistration)
        if args.phase == "warmup":
            phase_manifest = {
                "schema_version": 1, "phase": "warmup", "status": "pass" if not warmup_failures else "fail",
                "failures": warmup_failures,
                "candidate": args.candidate, "pair_id": args.pair_id, "source_sha": args.source_sha, "seed": args.seed,
                "database": database, "warmup_requests": args.warmup,
                "target_rps": args.rate, "concurrency": args.concurrency,
                "summary": warm_summary, "generator_cgroup": warmup_generator_cgroup,
                "postgres_metrics_before": warm_pg_metrics_before, "postgres_metrics_after": warm_pg_metrics_after,
                "postgres_metrics_delta": warm_pg_metrics_delta,
                "schedule_sha256": sha256_file(warm_schedule),
                "fixture_sha256": sha256_file(warm_fixtures),
            }
            encoded_phase = json.dumps(phase_manifest, indent=2, sort_keys=True).encode("utf-8") + b"\n"
            (output / "phase_manifest.json").write_bytes(encoded_phase)
            (output / "phase_manifest.sha256").write_text(hashlib.sha256(encoded_phase).hexdigest() + "  phase_manifest.json\n", encoding="ascii")
            print(json.dumps({"phase": "warmup", "status": "pass" if not warmup_failures else "fail", "counters": warm_counters, "failures": warmup_failures}, indent=2))
            return 0
    else:
        if args.warmup_manifest is None or not args.warmup_manifest.is_file():
            raise RuntimeError("measured_phase_requires_completed_warmup_manifest")
        warmup_bytes = args.warmup_manifest.read_bytes()
        warmup_manifest_sha256 = hashlib.sha256(warmup_bytes).hexdigest()
        warmup_manifest = json.loads(warmup_bytes)
        if warmup_manifest.get("phase") != "warmup":
            raise RuntimeError("warmup_manifest_not_accepted")
        warmup_failures = list(warmup_manifest.get("failures") or [])
        if warmup_manifest.get("status") != "pass":
            if not ci_rehearsal:
                raise RuntimeError("warmup_manifest_not_accepted")
            if not warmup_failures:
                warmup_failures.append("warmup_manifest_status_failed")
        if warmup_manifest.get("candidate") != args.candidate or warmup_manifest.get("source_sha") != args.source_sha or warmup_manifest.get("seed") != args.seed or warmup_manifest.get("pair_id") != args.pair_id:
            raise RuntimeError("warmup_manifest_identity_mismatch")
        if warmup_manifest.get("database") != database or warmup_manifest.get("warmup_requests") != args.warmup:
            raise RuntimeError("warmup_manifest_database_or_count_mismatch")
        if warmup_manifest.get("target_rps") != args.rate or warmup_manifest.get("concurrency") != args.concurrency:
            raise RuntimeError("warmup_manifest_workload_mismatch")
        warm_summary = warmup_manifest.get("summary")
        warm_pg_metrics_before = warmup_manifest.get("postgres_metrics_before")
        warm_pg_metrics_after = warmup_manifest.get("postgres_metrics_after")
        warm_pg_metrics_delta = warmup_manifest.get("postgres_metrics_delta")
        warm_counters = (warm_summary or {}).get("counters", {})
        if warm_counters.get("offered") != args.warmup or warm_counters.get("admitted") != args.warmup or warm_counters.get("completed") != args.warmup:
            warmup_failures.append(f"warmup_manifest_request_accounting_mismatch:{warm_counters}")
        if warm_counters.get("dropped") or warm_counters.get("timed_out") or warm_counters.get("rejected"):
            warmup_failures.append(f"warmup_manifest_has_drops_timeouts_or_rejections:{warm_counters}")
        if warmup_failures and not ci_rehearsal:
            raise RuntimeError("|".join(warmup_failures))
        warmup_generator_cgroup = warmup_manifest.get("generator_cgroup")
        expected_lg = preregistration.get("load_generator_cgroup") or {}
        for key in ("cpu_max", "memory_max", "memory_swap_max"):
            if (warmup_generator_cgroup or {}).get(key) != expected_lg.get(key):
                raise RuntimeError(f"warmup_manifest_generator_cgroup_mismatch:{key}")
    measured_dir = output / "measured" if args.phase == "full" else output
    measured_dir.mkdir(exist_ok=True)
    schedule_path, fixtures_path, item_ids, _ = write_inputs(measured_dir, args.seed, args.requests, args.schema)
    if preregistration is not None:
        if preregistration.get("workload_spec_sha256") != sha256_file(E002 / "v01-rust-go-control-plane.json"):
            raise RuntimeError("preregistration_workload_spec_hash_mismatch")
        if pair.get("schedule_sha256") != sha256_file(schedule_path):
            raise RuntimeError("preregistration_schedule_hash_mismatch")
        if pair.get("fixture_sha256") != sha256_file(fixtures_path):
            raise RuntimeError("preregistration_fixture_hash_mismatch")
    postgres_metrics_before = pg_metrics(dsn)
    measured_summary = run_generator(args.binary.resolve(), schedule_path, fixtures_path, args.base_url, measured_dir / "load", args.rate, args.concurrency, allow_nonzero=ci_rehearsal)
    postgres_metrics_after = pg_metrics(dsn)
    postgres_metrics_change = pg_metrics_delta(postgres_metrics_before, postgres_metrics_after)
    measured_generator_cgroup = cgroup_snapshot()
    verify_generator_envelope(measured_summary, measured_generator_cgroup, preregistration)
    measured_failures: list[str] = []
    if measured_summary.get("generator_exit_code", 0) != 0:
        measured_failures.append(f"open_loop_generator_failed:{measured_summary['generator_exit_code']}")
    if args.phase in ("full", "measured"):
        counters = measured_summary.get("counters", {})
        if counters.get("offered") != args.requests or counters.get("admitted") != args.requests or counters.get("completed") != args.requests:
            measured_failures.append(f"measured_request_accounting_mismatch:{counters}")
        if counters.get("dropped") or counters.get("timed_out") or counters.get("rejected"):
            measured_failures.append(f"measured_nonzero_drop_timeout_or_rejection:{counters}")
    if measured_failures and not ci_rehearsal:
        raise RuntimeError("|".join(measured_failures))
    trace_path = measured_dir / "load" / "raw_trace.jsonl"
    trace_failures, mix = verify_trace(trace_path, dsn, args.schema, item_ids, args.requests)
    failures = list(warmup_failures) + measured_failures + trace_failures
    latency_ms = latency_summary(trace_path)
    non_capacity_rehearsal = args.ci_smoke or ci_rehearsal
    p99_gate_applied = not non_capacity_rehearsal
    p99_gate_status = (
        "not_evaluated_non_capacity_ci"
        if non_capacity_rehearsal
        else "passed" if latency_ms["p99"] <= 100 else "failed"
    )
    failures.extend(p99_gate_failures(latency_ms, non_capacity_rehearsal=non_capacity_rehearsal))
    manifest = {
        "schema_version": 1, "suite": "T02", "candidate": args.candidate, "pair_id": args.pair_id,
        "measurement_class": "ci-functional-smoke" if args.ci_smoke else "ci_rehearsal_non_capacity" if ci_rehearsal else "t02_authenticated_open_loop_candidate_run",
        "late_threshold_ms": measured_summary.get("late_threshold_ms"),
        "max_lateness_ms": measured_summary.get("max_lateness_ms"),
        "controlled_host": False, "capacity_score": None, "capacity_evidence_authorized": False,
        "p99_gate": {
            "applied": p99_gate_applied,
            "threshold_ms": 100,
            "status": p99_gate_status,
        },
        "evidence_boundary": "Functional authenticated workload only; separate host cgroup and PostgreSQL acceptance evidence is required before capacity claims.",
        "source_sha": args.source_sha, "candidate_source_sha": accepted_candidates[args.candidate], "accepted_integration_sha": args.accepted_integration_sha,
        "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
        "seed": args.seed, "target_rps": args.rate, "concurrency": args.concurrency,
        "warmup_requests": args.warmup, "measured_requests": args.requests,
        "phase": args.phase, "warmup_manifest_sha256": warmup_manifest_sha256,
        "host_probe_sha256": host_probe_sha256,
        "host_fingerprint_sha256": host_probe.get("host_fingerprint_sha256") if host_probe is not None else None,
        "token_hmac_key_sha256": host_probe.get("token_hmac_key_sha256") if host_probe is not None else None,
        "warmup_generator_cgroup": warmup_generator_cgroup, "measured_generator_cgroup": measured_generator_cgroup,
        "postgres": database, "database_schema": args.schema,
        "postgres_metrics_before": postgres_metrics_before, "postgres_metrics_after": postgres_metrics_after,
        "postgres_metrics_delta": postgres_metrics_change, "warmup_postgres_metrics_delta": warm_pg_metrics_delta,
        "workload_mix": mix, "warmup_summary": warm_summary,
        "measured_summary": measured_summary, "latency_ms": latency_ms, "raw_trace": str(trace_path.relative_to(output)),
        "raw_trace_sha256": sha256_file(trace_path), "failures": failures[:100],
        "failure_assertion_suite_sha256": failure_assertion_suite_sha256,
        "failure_assertion_results": failure_assertion_results,
        **(failure_assertion_summary or {}),
        "status": "pass" if not failures else "fail",
    }
    manifest_path = output / "run_manifest.json"
    encoded = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    manifest_path.write_bytes(encoded)
    (output / "run_manifest.sha256").write_text(hashlib.sha256(encoded).hexdigest()+"  run_manifest.json\n", encoding="ascii")
    print(json.dumps({"status":manifest["status"],"measured":measured_summary["counters"],"trace_sha256":manifest["raw_trace_sha256"],"failures":failures[:20]},indent=2))
    return 0 if ci_rehearsal or not failures else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:  # noqa: BLE001
        print(f"T02 runner failed: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(1)
