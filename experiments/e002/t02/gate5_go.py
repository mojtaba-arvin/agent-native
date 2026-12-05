#!/usr/bin/env python3
"""Live black-box Gate 5 conformance for the Go/net/http v0.1 candidate.

This is a functional conformance run, not a capacity benchmark or a controlled-host
measurement. It starts the exact candidate binary against an isolated PostgreSQL
schema, executes the registered 5,000-request mix, and records only test identities,
request metadata, response hashes, and committed audit evidence.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import os
import platform
import random
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
E002 = ROOT / "experiments" / "e002"
sys.path.insert(0, str(E002))
sys.path.insert(0, str(E002 / "t16"))

from tokens import issue_token  # noqa: E402
from v01_conformance import assert_black_box_conformant  # noqa: E402
from v01_workload import generate_schedule, load_spec  # noqa: E402

KEY_HEX = bytes(range(32)).hex()
TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
PORT = 8080
CONCURRENCY = 32
REQUEST_COUNT = 5000
SEED = "gate5-go-attempt1-20261203"
SCHEMA_RE = re.compile(r"[a-z][a-z0-9_]{0,62}\Z")
_thread_local = threading.local()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def db_connect(dsn: str):
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(dsn, autocommit=True, row_factory=dict_row)


def thread_db(dsn: str):
    connection = getattr(_thread_local, "connection", None)
    if connection is None or connection.closed:
        connection = db_connect(dsn)
        _thread_local.connection = connection
    return connection


def query_one(dsn: str, statement: str, params: tuple = ()):
    with db_connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute(statement, params)
            return cursor.fetchone()


def audit_rows(dsn: str, schema: str, request_id: str) -> list[dict[str, Any]]:
    from psycopg import sql

    connection = thread_db(dsn)
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL("SELECT * FROM {}.{} WHERE request_id = %s").format(
                sql.Identifier(schema), sql.Identifier("e002_v01_audit")
            ),
            (uuid.UUID(request_id),),
        )
        rows = cursor.fetchall()
    output = []
    for row in rows:
        record = dict(row)
        timestamp = record.get("audit_written_at")
        if hasattr(timestamp, "isoformat"):
            record["audit_written_at"] = timestamp.isoformat()
        record["request_id"] = str(record.get("request_id"))
        record["committed"] = True
        output.append(record)
    return output


def seed_items(dsn: str, schema: str, count: int = 250) -> list[str]:
    from psycopg import sql

    item_ids = [str(uuid.UUID(int=i + 1)) for i in range(count)]
    now_ms = int(time.time() * 1000)
    with db_connect(dsn) as connection:
        with connection.cursor() as cursor:
            statement = sql.SQL(
                "INSERT INTO {}.e002_v01_items (item_id, tenant_id, name, created_at) "
                "VALUES (%s::uuid, %s, %s, %s) ON CONFLICT (item_id) DO NOTHING"
            ).format(sql.Identifier(schema))
            cursor.executemany(
                statement,
                [(item_id, TENANT_A, f"gate5-fixture-{index:04d}", now_ms + index)
                 for index, item_id in enumerate(item_ids)],
            )
    return item_ids


def token(principal: str, tenant: str, grants: list[tuple[str, str, int | None, int]]) -> str:
    return issue_token(KEY_HEX, principal, tenant, grants, ttl_seconds=900)


def tokens() -> dict[str, tuple[str, str, str]]:
    user_grants = [
        ("items.read", "/items", None, 0),
        ("items.create", "/items", None, 0),
        ("contracts.plan", "/control/validate-plan", None, 0),
        ("jobs.submit", "/items/rebuild", None, 0),
        ("jobs.read", "/jobs", None, 0),
        ("jobs.cancel", "/jobs", None, 0),
    ]
    worker_grants = [
        ("jobs.submit", "/jobs", None, 0),
        ("jobs.stop", "/jobs", None, 0),
    ]
    return {
        "user": (token("gate5-user", TENANT_A, user_grants), "gate5-user", TENANT_A),
        "limited": (
            token("gate5-limited", TENANT_A, [("contracts.plan", "/control/validate-plan", None, 0)]),
            "gate5-limited", TENANT_A,
        ),
        "tenant_b": (
            token("gate5-tenant-b", TENANT_B, [("items.read", "/items", None, 0)]),
            "gate5-tenant-b", TENANT_B,
        ),
        "worker": (token("gate5-go-worker", TENANT_A, worker_grants), "gate5-go-worker", TENANT_A),
    }


def error_code(body: dict[str, Any]) -> str | None:
    error = body.get("error")
    if isinstance(error, dict):
        value = error.get("code")
        return value if isinstance(value, str) else None
    for key in ("error_code", "code"):
        value = body.get(key)
        if isinstance(value, str):
            return value
    return None


def http_call(
    method: str,
    path: str,
    bearer: str,
    trace_id: str,
    body: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> tuple[int, dict[str, str], bytes, dict[str, Any], float]:
    headers = {
        "Authorization": f"Bearer {bearer}",
        "Accept": "application/json",
        "X-Trace-ID": trace_id,
        "Connection": "close",
    }
    encoded = None
    if body is not None:
        encoded = canonical_json(body)
        headers["Content-Type"] = "application/json"
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=20)
    started = time.perf_counter()
    try:
        connection.request(method, path, body=encoded, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        elapsed = (time.perf_counter() - started) * 1000
        response_headers = {key.lower(): value for key, value in response.getheaders()}
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = {}
        if not isinstance(parsed, dict):
            parsed = {}
        return response.status, response_headers, raw, parsed, elapsed
    finally:
        connection.close()


def wait_ready(process: subprocess.Popen, log_path: Path, timeout_seconds: int = 45) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error = "not_started"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"candidate_exited_before_ready:{process.returncode};log={log_path}")
        connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)
        try:
            connection.request("GET", "/health", headers={"Connection": "close"})
            response = connection.getresponse()
            response.read()
            if response.status == 200:
                return
            last_error = f"health_status_{response.status}"
        except Exception as error:  # noqa: BLE001
            last_error = type(error).__name__
        finally:
            connection.close()
        time.sleep(0.25)
    raise TimeoutError(f"candidate_health_timeout:{last_error};log={log_path}")


def response_ids(path: str, data: dict[str, Any]) -> tuple[str | None, str | None]:
    """Separate item resource IDs from durable job IDs in route responses."""
    if path == "/items/rebuild" or path.startswith("/jobs/"):
        return data.get("job_id") or data.get("id"), data.get("item_id")
    return data.get("job_id"), data.get("item_id") or data.get("id")


def observe_request(
    *,
    dsn: str,
    schema: str,
    sequence: int,
    request_class: str,
    method: str,
    path: str,
    bearer: str,
    principal: str,
    tenant: str,
    expected_status: int,
    body: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    denial_variant: str | None = None,
) -> dict[str, Any]:
    trace_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{SEED}:{sequence}:{request_class}"))
    status, headers, raw, parsed, latency_ms = http_call(
        method, path, bearer, trace_id, body, idempotency_key
    )
    request_id = headers.get("x-request-id")
    response_request_id = parsed.get("request_id")
    echoed_trace = headers.get("x-trace-id") == trace_id
    records = audit_rows(dsn, schema, request_id) if request_id else []
    observation = {
        "request_id": request_id,
        "trace_id": trace_id,
        "http_status": status,
        "response_sent": True,
        "response_request_id": response_request_id,
        "trace_id_echoed": echoed_trace,
        "audit_commit_acknowledged": len(records) == 1,
        "audit_records": records,
        "expected_principal_id": principal,
        "expected_tenant_id": tenant,
        "expected_method": method,
        "response_error_code": error_code(parsed),
    }
    violations = []
    try:
        assert_black_box_conformant(observation)
    except AssertionError as error:
        violations.append(str(error))
    if status != expected_status:
        violations.append(f"unexpected_http_status:{status}:expected:{expected_status}")
    if headers.get("connection", "").lower() != "close":
        violations.append("connection_header_must_be_close")
    record = records[0] if len(records) == 1 else {}
    if record and path.startswith("/items/") and path != "/items/rebuild" and record.get("route") == path:
        violations.append("audit_route_must_be_canonical_template")
    data = parsed.get("data") if isinstance(parsed.get("data"), dict) else {}
    job_id, resource_id = response_ids(path, data)
    return {
        "sequence": sequence,
        "request_class": request_class,
        "denial_variant": denial_variant,
        "method": method,
        "path": path,
        "principal_id": principal,
        "tenant_id": tenant,
        "request_id": request_id,
        "trace_id": trace_id,
        "http_status": status,
        "expected_http_status": expected_status,
        "error_code": error_code(parsed),
        "audit_row_count": len(records),
        "audit_commit_acknowledged": len(records) == 1,
        "audit_record": record,
        "response_sha256": sha256_bytes(raw),
        "latency_ms": round(latency_ms, 3),
        "job_id": job_id,
        "resource_id": resource_id,
        "plan_valid": data.get("valid"),
        "violations": violations,
        "passed": not violations,
    }


def schedule_request(
    item: dict[str, Any],
    item_ids: list[str],
    auth: dict[str, tuple[str, str, str]],
    dsn: str,
    schema: str,
) -> dict[str, Any]:
    sequence = item["sequence"]
    request_class = item["request_class"]
    fixture_id = item_ids[sequence % len(item_ids)]
    if request_class == "authorized_read":
        bearer, principal, tenant = auth["user"]
        trace = observe_request(
            dsn=dsn, schema=schema, sequence=sequence, request_class=request_class,
            method="GET", path=f"/items/{fixture_id}", bearer=bearer,
            principal=principal, tenant=tenant, expected_status=200,
        )
        if trace.get("resource_id") != fixture_id:
            trace["violations"].append("authorized_read_returned_wrong_item")
            trace["passed"] = False
        return trace
    if request_class == "validate_plan":
        bearer, principal, tenant = auth["user"]
        trace = observe_request(
            dsn=dsn, schema=schema, sequence=sequence, request_class=request_class,
            method=item["method"], path=item["path"], body=item["body"],
            bearer=bearer, principal=principal, tenant=tenant, expected_status=200,
        )
        if trace.get("plan_valid") is not True:
            trace["violations"].append("plan_validation_not_true")
            trace["passed"] = False
        return trace
    if request_class == "durable_job_admission":
        bearer, principal, tenant = auth["user"]
        key = f"gate5-go-{sequence:05d}"
        trace = observe_request(
            dsn=dsn, schema=schema, sequence=sequence, request_class=request_class,
            method="POST", path="/items/rebuild", body={},
            bearer=bearer, principal=principal, tenant=tenant,
            expected_status=202, idempotency_key=key,
        )
        if not trace.get("job_id"):
            trace["violations"].append("job_admission_missing_job_id")
            trace["passed"] = False
        return trace
    variant = item["denial_variant"]
    auth_key = "limited" if variant == "missing_capability" else "tenant_b"
    bearer, principal, tenant = auth[auth_key]
    return observe_request(
        dsn=dsn, schema=schema, sequence=sequence, request_class=request_class,
        method="GET", path=f"/items/{fixture_id}", bearer=bearer,
        principal=principal, tenant=tenant, expected_status=403,
        denial_variant=variant,
    )


def count_rows(dsn: str, schema: str, table: str, where: str = "", params: tuple = ()) -> int:
    if not SCHEMA_RE.fullmatch(schema) or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}\Z", table):
        raise ValueError("invalid_count_query_identifier")
    statement = f'SELECT COUNT(*) AS count FROM "{schema}"."{table}"'
    if where:
        statement += f" WHERE {where}"
    row = query_one(dsn, statement, params)
    return int(row["count"])


def wait_jobs_complete(dsn: str, schema: str, expected: int, timeout_seconds: int = 240) -> dict[str, int]:
    from psycopg import sql

    deadline = time.monotonic() + timeout_seconds
    last: dict[str, int] = {}
    statement = sql.SQL(
        "SELECT state, COUNT(*) AS count FROM {}.e002_jobs WHERE tenant_id = %s GROUP BY state"
    ).format(sql.Identifier(schema))
    while time.monotonic() < deadline:
        with db_connect(dsn) as connection:
            with connection.cursor() as cursor:
                cursor.execute(statement, (TENANT_A,))
                last = {row["state"]: int(row["count"]) for row in cursor.fetchall()}
        if last.get("completed", 0) >= expected:
            return last
        if any(state in last for state in ("failed", "cancelled")):
            if last.get("failed", 0) or last.get("cancelled", 0):
                raise AssertionError(f"job_terminal_failure:{last}")
        time.sleep(0.5)
    raise TimeoutError(f"jobs_did_not_complete:{last}:expected:{expected}")


def extra_request(
    *, dsn: str, schema: str, sequence: int, method: str, path: str,
    body: dict[str, Any] | None, bearer: str, principal: str, tenant: str,
    expected_status: int, idempotency_key: str | None = None,
) -> dict[str, Any]:
    return observe_request(
        dsn=dsn, schema=schema, sequence=sequence, request_class="out_of_mix_probe",
        method=method, path=path, body=body, bearer=bearer, principal=principal,
        tenant=tenant, expected_status=expected_status, idempotency_key=idempotency_key,
    )


def install_audit_failure(dsn: str, schema: str) -> None:
    with db_connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f'CREATE OR REPLACE FUNCTION "{schema}".gate5_fail_audit_fn() '
                "RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                "RAISE EXCEPTION 'gate5_audit_failure' USING ERRCODE = 'P0001'; "
                "END; $$"
            )
            cursor.execute(
                f'CREATE TRIGGER gate5_fail_audit BEFORE INSERT ON "{schema}".e002_v01_audit '
                f'FOR EACH ROW EXECUTE FUNCTION "{schema}".gate5_fail_audit_fn()'
            )


def remove_audit_failure(dsn: str, schema: str) -> None:
    with db_connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute(f'DROP TRIGGER IF EXISTS gate5_fail_audit ON "{schema}".e002_v01_audit')
            cursor.execute(f'DROP FUNCTION IF EXISTS "{schema}".gate5_fail_audit_fn()')


def database_snapshot(dsn: str, schema: str) -> dict[str, int]:
    return {
        "jobs": count_rows(dsn, schema, "e002_jobs"),
        "outbox": count_rows(dsn, schema, "e002_outbox"),
    }


def postgres_version(dsn: str) -> str:
    row = query_one(dsn, "SHOW server_version")
    return str(next(iter(row.values())))


def go_version() -> dict[str, str]:
    result = subprocess.run(["go", "version"], check=True, capture_output=True, text=True)
    return {"go": result.stdout.strip()}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--schema", default=os.environ.get("AGENT_NATIVE_E002_POSTGRES_SCHEMA", "e002_gate5_rust"))
    parser.add_argument("--request-count", type=int, default=REQUEST_COUNT)
    parser.add_argument("--seed", default=SEED)
    args = parser.parse_args()

    binary = Path(args.binary).resolve()
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=False)
    if not binary.is_file():
        raise FileNotFoundError(binary)
    if not SCHEMA_RE.fullmatch(args.schema):
        raise ValueError("invalid_postgres_schema")
    if args.request_count != 5000:
        raise ValueError("gate5_requires_exact_registered_5000_request_mix")

    dsn = os.environ["AGENT_NATIVE_E002_POSTGRES_DSN"]
    auth = tokens()
    spec_path = E002 / "v01-rust-go-control-plane.json"
    spec = load_spec()
    schedule = generate_schedule(args.request_count, seed=args.seed, spec=spec)
    schedule_bytes = canonical_json({"spec_id": spec["spec_id"], "seed": args.seed, "schedule": schedule})
    (output_dir / "request_schedule.json").write_bytes(schedule_bytes + b"\n")
    item_ids: list[str] = []
    traces: list[dict[str, Any]] = []
    failures: list[str] = []
    process: subprocess.Popen | None = None
    server_log = (output_dir / "server.log").open("w", encoding="utf-8")
    started_at = datetime.now(timezone.utc).isoformat()
    job_ids: list[tuple[str, str]] = []
    audit_failure_probe: dict[str, Any] | None = None
    extra_traces: list[dict[str, Any]] = []
    final_counts: dict[str, int] = {}
    process_exit_code: int | None = None

    try:
        environment = os.environ.copy()
        environment.update({
            "AGENT_NATIVE_E002_POSTGRES_SCHEMA": args.schema,
            "AGENT_NATIVE_TOKEN_HMAC_KEY_HEX": KEY_HEX,
            "AGENT_NATIVE_WORKER_BEARER_TOKEN": auth["worker"][0],
            "AGENT_NATIVE_BIND_ADDR": f"127.0.0.1:{PORT}",
                    })
        process = subprocess.Popen(
            [str(binary)], cwd=ROOT, env=environment,
            stdout=server_log, stderr=subprocess.STDOUT,
        )
        wait_ready(process, output_dir / "server.log")
        item_ids = seed_items(dsn, args.schema, 250)
        with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
            traces = list(executor.map(
                lambda item: schedule_request(item, item_ids, auth, dsn, args.schema),
                schedule,
            ))
        failures.extend(
            f"request_{trace['sequence']}:{'|'.join(trace['violations'])}"
            for trace in traces if not trace["passed"]
        )
        failures.extend(
            f"request_{trace['sequence']}:unexpected_status"
            for trace in traces if trace["http_status"] != trace["expected_http_status"]
        )
        class_counts = Counter(trace["request_class"] for trace in traces)
        expected_counts = {
            "authorized_read": 3000,
            "validate_plan": 1000,
            "durable_job_admission": 500,
            "expected_denial": 500,
        }
        if dict(class_counts) != expected_counts:
            failures.append(f"request_mix_mismatch:{dict(class_counts)}")

        job_traces = [trace for trace in traces if trace["request_class"] == "durable_job_admission"]
        job_ids = [
            (str(trace["job_id"]), f"gate5-go-{trace['sequence']:05d}")
            for trace in job_traces if trace.get("job_id")
        ]
        if len(job_ids) != 500:
            failures.append(f"job_admission_id_count:{len(job_ids)}:expected:500")

        first_job_id, first_job_key = job_ids[0]
        jobs_before_replay = database_snapshot(dsn, args.schema)["jobs"]
        user_token, user_principal, user_tenant = auth["user"]
        replay = extra_request(
            dsn=dsn, schema=args.schema, sequence=6001, method="POST",
            path="/items/rebuild", body={}, bearer=user_token,
            principal=user_principal, tenant=user_tenant, expected_status=202,
            idempotency_key=first_job_key,
        )
        extra_traces.append(replay)
        if str(replay.get("job_id")) != first_job_id:
            failures.append("job_idempotency_replay_changed_job_id")
        if replay.get("audit_record", {}).get("admission_outcome") != "replayed":
            failures.append("job_replay_audit_outcome_not_replayed")
        if database_snapshot(dsn, args.schema)["jobs"] != jobs_before_replay:
            failures.append("job_idempotency_replay_created_duplicate_job")

        before_failure = database_snapshot(dsn, args.schema)
        install_audit_failure(dsn, args.schema)
        try:
            audit_failure_probe = extra_request(
                dsn=dsn, schema=args.schema, sequence=6002, method="POST",
                path="/items/rebuild", body={}, bearer=user_token,
                principal=user_principal, tenant=user_tenant, expected_status=500,
                idempotency_key="gate5-go-audit-failure",
            )
            extra_traces.append(audit_failure_probe)
        finally:
            remove_audit_failure(dsn, args.schema)
        if audit_failure_probe.get("error_code") != "AUDIT_UNAVAILABLE":
            failures.append(f"audit_failure_code:{audit_failure_probe.get('error_code')}")
        if database_snapshot(dsn, args.schema) != before_failure:
            failures.append("audit_failure_did_not_rollback_job_and_outbox")

        retry = extra_request(
            dsn=dsn, schema=args.schema, sequence=6003, method="POST",
            path="/items/rebuild", body={}, bearer=user_token,
            principal=user_principal, tenant=user_tenant, expected_status=202,
            idempotency_key="gate5-go-audit-failure",
        )
        extra_traces.append(retry)
        retry_job_id = str(retry.get("job_id"))
        if not retry_job_id or retry_job_id == "None":
            failures.append("audit_failure_retry_did_not_admit_job")

        terminal = wait_jobs_complete(dsn, args.schema, 501)
        if terminal.get("completed") != 501:
            failures.append(f"completed_job_count:{terminal.get('completed')}:expected:501")
        final_counts = {
            "jobs": count_rows(dsn, args.schema, "e002_jobs"),
            "outbox": count_rows(dsn, args.schema, "e002_outbox"),
            "delivered_job_events": count_rows(
                dsn, args.schema, "e002_outbox",
                "operation_id = %s AND delivered_at IS NOT NULL", ("jobs.submit",),
            ),
            "worker_results": count_rows(dsn, args.schema, "e002_worker_job_results"),
            "projection_rows": count_rows(dsn, args.schema, "e002_v01_item_catalog_projection"),
            "rebuild_runs": count_rows(dsn, args.schema, "e002_v01_item_catalog_rebuild_runs"),
            "audit_rows": count_rows(dsn, args.schema, "e002_v01_audit"),
            "source_items": count_rows(dsn, args.schema, "e002_v01_items"),
        }
        if final_counts["jobs"] != 501 or final_counts["delivered_job_events"] != 501:
            failures.append(f"durable_job_outbox_counts:{final_counts}")
        if final_counts["worker_results"] != 501 or final_counts["rebuild_runs"] != 501:
            failures.append(f"durable_job_result_counts:{final_counts}")
        if final_counts["projection_rows"] != 501 * 250:
            failures.append(f"projection_row_count:{final_counts['projection_rows']}:expected:{501 * 250}")

        create_a = extra_request(
            dsn=dsn, schema=args.schema, sequence=6004, method="POST",
            path="/items", body={"name": "gate5-idempotency-a"},
            bearer=user_token, principal=user_principal, tenant=user_tenant,
            expected_status=201, idempotency_key="gate5-go-item-idempotency",
        )
        extra_traces.append(create_a)
        create_replay = extra_request(
            dsn=dsn, schema=args.schema, sequence=6005, method="POST",
            path="/items", body={"name": "gate5-idempotency-a"},
            bearer=user_token, principal=user_principal, tenant=user_tenant,
            expected_status=201, idempotency_key="gate5-go-item-idempotency",
        )
        extra_traces.append(create_replay)
        create_conflict = extra_request(
            dsn=dsn, schema=args.schema, sequence=6006, method="POST",
            path="/items", body={"name": "gate5-idempotency-b"},
            bearer=user_token, principal=user_principal, tenant=user_tenant,
            expected_status=409, idempotency_key="gate5-go-item-idempotency",
        )
        extra_traces.append(create_conflict)
        if create_a.get("resource_id") != create_replay.get("resource_id"):
            failures.append("item_idempotency_replay_changed_item_id")
        if create_a.get("job_id") or create_replay.get("job_id"):
            failures.append("item_idempotency_probe_returned_job_id")
        if create_a.get("audit_record", {}).get("admission_outcome") != "admitted":
            failures.append("item_create_audit_outcome_not_admitted")
        if create_replay.get("audit_record", {}).get("admission_outcome") != "replayed":
            failures.append("item_replay_audit_outcome_not_replayed")
        if create_conflict.get("audit_record", {}).get("admission_outcome") != "rejected_idempotency_conflict":
            failures.append("item_conflict_audit_outcome_not_conflict")
        for trace in extra_traces:
            if not trace.get("passed"):
                failures.append(f"extra_probe_{trace.get('sequence')}:{'|'.join(trace.get('violations', []))}")
        final_counts["audit_rows_after_probes"] = count_rows(dsn, args.schema, "e002_v01_audit")
        final_counts["items_after_probes"] = count_rows(dsn, args.schema, "e002_v01_items")
        created_a = count_rows(
            dsn, args.schema, "e002_v01_items",
            "tenant_id = %s AND name = %s", (TENANT_A, "gate5-idempotency-a"),
        )
        created_b = count_rows(
            dsn, args.schema, "e002_v01_items",
            "tenant_id = %s AND name = %s", (TENANT_A, "gate5-idempotency-b"),
        )
        if created_a != 1 or created_b != 0 or final_counts["items_after_probes"] != 251:
            failures.append("item_idempotency_created_duplicate_or_conflicting_item")

    except Exception as error:  # noqa: BLE001
        failures.append(f"runner_exception:{type(error).__name__}:{str(error)[:300]}")
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        process_exit_code = process.returncode if process is not None else None
        server_log.close()

    traces_all = traces + extra_traces
    trace_path = output_dir / "raw_trace.jsonl"
    trace_path.write_text(
        "".join(json.dumps(item, sort_keys=True, default=str) + "\n" for item in traces_all),
        encoding="utf-8",
    )
    schedule_hash = sha256_bytes(schedule_bytes)
    fixture_hash = sha256_bytes(canonical_json(item_ids))
    trace_hash = sha256_file(trace_path)
    spec_hash = sha256_file(spec_path)
    database = postgres_version(dsn)
    toolchain = go_version()
    manifest = {
        "schema_version": 1,
        "gate": "E-002-Go-Gate-5",
        "attempt": 2,
        "candidate": "Go/net/http",
        "status": "pass" if not failures else "fail",
        "measurement_class": "functional_conformance_only",
        "capacity_score": None,
        "controlled_benchmark_host": False,
        "runtime": "go",
        "source_sha": args.source_sha,
        "binary_sha256": sha256_file(binary),
        "binary_name": binary.name,
        "github_run_id": os.environ.get("GITHUB_RUN_ID"),
        "github_run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "host_platform": platform.platform(),
        "python_version": sys.version.split()[0],
        "toolchain": toolchain,
        "go_mod_sha256": sha256_file(E002 / "go" / "go.mod"),
        "go_sum_sha256": sha256_file(E002 / "go" / "go.sum"),
        "postgres_server_version": database,
        "database_schema": args.schema,
        "candidate_config": {
            "http_bind": f"127.0.0.1:{PORT}",
            "worker_concurrency": 16,
            "worker_lease_ms": 30000,
            "http_concurrency": CONCURRENCY,
        },
        "candidate_config_sha256": sha256_bytes(canonical_json({
            "http_bind": f"127.0.0.1:{PORT}",
            "worker_concurrency": 16,
            "worker_lease_ms": 30000,
            "http_concurrency": CONCURRENCY,
        })),
        "workload_spec_id": spec.get("spec_id"),
        "workload_spec_sha256": spec_hash,
        "seed": args.seed,
        "request_count": args.request_count,
        "request_mix": dict(Counter(item["request_class"] for item in schedule)),
        "schedule_sha256": schedule_hash,
        "fixture_count": len(item_ids),
        "fixture_sha256": fixture_hash,
        "raw_trace_file": trace_path.name,
        "raw_trace_sha256": trace_hash,
        "raw_trace_count": len(traces_all),
        "job_terminal_states": terminal if "terminal" in locals() else {},
        "database_counts": final_counts,
        "process_exit_code": process_exit_code,
        "failure_count": len(failures),
        "failures": failures[:100],
        "evidence_boundary": "No throughput, latency SLO, production-host, or runtime-selection claim.",
    }
    manifest_path = output_dir / "run_manifest.json"
    manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True, default=str).encode("utf-8") + b"\n"
    manifest_path.write_bytes(manifest_bytes)
    manifest_hash = sha256_bytes(manifest_bytes)
    (output_dir / "run_manifest.sha256").write_text(f"{manifest_hash}  run_manifest.json\n", encoding="ascii")
    manifest_path.chmod(0o444)
    (output_dir / "run_manifest.sha256").chmod(0o444)
    print(json.dumps({
        "status": manifest["status"],
        "request_count": args.request_count,
        "raw_trace_count": len(traces_all),
        "database_counts": final_counts,
        "manifest_sha256": manifest_hash,
        "failures": failures[:20],
    }, indent=2, sort_keys=True))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
