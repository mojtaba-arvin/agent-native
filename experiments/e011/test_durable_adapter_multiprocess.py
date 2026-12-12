"""Multi-process E-011 conformance tests for the E-002 durable adapter.

Unlike the legacy receiver_effects ledger, these tests exercise the same four
record admission contract used by the E-002 SQLite reference adapter.
"""

from __future__ import annotations

import multiprocessing
import os
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from experiments.e002.sqlite_reference_adapter import SQLiteReferenceAdapter


OPERATION = "jobs.create"
STAGES = ("after_job", "after_outbox", "after_idempotency", "after_audit")


def _audit(request_id: str) -> dict:
    return {
        "request_id": request_id,
        "operation_id": OPERATION,
        "created_at": 100,
    }


def _admit_worker(args):
    database, tenant, key, payload, request_id = args
    adapter = SQLiteReferenceAdapter(database)
    return adapter.admit_job(
        tenant_id=tenant,
        operation_id=OPERATION,
        idempotency_key=key,
        payload=payload,
        outbox_payload={"topic": "job.created"},
        audit_event=_audit(request_id),
    )


def _crash_worker(database: str, stage: str, exit_code: int) -> None:
    def terminate(current: str) -> None:
        if current == stage:
            os._exit(exit_code)

    adapter = SQLiteReferenceAdapter(database, _fault_hook=terminate)
    adapter.admit_job(
        tenant_id="tenant-a",
        operation_id=OPERATION,
        idempotency_key="crash-key",
        payload={"name": "lamp"},
        outbox_payload={"topic": "job.created"},
        audit_event=_audit(f"crash-{stage}"),
    )


class DurableAdapterMultiProcessTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="agent-native-e011-durable-")
        self.database = str(Path(self.temporary.name) / "reference.sqlite3")
        self.adapter = SQLiteReferenceAdapter(self.database)

    def tearDown(self):
        self.temporary.cleanup()

    def submit_many(self, requests):
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=min(8, len(requests)), mp_context=context) as pool:
            return list(pool.map(_admit_worker, requests))

    def assert_counts(self, expected):
        self.assertEqual(self.adapter.recover(), expected)

    def test_32_submissions_from_independent_processes_same_key_same_payload_commit_one_four_record_set(self):
        requests = [
            (self.database, "tenant-a", "shared-key", {"name": "lamp"}, f"same-{index}")
            for index in range(32)
        ]
        results = self.submit_many(requests)

        statuses = [status for status, _ in results]
        self.assertEqual(statuses.count("created"), 1)
        self.assertEqual(statuses.count("replayed"), 31)
        self.assertEqual(len({outcome["job_id"] for _, outcome in results}), 1)
        self.assert_counts({
            "jobs": 1,
            "outbox": 1,
            "idempotency_records": 1,
            "audit": 32,
        })

    def test_32_submissions_from_independent_processes_same_key_different_hashes_have_one_winner(self):
        requests = [
            (self.database, "tenant-a", "contended-key", {"name": f"lamp-{index}"}, f"conflict-{index}")
            for index in range(32)
        ]
        results = self.submit_many(requests)

        statuses = [status for status, _ in results]
        self.assertEqual(statuses.count("created"), 1)
        self.assertEqual(statuses.count("conflict"), 31)
        self.assertTrue(all(
            outcome.get("code") == "IDEMPOTENCY_PAYLOAD_CONFLICT"
            for status, outcome in results if status == "conflict"
        ))
        self.assert_counts({
            "jobs": 1,
            "outbox": 1,
            "idempotency_records": 1,
            "audit": 32,
        })

    def test_same_idempotency_key_isolated_between_tenants(self):
        results = self.submit_many([
            (self.database, "tenant-a", "tenant-local-key", {"name": "lamp"}, "tenant-a"),
            (self.database, "tenant-b", "tenant-local-key", {"name": "lamp"}, "tenant-b"),
        ])

        self.assertEqual([status for status, _ in results], ["created", "created"])
        self.assertNotEqual(results[0][1]["job_id"], results[1][1]["job_id"])
        tenant_a_record = self.adapter.lookup_idempotency(
            "tenant-a", OPERATION, "tenant-local-key"
        )
        tenant_b_record = self.adapter.lookup_idempotency(
            "tenant-b", OPERATION, "tenant-local-key"
        )
        self.assertEqual(tenant_a_record["outcome"], results[0][1])
        self.assertEqual(tenant_b_record["outcome"], results[1][1])
        self.assertNotEqual(
            tenant_a_record["outcome"]["job_id"],
            tenant_b_record["outcome"]["job_id"],
        )
        self.assert_counts({
            "jobs": 2,
            "outbox": 2,
            "idempotency_records": 2,
            "audit": 2,
        })

    def test_retry_replay_and_payload_conflict_preserve_one_job_and_audit_each_attempt(self):
        first = self.adapter.admit_job(
            tenant_id="tenant-a",
            operation_id=OPERATION,
            idempotency_key="retry-key",
            payload={"name": "lamp"},
            outbox_payload={"topic": "job.created"},
            audit_event=_audit("first-attempt"),
        )
        replay = self.adapter.admit_job(
            tenant_id="tenant-a",
            operation_id=OPERATION,
            idempotency_key="retry-key",
            payload={"name": "lamp"},
            outbox_payload={"topic": "job.created"},
            audit_event=_audit("retry-attempt"),
        )
        conflict = self.adapter.admit_job(
            tenant_id="tenant-a",
            operation_id=OPERATION,
            idempotency_key="retry-key",
            payload={"name": "desk"},
            outbox_payload={"topic": "job.created"},
            audit_event=_audit("conflict-attempt"),
        )

        self.assertEqual(first[0], "created")
        self.assertEqual(replay, ("replayed", first[1]))
        self.assertEqual(conflict, ("conflict", {"code": "IDEMPOTENCY_PAYLOAD_CONFLICT"}))
        self.assert_counts({
            "jobs": 1,
            "outbox": 1,
            "idempotency_records": 1,
            "audit": 3,
        })

    def test_process_crash_after_each_uncommitted_write_recovers_zero_records(self):
        context = multiprocessing.get_context("spawn")
        for index, stage in enumerate(STAGES):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as directory:
                database = str(Path(directory) / "crash.sqlite3")
                SQLiteReferenceAdapter(database)
                exit_code = 80 + index
                process = context.Process(
                    target=_crash_worker,
                    args=(database, stage, exit_code),
                )
                process.start()
                process.join(timeout=15)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
                    self.fail(f"crash worker did not terminate at {stage}")
                self.assertEqual(process.exitcode, exit_code)

                recovered = SQLiteReferenceAdapter(database)
                self.assertEqual(recovered.recover(), {
                    "jobs": 0,
                    "outbox": 0,
                    "idempotency_records": 0,
                    "audit": 0,
                })

    def test_process_crash_after_commit_before_response_replays_durable_outcome(self):
        context = multiprocessing.get_context("spawn")
        process = context.Process(
            target=_crash_worker,
            args=(self.database, "after_commit", 77),
        )
        process.start()
        process.join(timeout=15)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)
            self.fail("crash worker did not terminate after commit")
        self.assertEqual(process.exitcode, 77)

        reopened = SQLiteReferenceAdapter(self.database)
        self.assertEqual(reopened.recover(), {
            "jobs": 1,
            "outbox": 1,
            "idempotency_records": 1,
            "audit": 1,
        })
        status, outcome = reopened.admit_job(
            tenant_id="tenant-a",
            operation_id=OPERATION,
            idempotency_key="crash-key",
            payload={"name": "lamp"},
            outbox_payload={"topic": "job.created"},
            audit_event=_audit("retry-after-process-crash"),
        )
        self.assertEqual(status, "replayed")
        self.assertEqual(outcome["state"], "queued")
        self.assertEqual(reopened.recover(), {
            "jobs": 1,
            "outbox": 1,
            "idempotency_records": 1,
            "audit": 2,
        })

    def test_precommit_process_crash_allows_clean_retry(self):
        context = multiprocessing.get_context("spawn")
        process = context.Process(
            target=_crash_worker,
            args=(self.database, "after_audit", 83),
        )
        process.start()
        process.join(timeout=15)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)
            self.fail("crash worker did not terminate before commit")
        self.assertEqual(process.exitcode, 83)

        reopened = SQLiteReferenceAdapter(self.database)
        self.assertEqual(reopened.recover(), {
            "jobs": 0,
            "outbox": 0,
            "idempotency_records": 0,
            "audit": 0,
        })
        status, outcome = reopened.admit_job(
            tenant_id="tenant-a",
            operation_id=OPERATION,
            idempotency_key="crash-key",
            payload={"name": "lamp"},
            outbox_payload={"topic": "job.created"},
            audit_event=_audit("retry-after-precommit-crash"),
        )
        self.assertEqual(status, "created")
        self.assertEqual(outcome["state"], "queued")
        self.assertEqual(reopened.recover(), {
            "jobs": 1,
            "outbox": 1,
            "idempotency_records": 1,
            "audit": 1,
        })


if __name__ == "__main__":
    unittest.main()
