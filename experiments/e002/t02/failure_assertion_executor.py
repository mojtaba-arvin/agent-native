#!/usr/bin/env python3
"""Candidate-neutral, candidate-bound D-0015/T02 failure-semantics executor.

The same HTTP/SQL scenarios run against both runtime binaries. The suite uses a
fresh PostgreSQL schema per assertion, records per-assertion evidence, and runs
before warmup/measured traffic. Test-only crash hooks are enabled only in the
dedicated Go/Rust test binaries.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
T02 = ROOT / "experiments" / "e002" / "t02"
T16 = ROOT / "experiments" / "e002" / "t16"
sys.path.insert(0, str(T16))
sys.path.insert(0, str(T02))
import gate5_go as api  # noqa: E402
from failure_assertions import EXPECTED_ASSERTION_IDS, load_registry  # noqa: E402

DEFAULT_PORT = 8080


def allocate_loopback_port() -> int:
    """Choose an unused loopback port for an isolated failure-suite server."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


SCHEMA_RE = re.compile(r"[a-z][a-z0-9_]{0,62}\Z")
WORKER_TIMEOUT_SECONDS = 75


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def connect(dsn: str):
    return api.db_connect(dsn)


def query_one(dsn: str, schema: str, statement: str, params: tuple = ()) -> dict[str, Any] | None:
    from psycopg import sql

    with connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql.SQL(statement).format(sql.Identifier(schema)), params)
            row = cursor.fetchone()
            return dict(row) if row is not None else None


def query_all(dsn: str, schema: str, statement: str, params: tuple = ()) -> list[dict[str, Any]]:
    from psycopg import sql

    with connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql.SQL(statement).format(sql.Identifier(schema)), params)
            return [dict(row) for row in cursor.fetchall()]


def execute_sql(dsn: str, schema: str, statement: str, params: tuple = ()) -> int:
    from psycopg import sql

    with connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql.SQL(statement).format(sql.Identifier(schema)), params)
            return cursor.rowcount


def drop_schema(dsn: str, schema: str) -> None:
    from psycopg import sql

    if not SCHEMA_RE.fullmatch(schema):
        raise ValueError("failure_suite_schema_invalid")
    with connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))


def db_now_ms(dsn: str) -> int:
    with connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint AS now_ms")
            return int(cursor.fetchone()["now_ms"])


class CandidateServer:
    def __init__(
        self,
        candidate: str,
        binary: Path,
        dsn: str,
        schema: str,
        log_path: Path,
        port: int | None = None,
    ) -> None:
        if candidate not in {"go", "rust"}:
            raise ValueError("failure_suite_candidate_invalid")
        if not binary.is_file():
            raise FileNotFoundError(f"failure_suite_candidate_binary_missing:{binary}")
        if not SCHEMA_RE.fullmatch(schema):
            raise ValueError("failure_suite_schema_invalid")
        self.candidate = candidate
        self.binary = binary
        self.dsn = dsn
        self.schema = schema
        self.log_path = log_path
        self.port = port if port is not None else allocate_loopback_port()
        self.previous_api_port = api.PORT
        self.process: subprocess.Popen | None = None
        self.log_stream = None

    def start(
        self,
        worker: bool,
        marker: Path | None = None,
        pause_limit: int = 0,
    ) -> None:
        if self.process is not None and self.process.poll() is None:
            raise RuntimeError("failure_suite_candidate_already_running")
        api.PORT = self.port
        env = os.environ.copy()
        env["AGENT_NATIVE_TOKEN_HMAC_KEY_HEX"] = api.KEY_HEX
        env["AGENT_NATIVE_E002_POSTGRES_DSN"] = self.dsn
        env["AGENT_NATIVE_E002_POSTGRES_SCHEMA"] = self.schema
        env["AGENT_NATIVE_BIND_ADDR"] = f"127.0.0.1:{self.port}"
        if worker:
            env["AGENT_NATIVE_WORKER_BEARER_TOKEN"] = api.tokens()["worker"][0]
        else:
            env.pop("AGENT_NATIVE_WORKER_BEARER_TOKEN", None)
        for key in ("E002_GO_CRASH_PAUSE_MARKER", "E002_RUST_CRASH_PAUSE_MARKER"):
            env.pop(key, None)
        if marker is not None:
            key = "E002_GO_CRASH_PAUSE_MARKER" if self.candidate == "go" else "E002_RUST_CRASH_PAUSE_MARKER"
            env[key] = str(marker)
            env["E002_CRASH_PAUSE_LIMIT"] = str(max(0, pause_limit))
        else:
            env.pop("E002_CRASH_PAUSE_LIMIT", None)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_stream = self.log_path.open("ab")
        self.process = subprocess.Popen(
            [str(self.binary)],
            env=env,
            stdout=self.log_stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self.wait_ready()

    def wait_ready(self, timeout_seconds: int = 45) -> None:
        deadline = time.monotonic() + timeout_seconds
        last_error = "not_started"
        while time.monotonic() < deadline:
            if self.process is None or self.process.poll() is not None:
                raise RuntimeError(f"failure_suite_candidate_exited:{last_error}")
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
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
            time.sleep(0.2)
        raise TimeoutError(f"failure_suite_candidate_health_timeout:{last_error}")

    def stop(self, force: bool = False) -> None:
        process = self.process
        if process is not None and process.poll() is None:
            if force:
                process.kill()
            else:
                process.terminate()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        self.process = None
        api.PORT = self.previous_api_port
        if self.log_stream is not None:
            self.log_stream.close()
            self.log_stream = None

    def close(self) -> None:
        self.stop()


def marker_count(marker: Path) -> int:
    count_path = Path(str(marker) + ".count")
    try:
        return int(count_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def normalize_marker_permissions(marker: Path) -> None:
    """Make candidate-created marker evidence readable by the host artifact uploader.

    The Go crash hook deliberately creates marker/count files as 0600. The suite
    runner and candidate subprocess share a UID inside the acceptance container,
    so normalize permissions here while that UID still owns the files.
    """
    for path in (marker, Path(str(marker) + ".count")):
        if path.exists():
            path.chmod(0o644)


def wait_marker(marker: Path, expected: int, timeout_seconds: int = WORKER_TIMEOUT_SECONDS) -> int:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        count = marker_count(marker)
        if count >= expected:
            normalize_marker_permissions(marker)
            return count
        time.sleep(0.1)
    raise TimeoutError(f"failure_suite_crash_marker_timeout:{expected}:{marker_count(marker)}")


def wait_job(dsn: str, schema: str, job_id: str, states: set[str], timeout_seconds: int = WORKER_TIMEOUT_SECONDS) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        row = query_one(
            dsn,
            schema,
            "SELECT job_id::text,state,attempt_count,execution_generation,cancellation_generation,deadline_at "
            "FROM {}.e002_jobs WHERE job_id=%s::uuid",
            (job_id,),
        )
        if row and row["state"] in states:
            return row
        time.sleep(0.1)
    raise TimeoutError(f"failure_suite_job_state_timeout:{job_id}:{sorted(states)}")


def job_row(dsn: str, schema: str, job_id: str) -> dict[str, Any]:
    row = query_one(
        dsn,
        schema,
        "SELECT job_id::text,state,attempt_count,execution_generation,cancellation_generation,deadline_at "
        "FROM {}.e002_jobs WHERE job_id=%s::uuid",
        (job_id,),
    )
    if row is None:
        raise RuntimeError(f"failure_suite_job_missing:{job_id}")
    return row


def response_ids(path: str, body: dict[str, Any]) -> tuple[str | None, str | None]:
    """Read resource identifiers from direct and standard API data envelopes."""
    payload = body.get("data")
    if isinstance(payload, dict):
        return api.response_ids(path, payload)
    return api.response_ids(path, body)


def submit_job(token: str, key: str, trace: str | None = None) -> tuple[str, int, dict[str, Any]]:
    status, _, _, data, _ = api.http_call(
        "POST", "/items/rebuild", token, trace or str(uuid.uuid4()), {}, key
    )
    job_id, _ = response_ids("/items/rebuild", data)
    return str(job_id or ""), status, data


def job_id_for_key(dsn: str, schema: str, key: str, tenant: str = "tenant-a") -> str:
    row = query_one(
        dsn,
        schema,
        "SELECT job_id::text FROM {}.e002_idempotency_records "
        "WHERE tenant_id=%s AND operation_id='items.rebuild' AND idempotency_key=%s",
        (tenant, key),
    )
    if row is None:
        raise RuntimeError("failure_suite_job_idempotency_record_missing")
    return str(row["job_id"])


def submit_job_checked(
    dsn: str, schema: str, token: str, key: str, tenant: str = "tenant-a"
) -> str:
    job_id, status, data = submit_job(token, key)
    if status not in {200, 202}:
        raise RuntimeError(f"failure_suite_job_admission_status:{status}:{api.error_code(data)}")
    response_job_id, _ = response_ids("/items/rebuild", data)
    return str(job_id or response_job_id or job_id_for_key(dsn, schema, key, tenant=tenant))


def cancel_job(token: str, job_id: str) -> tuple[int, dict[str, Any]]:
    status, _, _, data, _ = api.http_call(
        "POST", f"/jobs/{job_id}/cancel", token, str(uuid.uuid4()), {}, str(uuid.uuid4())
    )
    return status, data


def seed_items(dsn: str, schema: str, count: int = 250) -> None:
    api.seed_items(dsn, schema, count=count)


def storage_contract(candidate: str) -> dict[str, str]:
    """Map equivalent durable semantics across candidate-specific PostgreSQL layouts."""
    if candidate == "go":
        return {
            "stop_outbox_table": "e002_v01_stop_outbox",
            "stop_outbox_job_predicate": "job_id=%s::uuid",
            "stop_ack_table": "e002_v01_stop_acks",
        }
    if candidate == "rust":
        return {
            "stop_outbox_table": "e002_outbox",
            "stop_outbox_job_predicate": "operation_id='jobs.stop' AND payload_json::jsonb->'payload'->>'job_id'=%s",
            "stop_ack_table": "e002_worker_stop_acks",
        }
    raise ValueError("failure_suite_candidate_invalid")


def expire_job_leases(dsn: str, schema: str, job_id: str, candidate: str) -> None:
    execute_sql(
        dsn,
        schema,
        "UPDATE {}.e002_outbox SET lease_owner=NULL,lease_until=0 "
        "WHERE job_id=%s::uuid AND delivered_at IS NULL",
        (job_id,),
    )
    contract = storage_contract(candidate)
    execute_sql(
        dsn,
        schema,
        f"UPDATE {{}}.{contract['stop_outbox_table']} SET lease_owner=NULL,lease_until=0 "
        f"WHERE {contract['stop_outbox_job_predicate']} AND delivered_at IS NULL",
        (job_id,),
    )


def stop_outbox_row(dsn: str, schema: str, job_id: str, candidate: str) -> dict[str, Any] | None:
    contract = storage_contract(candidate)
    return query_one(
        dsn,
        schema,
        f"SELECT event_id::text,delivered_at,lease_owner,lease_token,lease_until "
        f"FROM {{}}.{contract['stop_outbox_table']} WHERE {contract['stop_outbox_job_predicate']} ORDER BY created_at DESC LIMIT 1",
        (job_id,),
    )


def reset_stop_outbox_delivery(dsn: str, schema: str, event_id: str, candidate: str) -> None:
    contract = storage_contract(candidate)
    execute_sql(
        dsn,
        schema,
        f"UPDATE {{}}.{contract['stop_outbox_table']} SET delivered_at=NULL,lease_owner=NULL,lease_until=0 "
        "WHERE event_id=%s::uuid",
        (event_id,),
    )


def outbox_row(dsn: str, schema: str, job_id: str) -> dict[str, Any] | None:
    return query_one(
        dsn,
        schema,
        "SELECT event_id::text,delivered_at,lease_owner,lease_token,lease_until "
        "FROM {}.e002_outbox WHERE job_id=%s::uuid",
        (job_id,),
    )


def terminal_rows(dsn: str, schema: str, job_id: str) -> list[dict[str, Any]]:
    return query_all(
        dsn,
        schema,
        "SELECT event_id::text,terminal_state,terminal_reason,execution_generation,cancellation_generation "
        "FROM {}.e002_v01_terminal_outbox WHERE job_id=%s::uuid ORDER BY created_at,event_id",
        (job_id,),
    )


def stop_ack_count(dsn: str, schema: str, job_id: str, candidate: str) -> int:
    contract = storage_contract(candidate)
    row = query_one(
        dsn,
        schema,
        f"SELECT COUNT(*) AS count FROM {{}}.{contract['stop_ack_table']} WHERE job_id=%s::uuid",
        (job_id,),
    )
    return int(row["count"] if row else 0)


def reaper_proof_count(dsn: str, schema: str, job_id: str) -> int:
    row = query_one(
        dsn,
        schema,
        "SELECT COUNT(*) AS count FROM {}.e002_v01_reaper_proofs WHERE job_id=%s::uuid",
        (job_id,),
    )
    return int(row["count"] if row else 0)


def state_counts(dsn: str, schema: str) -> dict[str, int]:
    rows = query_all(
        dsn,
        schema,
        "SELECT state,COUNT(*) AS count FROM {}.e002_jobs GROUP BY state",
    )
    return {str(row["state"]): int(row["count"]) for row in rows}


def make_schema(prefix: str, candidate: str, run_id: str, slug: str) -> str:
    token = re.sub(r"[^a-z0-9_]", "_", f"{prefix}_{candidate}_{run_id[:6]}_{slug}".lower())
    token = token[:63]
    if not SCHEMA_RE.fullmatch(token):
        raise ValueError("failure_suite_schema_invalid")
    return token


def run_overload(
    candidate: str, binary: Path, dsn: str, prefix: str, run_id: str, out: Path
) -> dict[str, Any]:
    schema = make_schema(prefix, candidate, run_id, "overload")
    drop_schema(dsn, schema)
    server = CandidateServer(candidate, binary, dsn, schema, out / "overload-candidate.log")
    marker = out / "overload-worker-paused.marker"
    try:
        server.start(worker=False)
        seed_items(dsn, schema, 250)
        user = api.tokens()["user"][0]

        def admit(index: int) -> tuple[int, str]:
            status, _, _, data, _ = api.http_call(
                "POST", "/items/rebuild", user, str(uuid.uuid4()), {}, f"t02-overload-{candidate}-{run_id}-{index}"
            )
            return status, api.error_code(data) or ""

        with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
            outcomes = list(pool.map(admit, range(1000)))
        accepted = sum(status in {200, 202} for status, _ in outcomes)
        unexpected = [(status, code) for status, code in outcomes if status not in {200, 202}]
        extra_status, extra_code = admit(1001)
        if accepted != 1000 or unexpected or extra_status != 429:
            raise AssertionError(
                f"overload_admission_mismatch:accepted={accepted}:unexpected={unexpected[:5]}:extra={extra_status}:{extra_code}"
            )

        server.stop()
        server.start(worker=True, marker=marker, pause_limit=16)
        wait_marker(marker, 16, timeout_seconds=WORKER_TIMEOUT_SECONDS)
        deadline = time.monotonic() + WORKER_TIMEOUT_SECONDS
        counts: dict[str, int] = {}
        while time.monotonic() < deadline:
            counts = state_counts(dsn, schema)
            if counts.get("running", 0) == 16:
                break
            time.sleep(0.1)
        if counts.get("running", 0) != 16 or counts.get("queued", 0) < 984:
            raise AssertionError(f"overload_running_limit_mismatch:{counts}")
        return {
            "schema": schema,
            "accepted_jobs": accepted,
            "rejected_status": extra_status,
            "rejected_error_code": extra_code,
            "running_jobs": counts.get("running", 0),
            "queued_jobs": counts.get("queued", 0),
            "pause_markers": marker_count(marker),
        }
    finally:
        server.close()
        drop_schema(dsn, schema)


def run_deadline(
    candidate: str, binary: Path, dsn: str, prefix: str, run_id: str, out: Path
) -> dict[str, Any]:
    schema = make_schema(prefix, candidate, run_id, "deadline")
    drop_schema(dsn, schema)
    server = CandidateServer(candidate, binary, dsn, schema, out / "deadline-candidate.log")
    marker = out / "deadline-paused.marker"
    try:
        server.start(worker=True, marker=marker, pause_limit=1)
        seed_items(dsn, schema, 250)
        user = api.tokens()["user"][0]
        key = f"t02-deadline-{candidate}-{run_id}"
        job_id = submit_job_checked(dsn, schema, user, key)
        wait_marker(marker, 1)
        execute_sql(
            dsn,
            schema,
            "UPDATE {}.e002_jobs SET deadline_at=%s WHERE job_id=%s::uuid",
            (db_now_ms(dsn) - 1000, job_id),
        )
        server.stop(force=True)
        expire_job_leases(dsn, schema, job_id, candidate)
        server.start(worker=True, marker=marker, pause_limit=1)
        row = wait_job(dsn, schema, job_id, {"expired"})
        terminals = terminal_rows(dsn, schema, job_id)
        proofs = reaper_proof_count(dsn, schema, job_id)
        if not any(item["terminal_reason"] == "deadline_expired" for item in terminals) or proofs < 1:
            raise AssertionError(f"deadline_terminal_evidence_missing:{terminals}:proofs={proofs}")
        return {"schema": schema, "job_id": job_id, "job": row, "terminal_events": terminals, "reaper_proofs": proofs}
    finally:
        server.close()
        drop_schema(dsn, schema)


def run_cancellation_and_inbox(
    candidate: str, binary: Path, dsn: str, prefix: str, run_id: str, out: Path
) -> dict[str, Any]:
    schema = make_schema(prefix, candidate, run_id, "cancel")
    drop_schema(dsn, schema)
    server = CandidateServer(candidate, binary, dsn, schema, out / "cancel-candidate.log")
    marker = out / "cancel-paused.marker"
    try:
        server.start(worker=True, marker=marker, pause_limit=1)
        seed_items(dsn, schema, 250)
        user = api.tokens()["user"][0]
        job_id = submit_job_checked(dsn, schema, user, f"t02-cancel-{candidate}-{run_id}")
        wait_marker(marker, 1)
        status, response = cancel_job(user, job_id)
        if status not in {200, 202}:
            raise AssertionError(f"cancel_request_rejected:{status}:{api.error_code(response)}")
        wait_job(dsn, schema, job_id, {"cancellation_requested"})
        before_ack = stop_ack_count(dsn, schema, job_id, candidate)
        if before_ack != 0:
            raise AssertionError(f"cancel_acknowledged_while_worker_live:{before_ack}")
        server.stop(force=True)
        expire_job_leases(dsn, schema, job_id, candidate)
        server.start(worker=True, marker=marker, pause_limit=1)
        row = wait_job(dsn, schema, job_id, {"cancelled"})
        event = stop_outbox_row(dsn, schema, job_id, candidate)
        if event is None:
            raise AssertionError("cancel_stop_outbox_missing")
        first_ack = stop_ack_count(dsn, schema, job_id, candidate)
        first_terminals = terminal_rows(dsn, schema, job_id)
        first_proofs = reaper_proof_count(dsn, schema, job_id)
        if first_ack != 1 or len(first_terminals) != 1 or first_proofs < 1:
            raise AssertionError(
                f"cancel_terminal_evidence_mismatch:acks={first_ack}:terminals={first_terminals}:proofs={first_proofs}"
            )

        reset_stop_outbox_delivery(dsn, schema, event["event_id"], candidate)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            replayed = stop_outbox_row(dsn, schema, job_id, candidate)
            if replayed and replayed["delivered_at"] is not None:
                break
            time.sleep(0.1)
        final_ack = stop_ack_count(dsn, schema, job_id, candidate)
        final_terminals = terminal_rows(dsn, schema, job_id)
        final_proofs = reaper_proof_count(dsn, schema, job_id)
        if final_ack != 1 or len(final_terminals) != 1 or final_proofs != first_proofs:
            raise AssertionError(
                f"inbox_duplicate_effect:{final_ack}:{len(final_terminals)}:{final_proofs}"
            )
        return {
            "schema": schema,
            "job_id": job_id,
            "cancel_http_status": status,
            "job": row,
            "stop_event_id": event["event_id"],
            "acks_before_process_exit": before_ack,
            "acks_after_first_delivery": first_ack,
            "acks_after_duplicate_delivery": final_ack,
            "terminal_events_after_duplicate": final_terminals,
            "reaper_proofs_after_duplicate": final_proofs,
            "duplicate_outbox_delivery_acknowledged": bool(replayed and replayed["delivered_at"] is not None),
        }
    finally:
        server.close()
        drop_schema(dsn, schema)


def run_crash_and_outbox(
    candidate: str, binary: Path, dsn: str, prefix: str, run_id: str, out: Path
) -> dict[str, Any]:
    schema = make_schema(prefix, candidate, run_id, "crash")
    drop_schema(dsn, schema)
    server = CandidateServer(candidate, binary, dsn, schema, out / "crash-candidate.log")
    marker = out / "crash-paused.marker"
    try:
        server.start(worker=True, marker=marker, pause_limit=1)
        seed_items(dsn, schema, 250)
        user = api.tokens()["user"][0]
        job_id = submit_job_checked(dsn, schema, user, f"t02-crash-{candidate}-{run_id}")
        wait_marker(marker, 1)
        before = outbox_row(dsn, schema, job_id)
        if before is None or before["delivered_at"] is not None:
            raise AssertionError(f"outbox_was_acked_before_worker_crash:{before}")
        server.stop(force=True)
        expire_job_leases(dsn, schema, job_id, candidate)
        server.start(worker=True, marker=marker, pause_limit=1)
        row = wait_job(dsn, schema, job_id, {"completed"})
        after = outbox_row(dsn, schema, job_id)
        terminals = terminal_rows(dsn, schema, job_id)
        worker_result = query_one(
            dsn,
            schema,
            "SELECT COUNT(*) AS count FROM {}.e002_worker_job_results WHERE tenant_id='tenant-a' AND job_id=%s::uuid",
            (job_id,),
        )
        worker_result_count = int(worker_result["count"] if worker_result else 0)
        if (
            row["execution_generation"] < 2
            or row["attempt_count"] < 2
            or after is None
            or after["delivered_at"] is None
            or worker_result_count != 1
        ):
            raise AssertionError(
                f"crash_reclaim_or_outbox_ack_mismatch:{row}:{after}:worker_results={worker_result_count}"
            )
        return {
            "schema": schema,
            "job_id": job_id,
            "job": row,
            "outbox_before_crash": before,
            "outbox_after_reclaim": after,
            "worker_result_count": worker_result_count,
            "terminal_events": terminals,
            "exactly_once_worker_result": worker_result_count == 1,
        }
    finally:
        server.close()
        drop_schema(dsn, schema)


def run_retry_exhaustion(
    candidate: str, binary: Path, dsn: str, prefix: str, run_id: str, out: Path
) -> dict[str, Any]:
    schema = make_schema(prefix, candidate, run_id, "retry")
    drop_schema(dsn, schema)
    server = CandidateServer(candidate, binary, dsn, schema, out / "retry-candidate.log")
    marker = out / "retry-paused.marker"
    try:
        server.start(worker=True, marker=marker, pause_limit=3)
        seed_items(dsn, schema, 250)
        user = api.tokens()["user"][0]
        job_id = submit_job_checked(dsn, schema, user, f"t02-retry-{candidate}-{run_id}")
        for attempt in range(1, 4):
            wait_marker(marker, attempt)
            server.stop(force=True)
            expire_job_leases(dsn, schema, job_id, candidate)
            server.start(worker=True, marker=marker, pause_limit=3)
        row = wait_job(dsn, schema, job_id, {"failed"})
        terminals = terminal_rows(dsn, schema, job_id)
        proofs = reaper_proof_count(dsn, schema, job_id)
        if row["attempt_count"] < 3 or not any(
            item["terminal_reason"] == "retry_exhausted" for item in terminals
        ):
            raise AssertionError(f"retry_exhaustion_not_terminal:{row}:{terminals}")
        return {
            "schema": schema,
            "job_id": job_id,
            "job": row,
            "terminal_events": terminals,
            "reaper_proofs": proofs,
            "crash_pause_count": marker_count(marker),
        }
    finally:
        server.close()
        drop_schema(dsn, schema)


def send_and_disconnect_item(
    dsn: str, schema: str, token: str, key: str, name: str, trace_id: str
) -> str:
    body = api.canonical_json({"name": name})
    connection = http.client.HTTPConnection("127.0.0.1", api.PORT, timeout=5)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Idempotency-Key": key,
        "X-Trace-ID": trace_id,
        "Connection": "close",
    }
    connection.request("POST", "/items", body=body, headers=headers)
    # Keep the response unread until the durable commit is visible, then close.
    deadline = time.monotonic() + 20
    item_id = None
    try:
        while time.monotonic() < deadline:
            row = query_one(
                dsn,
                schema,
                "SELECT item_id::text FROM {}.e002_v01_items WHERE tenant_id='tenant-a' AND name=%s",
                (name,),
            )
            if row:
                item_id = str(row["item_id"])
                break
            time.sleep(0.05)
        if item_id is None:
            raise TimeoutError("ambiguous_commit_did_not_persist_item")
    finally:
        connection.close()
    return item_id


def run_idempotent_replay(
    candidate: str, binary: Path, dsn: str, prefix: str, run_id: str, out: Path
) -> dict[str, Any]:
    schema = make_schema(prefix, candidate, run_id, "idempotency")
    drop_schema(dsn, schema)
    server = CandidateServer(candidate, binary, dsn, schema, out / "idempotency-candidate.log")
    try:
        server.start(worker=False)
        user = api.tokens()["user"][0]
        key = f"t02-ambiguous-commit-{candidate}-{run_id}"
        name = f"ambiguous-commit-{candidate}-{run_id}"
        item_id = send_and_disconnect_item(dsn, schema, user, key, name, str(uuid.uuid4()))
        replay_status, _, _, replay, _ = api.http_call(
            "POST", "/items", user, str(uuid.uuid4()), {"name": name}, key
        )
        _, replay_id = response_ids("/items", replay)
        conflict_status, _, _, conflict, _ = api.http_call(
            "POST", "/items", user, str(uuid.uuid4()), {"name": name + "-different"}, key
        )
        item_count = query_one(
            dsn,
            schema,
            "SELECT COUNT(*) AS count FROM {}.e002_v01_items WHERE tenant_id='tenant-a' AND item_id=%s::uuid",
            (item_id,),
        )["count"]
        idem_count = query_one(
            dsn,
            schema,
            "SELECT COUNT(*) AS count FROM {}.e002_v01_idempotency_results WHERE tenant_id='tenant-a' AND operation_id='items.create' AND idempotency_key=%s",
            (key,),
        )["count"]
        if replay_status not in {200, 201} or str(replay_id or item_id) != item_id:
            raise AssertionError(f"idempotent_replay_mismatch:{replay_status}:{replay_id}:{item_id}")
        if conflict_status != 409 or int(item_count) != 1 or int(idem_count) != 1:
            raise AssertionError(
                f"idempotency_conflict_mismatch:{conflict_status}:{api.error_code(conflict)}:{item_count}:{idem_count}"
            )
        return {
            "schema": schema,
            "idempotency_key": key,
            "item_id": item_id,
            "disconnected_before_response": True,
            "replay_http_status": replay_status,
            "replay_item_id": replay_id,
            "conflict_http_status": conflict_status,
            "items_with_original_id": int(item_count),
            "idempotency_records": int(idem_count),
        }
    finally:
        server.close()
        drop_schema(dsn, schema)


def run_tenant_integrity(
    candidate: str, binary: Path, dsn: str, prefix: str, run_id: str, out: Path
) -> dict[str, Any]:
    schema = make_schema(prefix, candidate, run_id, "tenant")
    drop_schema(dsn, schema)
    server = CandidateServer(candidate, binary, dsn, schema, out / "tenant-candidate.log")
    try:
        server.start(worker=False)
        tenant_a = api.tokens()["user"][0]
        tenant_b = api.token(
            "t02-tenant-b",
            "tenant-b",
            [
                ("items.read", "/items", None, 0),
                ("items.create", "/items", None, 0),
                ("jobs.submit", "/items/rebuild", None, 0),
                ("jobs.read", "/jobs", None, 0),
                ("jobs.cancel", "/jobs", None, 0),
            ],
        )
        item_name = f"tenant-b-item-{run_id}"
        create_status, _, _, item_response, _ = api.http_call(
            "POST", "/items", tenant_b, str(uuid.uuid4()), {"name": item_name}, f"tenant-b-item-{run_id}"
        )
        _, item_id = response_ids("/items", item_response)
        if create_status not in {200, 201} or not item_id:
            raise AssertionError(f"tenant_b_item_create_failed:{create_status}:{item_response}")
        item_read_status, _, _, item_read, _ = api.http_call(
            "GET", f"/items/{item_id}", tenant_a, str(uuid.uuid4())
        )
        job_id = submit_job_checked(dsn, schema, tenant_b, f"tenant-b-job-{run_id}", tenant="tenant-b")
        job_read_status, _, _, job_read, _ = api.http_call(
            "GET", f"/jobs/{job_id}", tenant_a, str(uuid.uuid4())
        )
        cancel_status, cancel_response = cancel_job(tenant_a, job_id)
        job = query_one(
            dsn,
            schema,
            "SELECT tenant_id,state FROM {}.e002_jobs WHERE job_id=%s::uuid",
            (job_id,),
        )
        invalid_status, _, _, invalid_response, _ = api.http_call(
            "POST", "/items", tenant_a, str(uuid.uuid4()), {}, f"invalid-item-{run_id}"
        )
        item_count = query_one(
            dsn,
            schema,
            "SELECT COUNT(*) AS count FROM {}.e002_v01_items WHERE tenant_id='tenant-a' AND name=''",
        )["count"]
        if item_read_status not in {403, 404} or job_read_status not in {403, 404} or cancel_status not in {403, 404}:
            raise AssertionError(
                f"cross_tenant_access_not_rejected:{item_read_status}:{job_read_status}:{cancel_status}"
            )
        if job is None or job["tenant_id"] != "tenant-b" or job["state"] != "queued":
            raise AssertionError(f"cross_tenant_mutated_job:{job}")
        if invalid_status not in {400, 422} or int(item_count) != 0:
            raise AssertionError(f"invalid_request_partial_effect:{invalid_status}:{invalid_response}:{item_count}")
        return {
            "schema": schema,
            "tenant_b_item_id": item_id,
            "tenant_b_job_id": job_id,
            "cross_tenant_item_read_status": item_read_status,
            "cross_tenant_job_read_status": job_read_status,
            "cross_tenant_cancel_status": cancel_status,
            "job_after_cross_tenant_attempt": job,
            "invalid_item_status": invalid_status,
            "invalid_request_partial_item_count": int(item_count),
        }
    finally:
        server.close()
        drop_schema(dsn, schema)


def execute_suite(
    candidate: str,
    binary: Path,
    dsn: str,
    schema_prefix: str,
    output_dir: Path,
    source_sha: str,
    run_id: str,
) -> list[dict[str, Any]]:
    registry_path = T02 / "failure-assertions.json"
    registry, registry_sha = load_registry(registry_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir = output_dir / "failure-assertions"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    executor_sha = sha256_file(Path(__file__))
    started_at = utc_now()
    collected: dict[str, dict[str, Any]] = {}

    def record(assertion_id: str, evidence: dict[str, Any] | None, error: BaseException | None = None) -> None:
        status = "fail" if error is not None else "pass"
        payload = {
            "schema_version": 1,
            "suite_id": registry["suite_id"],
            "candidate": candidate,
            "source_sha": source_sha,
            "run_id": run_id,
            "assertion_id": assertion_id,
            "status": status,
            "started_at": started_at,
            "finished_at": utc_now(),
            "evidence": evidence or {},
        }
        if error is not None:
            payload["error"] = {
                "type": type(error).__name__,
                "message": str(error),
                "traceback": "".join(traceback.format_exception(error)),
            }
        path = evidence_dir / f"{assertion_id}.json"
        path.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        collected[assertion_id] = {
            "id": assertion_id,
            "status": status,
            "evidence_ref": str(path.relative_to(output_dir)),
        }

    scenarios = [
        (("overload_backpressure",), run_overload),
        (("deadline_expiry",), run_deadline),
        (("cancellation_acknowledgement", "inbox_deduplication"), run_cancellation_and_inbox),
        (("worker_crash_lease_reclaim", "outbox_publish_before_ack"), run_crash_and_outbox),
        (("retry_exhaustion",), run_retry_exhaustion),
        (("idempotent_replay",), run_idempotent_replay),
        (("tenant_data_integrity",), run_tenant_integrity),
    ]
    for assertion_ids, scenario in scenarios:
        try:
            evidence = scenario(candidate, binary, dsn, schema_prefix, run_id, evidence_dir)
            for assertion_id in assertion_ids:
                record(assertion_id, evidence)
        except BaseException as error:  # record every registered assertion even after a scenario fails
            for assertion_id in assertion_ids:
                record(assertion_id, None, error)

    results = [collected[item_id] for item_id in EXPECTED_ASSERTION_IDS if item_id in collected]
    if len(results) != len(EXPECTED_ASSERTION_IDS):
        missing = [item_id for item_id in EXPECTED_ASSERTION_IDS if item_id not in collected]
        for assertion_id in missing:
            record(assertion_id, None, RuntimeError("failure_suite_assertion_not_executed"))
        results = [collected[item_id] for item_id in EXPECTED_ASSERTION_IDS]

    suite = {
        "schema_version": 1,
        "suite_id": registry["suite_id"],
        "candidate": candidate,
        "source_sha": source_sha,
        "run_id": run_id,
        "assertion_set_sha256": registry_sha,
        "executor_sha256": executor_sha,
        "candidate_binary_sha256": sha256_file(binary),
        "candidate_binary_path": str(binary),
        "candidate_build_mode": "test-hooks-only; no benchmark or release artifact",
        "started_at": started_at,
        "finished_at": utc_now(),
        "results": results,
    }
    (output_dir / "failure_assertion_suite.json").write_text(
        json.dumps(suite, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", choices=("go", "rust"), required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--schema-prefix", default="t02_failure_suite")
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.source_sha):
        raise SystemExit("failure_suite_source_sha_invalid")
    results = execute_suite(
        args.candidate,
        args.binary,
        args.dsn,
        args.schema_prefix,
        args.output_dir,
        args.source_sha,
        args.run_id,
    )
    failed = [item["id"] for item in results if item["status"] != "pass"]
    print(json.dumps({"candidate": args.candidate, "passed": len(results) - len(failed), "failed": failed}, sort_keys=True))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
