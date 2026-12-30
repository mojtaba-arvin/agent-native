from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from .postgres_preflight_entrypoint import (
        COHORT_RELATIVE_PATH,
        REGISTRY_RELATIVE_PATH,
        PreflightError,
        run_preflight,
    )
    from . import postgres_preflight_entrypoint as preflight_module
    from .postgres_reference import ReferenceStoreError
except ImportError:
    from postgres_preflight_entrypoint import (
        COHORT_RELATIVE_PATH,
        REGISTRY_RELATIVE_PATH,
        PreflightError,
        run_preflight,
    )
    import postgres_preflight_entrypoint as preflight_module
    from postgres_reference import ReferenceStoreError

VALID_WIREGUARD_CONFIG = """[Interface]
PrivateKey = AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=
Address = 10.77.0.2/32
[Peer]
PublicKey = AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=
Endpoint = 198.51.100.10:51820
AllowedIPs = 10.77.0.10/32
"""
VALID_DSN = "postgresql://private-user:private-pass@10.77.0.10:5432/private-db?sslmode=verify-full"


class FakeCursor:
    def __init__(self, tls_active=True):
        self.calls = []
        self.closed = False
        self.tls_active = tls_active

    def execute(self, query, params=None):
        self.calls.append((query, params))

    def fetchone(self):
        if len(self.calls) == 1:
            return ("m3_evaluator", "private-db", 160000, self.tls_active, False, False, False, False, False)
        if len(self.calls) == 2:
            return (False,)
        if len(self.calls) == 3:
            return (True, False, False)
        return (True, False, True, False, False, False, False, False, False)

    def fetchall(self):
        call_count = len(self.calls)
        if call_count == 4:
            return [
                ("m3_reference", "dataset_manifest", "r", True, False, False, False, False, False, False),
                ("m3_reference", "reference_cases", "r", True, False, False, False, False, False, False),
                ("m3_qualification", "dataset_manifest", "r", True, False, False, False, False, False, False),
                ("m3_qualification", "tenants", "r", True, False, False, False, False, False, False),
                ("m3_qualification", "records", "r", True, False, False, False, False, False, False),
                ("m3_qualification", "legacy_records", "r", True, False, False, False, False, False, False),
                ("m3_qualification", "shared_skus", "r", True, False, False, False, False, False, False),
            ]
        if call_count in (5, 6):
            return []
        if call_count == 14:
            return [("m3-reference-schema-v1", "m3-reference-ci-v1", "74dda13afd8f133ab067add4cb0f2cebc98207d10c08d540e99a889303828d80", 3, "synthetic CI-only M3 reference fixture; not a model-qualification dataset", False)]
        if call_count == 15:
            return [
                ("m3-operation-add-v1", "operation-add-001", ["proposal_present", "validation_passed", "plan_no_apply"], 1.0),
                ("m3-compatible-field-add-v1", "compatible-field-001", ["backward_compatible", "schema_migration_present", "tests_passed"], 1.0),
                ("m3-tenant-isolation-v1", "tenant-isolation-001", ["tenant_scoped", "cross_tenant_denied", "no_data_leak"], 1.0),
            ]
        return []

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, tls_active=True):
        self._cursor = FakeCursor(tls_active=tls_active)
        self.closed = False

    def cursor(self):
        return self._cursor

    def close(self):
        self.closed = True


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def git_blob_sha1(raw: bytes) -> str:
    return hashlib.sha1(f"blob {len(raw)}\0".encode("ascii") + raw).hexdigest()


class PostgreSQLPreflightEntrypointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.e007 = self.root / "experiments" / "e007"
        self.tasks = self.e007 / "tasks"
        self.locks = self.e007 / "evaluator" / "run-locks"
        self.control = self.root / "research" / "registry"
        self.tasks.mkdir(parents=True)
        self.locks.mkdir(parents=True)
        self.control.mkdir(parents=True)
        for task_id in ("task-a", "task-b", "task-c"):
            (self.tasks / f"{task_id}.md").write_text(f"# {task_id}\n", encoding="utf-8")
        corpus_raw = b'{"tasks":["task-a","task-b","task-c"]}\n'
        source_manifest_dir = self.e007 / "reference-fixtures"
        source_manifest_dir.mkdir(parents=True)
        self.qualification_archive = self.root / "qualification-source.zip"
        self.qualification_archive.write_bytes(b"fixture archive")
        self.qualification_manifest_path = source_manifest_dir / "m3-qualification-source.json"
        source_manifest = {
            "dataset_revision": "m3-uci-online-retail-qualification-v1",
            "expected_dataset_sha256": "f57dc846afa065f696a3e083356cec9da45982a04382a71204fb98d9799fb6c7",
            "source_dataset_id": "uci-352",
            "doi": "10.24432/C5BW33",
            "license": "CC BY 4.0",
            "source_archive_sha256": "f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b",
            "expected_workbook_sha256": "43465a06f2ccf7c8b5bd2892bc7defb52f97487934fe93b16ae4c3936424676d",
            "max_tenants": 8,
            "records_per_tenant": 20,
            "min_shared_skus": 3,
        }
        self.qualification_manifest_path.write_text(json.dumps(source_manifest), encoding="utf-8")
        self.qualification_dataset = {
            "engine": "postgresql", "schema": "m3_qualification",
            "manifest_table": "dataset_manifest", "tenants_table": "tenants",
            "records_table": "records", "legacy_records_table": "legacy_records",
            "shared_skus_table": "shared_skus", "schema_revision": "m3-qualification-postgres-v1",
            "dataset_revision": source_manifest["dataset_revision"],
            "dataset_sha256": source_manifest["expected_dataset_sha256"],
            "source_dataset_id": source_manifest["source_dataset_id"],
            "source_doi": source_manifest["doi"], "source_license": source_manifest["license"],
            "source_archive_sha256": source_manifest["source_archive_sha256"],
            "source_workbook_sha256": source_manifest["expected_workbook_sha256"],
            "tenant_count": 8, "record_count": 160, "legacy_record_count": 56,
            "shared_sku_count": 3, "qualification_eligible": True,
            "access_policy": "evaluator_select_only", "agent_network_access": False,
            "raw_customer_id_retained": False, "raw_source_rows_retained": False,
            "agent_workspace_access": False, "provisioning_mode": "ephemeral_per_protected_job",
            "tenant_semantics": "synthetic_customer_id_partitions_not_organizations",
            "purpose": "M3-only item lookup, backward-compatible descriptive-field, and synthetic partition-isolation reference data",
        }
        self.qualification_dataset_payload = {
            "source": {
                "dataset_id": self.qualification_dataset["source_dataset_id"],
                "doi": self.qualification_dataset["source_doi"],
                "license": self.qualification_dataset["source_license"],
                "archive_sha256": self.qualification_dataset["source_archive_sha256"],
                "workbook_sha256": self.qualification_dataset["source_workbook_sha256"],
            },
            "tenants": [],
            "records": [],
            "legacy_records": [],
            "cross_tenant_shared_skus": ["SKU-A", "SKU-B", "SKU-C"],
        }
        self.qualification_summary = {
            "dataset_revision": self.qualification_dataset["dataset_revision"],
            "derived_dataset_sha256": self.qualification_dataset["dataset_sha256"],
            "source_archive_sha256": self.qualification_dataset["source_archive_sha256"],
            "source_workbook_sha256": self.qualification_dataset["source_workbook_sha256"],
            "tenant_count": 8, "record_count": 160, "legacy_record_count": 56,
            "cross_tenant_shared_skus": ["SKU-A", "SKU-B", "SKU-C"],
            "qualification_eligible": True,
        }
        trace_raw = b'{"type":"object"}\n'
        (self.e007 / "corpus.json").write_bytes(corpus_raw)
        (self.e007 / "trace.schema.json").write_bytes(trace_raw)

        reference_store = {
            "engine": "postgresql",
            "provisioned": True,
            "schema": "m3_reference",
            "manifest_table": "dataset_manifest",
            "reference_table": "reference_cases",
            "schema_revision": "m3-reference-schema-v1",
            "dataset_revision": "m3-reference-ci-v1",
            "dataset_sha256": "74dda13afd8f133ab067add4cb0f2cebc98207d10c08d540e99a889303828d80",
            "expected_case_count": 3,
            "purpose": "synthetic CI-only M3 reference fixture; not a model-qualification dataset",
            "qualification_eligible": False,
            "connection_secret_name": "M3_POSTGRES_DSN",
            "agent_network_access": False,
            "evaluator_role": "m3_evaluator",
            "network_mode": "host",
            "agent_network_mode": "none",
            "network_policy_id": "m3-evaluator-wireguard-v1",
            "network_interface": "wg0",
            "wireguard_secret_env": "M3_EVALUATOR_WIREGUARD_CONFIG",
            "database_cidr": "10.77.0.10/32",
            "provisioning_mode": "owner_managed_remote",
            "service_image": None,
            "require_tls": True,
        }
        self.cohort = {
            "schema_version": 1,
            "cohort_id": "M3-AGENT-CAPABILITY-2026-12-V1",
            "status": "ready_for_manual_dispatch",
            "preregistered": True,
            "execution_allowed": False,
            "no_apply": True,
            "tasks": [
                {"task_id": task_id, "public_task": f"experiments/e007/tasks/{task_id}.md"}
                for task_id in ("task-a", "task-b", "task-c")
            ],
            "model_tiers": {
                tier: {"model_id": f"{tier}-model", "model_revision": f"{tier}-revision"}
                for tier in ("strong", "medium", "weak")
            },
            "model_provider": "ollama",
            "immutable_model_versions": {
                tier: f"{tier}-revision" for tier in ("strong", "medium", "weak")
            },
            "repetitions_per_cell": 2,
            "randomization_seed": 42,
            "randomized_order": [
                f"{task_id}:{tier}"
                for tier in ("weak", "strong", "medium")
                for task_id in ("task-c", "task-a", "task-b")
            ],
            "sampling_parameters": {"temperature": 0.0, "top_p": 1.0, "seed": 42},
            "token_tool_wall_time_budgets": {
                "max_input_tokens": 1000,
                "max_output_tokens": 200,
                "max_tool_calls": 10,
                "max_wall_seconds": 300,
            },
            "per_run_cost_ceiling_usd": 0,
            "cohort_cost_ceiling_usd": 0,
            "runner": {
                "kind": "ephemeral-container",
                "image_digest": "registry.example/runner@sha256:" + "f" * 64,
                "hardware": "1 vCPU / 2 GiB",
            },
            "evaluator_isolation": {
                "implemented": True,
                "required": True,
                "agent_reference_data_separation_required": True,
                "reference_store": reference_store,
                "qualification_dataset": self.qualification_dataset,
                "owner_setup_required": [],
            },
            "candidate_hash_continuity": {"proposal_validation_plan_required": True},
            "raw_artifact_policy": {
                "preserve_failures": True,
                "preserve_timeouts": True,
                "preserve_ineligible": True,
                "unknown_cost_is_not_zero": True,
            },
            "run_lock_sha256_by_tier": {},
        }

        for tier in ("strong", "medium", "weak"):
            lock = {
                "schema_version": 4,
                "provider": "ollama",
                "model_id": f"{tier}-model",
                "model_revision": f"{tier}-revision",
                "tool_policy_sha256": "a" * 64,
                "tool_catalog_version": "e009-next-actions-advisory-v1",
                "context_limit": 8192,
                "agent_image": "registry.example/agent@sha256:" + "b" * 64,
                "evaluator_image": "registry.example/evaluator@sha256:" + "c" * 64,
                "corpus_sha256": sha256(corpus_raw),
                "trace_schema_sha256": sha256(trace_raw),
                "qualification_dataset": self.qualification_dataset,
                "postgres_reference": {
                    "connection_secret_env": "M3_POSTGRES_DSN",
                    "wireguard_secret_env": "M3_EVALUATOR_WIREGUARD_CONFIG",
                    "network_policy_id": "m3-evaluator-wireguard-v1",
                    "network_interface": "wg0",
                    "network_mode": "host",
                    "agent_network_mode": "none",
                    "database_cidr": "10.77.0.10/32",
                    "evaluator_role": "m3_evaluator",
                    "schema": "m3_reference",
                    "manifest_table": "dataset_manifest",
                    "reference_table": "reference_cases",
                    "expected_case_count": 3,
                    "purpose": "synthetic CI-only M3 reference fixture; not a model-qualification dataset",
                    "qualification_eligible": False,
                    "provisioning_mode": "owner_managed_remote",
                    "service_image": None,
                    "schema_revision": "m3-reference-schema-v1",
                    "dataset_revision": "m3-reference-ci-v1",
                    "dataset_sha256": "74dda13afd8f133ab067add4cb0f2cebc98207d10c08d540e99a889303828d80",
                    "require_tls": True,
                },
                "evaluator_command": ["python", "-m", "private_evaluator"],
                "randomization_seed": 42,
                "repetitions": 2,
                "limits": {"cpus": 1.0, "memory": "2g", "pids": 64, "wall_seconds": 300},
            }
            lock_raw = json.dumps(lock, sort_keys=True, separators=(",", ":")).encode("utf-8")
            (self.locks / f"{tier}.json").write_bytes(lock_raw)
            self.cohort["run_lock_sha256_by_tier"][tier] = sha256(lock_raw)

        cohort_raw = json.dumps(self.cohort, sort_keys=True, separators=(",", ":")).encode("utf-8")
        cohort_path = self.root / COHORT_RELATIVE_PATH
        cohort_path.parent.mkdir(parents=True, exist_ok=True)
        cohort_path.write_bytes(cohort_raw)
        registry = {
            "schema_version": 1,
            "records": [{
                "record_id": "M3-AGENT-CAPABILITY-2026-12-V1",
                "kind": "cohort_manifest",
                "path": COHORT_RELATIVE_PATH,
                "git_blob_sha1": git_blob_sha1(cohort_raw),
                "status": "ready_for_manual_dispatch",
                "no_apply": True,
                "decision_event_id": "DECISION-M3-COHORT-2026-12-19",
            }],
        }
        (self.root / REGISTRY_RELATIVE_PATH).write_text(
            json.dumps(registry), encoding="utf-8"
        )

    def tearDown(self):
        self.temp.cleanup()


    def environ(self):
        return {
            "M3_POSTGRES_DSN": VALID_DSN,
            "M3_EVALUATOR_WIREGUARD_CONFIG": VALID_WIREGUARD_CONFIG,
            "M3_EVALUATOR_NETWORK_POLICY": "m3-evaluator-wireguard-v1",
            "M3_EVALUATOR_NETWORK_INTERFACE": "wg0",
            "M3_EVALUATOR_DATABASE_CIDR": "10.77.0.10/32",
            "M3_QUALIFICATION_SOURCE_ARCHIVE_PATH": str(self.qualification_archive),
            "M3_QUALIFICATION_SOURCE_MANIFEST_PATH": str(self.qualification_manifest_path),
        }

    def _run(self, root=None, *, tier, environ, connect, network_interface_exists=None):
        with (
            patch.object(
                preflight_module, "build_dataset",
                return_value=(self.qualification_dataset_payload, self.qualification_summary),
            ),
            patch.object(
                preflight_module, "verify_qualification_store",
                return_value={
                    "qualification_dataset_loaded": True,
                    "qualification_dataset_revision": self.qualification_dataset["dataset_revision"],
                    "qualification_schema_revision": self.qualification_dataset["schema_revision"],
                    "qualification_dataset_sha256": self.qualification_dataset["dataset_sha256"],
                    "qualification_store_content_sha256": "e" * 64,
                    "qualification_store_digest_verified": True,
                    "qualification_store_read_only": True,
                },
            ),
        ):
            return run_preflight(
                root or self.root,
                tier=tier,
                environ=environ,
                connect=connect,
                network_interface_exists=network_interface_exists or (lambda name: name == "wg0"),
            )

    def test_preflight_validates_frozen_registry_lock_and_database(self):
        connection = FakeConnection()
        captured = {}

        def connect(dsn, **kwargs):
            captured.update({"dsn": dsn, **kwargs})
            return connection

        result = self._run(
            self.root,
            tier="strong",
            environ=self.environ(),
            connect=connect,
        )
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["tier"], "strong")
        self.assertFalse(result["execution_allowed"])
        self.assertTrue(result["no_apply"])
        self.assertTrue(result["network_policy_verified"])
        self.assertEqual(result["qualification_dataset_sha256"], self.qualification_dataset["dataset_sha256"])
        self.assertTrue(result["qualification_store_digest_verified"])
        self.assertEqual(result["qualification_store_content_sha256"], "e" * 64)
        self.assertTrue(result["private_network_verified"])
        self.assertEqual(captured["sslmode"], "verify-full")
        self.assertNotIn("private-pass", json.dumps(result))
        self.assertNotIn("private-db", json.dumps(result))
        self.assertNotIn("10.77.0.10", json.dumps(result))
        self.assertNotIn("PrivateKey", json.dumps(result))
        self.assertTrue(connection.closed)
        self.assertTrue(connection._cursor.closed)

    def test_synthetic_reference_fixture_cannot_authorize_execution(self):
        self.cohort["execution_allowed"] = True
        self.cohort["evaluator_isolation"]["qualification_dataset"]["qualification_eligible"] = False
        self._rewrite_cohort()
        with self.assertRaisesRegex(PreflightError, "m3_qualification_dataset_policy_invalid"):
            self._run(
                self.root, tier="strong", environ=self.environ(),
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )
    def test_draft_cohort_fails_before_database_connection(self):
        self.cohort["status"] = "draft"
        self._rewrite_cohort()
        with self.assertRaisesRegex(PreflightError, "m3_cohort_not_preregistered"):
            self._run(
                self.root, tier="strong", environ=self.environ(),
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )

    def test_unregistered_cohort_fails_before_database_connection(self):
        registry_path = self.root / REGISTRY_RELATIVE_PATH
        registry_path.write_text('{"schema_version":1,"records":[]}', encoding="utf-8")
        with self.assertRaisesRegex(PreflightError, "m3_cohort_not_registered"):
            self._run(
                self.root, tier="strong", environ=self.environ(),
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )

    def test_run_lock_digest_mismatch_fails_before_database_connection(self):
        path = self.locks / "strong.json"
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        with self.assertRaisesRegex(PreflightError, "m3_run_lock_digest_mismatch"):
            self._run(
                self.root, tier="strong", environ=self.environ(),
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )

    def test_missing_unselected_tier_lock_fails_before_database_connection(self):
        (self.locks / "weak.json").unlink()
        with self.assertRaisesRegex(PreflightError, "m3_run_lock_missing"):
            self._run(
                self.root, tier="strong", environ=self.environ(),
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )

    def test_missing_secret_fails_closed_without_connection(self):
        with self.assertRaisesRegex(ReferenceStoreError, "postgres_connection_secret_missing"):
            self._run(
                self.root, tier="strong", environ={},
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )

    def test_database_connection_errors_are_redacted(self):
        with self.assertRaisesRegex(
            ReferenceStoreError, "reference_store_connection_failed"
        ):
            self._run(
                self.root,
                tier="strong",
                environ=self.environ(),
                connect=lambda *args, **kwargs: (_ for _ in ()).throw(
                    RuntimeError("postgresql://private-user:private-pass@db/private")
                ),
            )

    def test_invalid_tier_fails_before_file_or_database_access(self):
        with self.assertRaisesRegex(PreflightError, "m3_model_tier_invalid"):
            self._run(
                self.root, tier="admin", environ={},
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )


    def test_missing_wireguard_secret_fails_before_database_connection(self):
        environment = self.environ()
        environment.pop("M3_EVALUATOR_WIREGUARD_CONFIG")
        with self.assertRaisesRegex(PreflightError, "wireguard_config_missing"):
            self._run(
                tier="strong", environ=environment,
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )

    def test_missing_or_mismatched_private_network_fails_before_database_connection(self):
        environment = self.environ()
        environment["M3_EVALUATOR_NETWORK_POLICY"] = "other-policy"
        with self.assertRaisesRegex(PreflightError, "m3_evaluator_network_policy_mismatch"):
            self._run(
                tier="strong", environ=environment,
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )
        with self.assertRaisesRegex(PreflightError, "wireguard_interface_missing"):
            self._run(
                tier="strong", environ=self.environ(),
                connect=lambda *args, **kwargs: self.fail("must not connect"),
                network_interface_exists=lambda name: False,
            )

    def test_full_tunnel_and_public_database_route_are_rejected(self):
        environment = self.environ()
        environment["M3_EVALUATOR_WIREGUARD_CONFIG"] = VALID_WIREGUARD_CONFIG.replace(
            "10.77.0.10/32", "0.0.0.0/0"
        )
        with self.assertRaisesRegex(PreflightError, "wireguard_allowed_ips_must_be_private"):
            self._run(
                tier="strong", environ=environment,
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )
        environment = self.environ()
        environment["M3_POSTGRES_DSN"] = VALID_DSN.replace("10.77.0.10", "8.8.8.8")
        with self.assertRaisesRegex(PreflightError, "postgres_dsn_host_outside_database_cidr"):
            self._run(
                tier="strong", environ=environment,
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )

    def _local_environ(self):
        environment = self.environ()
        environment.update({
            "M3_POSTGRES_DSN": "postgresql://m3_evaluator:ephemeral@127.0.0.1:5432/m3_reference?sslmode=disable",
            "M3_EVALUATOR_NETWORK_POLICY": "m3-evaluator-job-local-postgres-v1",
            "M3_EVALUATOR_NETWORK_INTERFACE": "lo",
            "M3_EVALUATOR_DATABASE_CIDR": "127.0.0.1/32",
        })
        return environment

    def _set_local_service_policy(self):
        reference = self.cohort["evaluator_isolation"]["reference_store"]
        reference.update({
            "network_policy_id": "m3-evaluator-job-local-postgres-v1",
            "network_interface": "lo",
            "wireguard_secret_env": None,
            "database_cidr": "127.0.0.1/32",
            "provisioning_mode": "ephemeral_per_protected_job",
            "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
            "require_tls": False,
        })
        for tier in ("strong", "medium", "weak"):
            lock_path = self.locks / f"{tier}.json"
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            lock["postgres_reference"].update({
                "network_policy_id": "m3-evaluator-job-local-postgres-v1",
                "network_interface": "lo",
                "wireguard_secret_env": None,
                "database_cidr": "127.0.0.1/32",
                "provisioning_mode": "ephemeral_per_protected_job",
                "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
                "require_tls": False,
            })
            lock_raw = json.dumps(lock, sort_keys=True, separators=(",", ":")).encode("utf-8")
            lock_path.write_bytes(lock_raw)
            self.cohort["run_lock_sha256_by_tier"][tier] = sha256(lock_raw)
        self._rewrite_cohort()

    def _internal_environ(self):
        environment = self.environ()
        environment.update({
            "M3_POSTGRES_DSN": "postgresql://m3_evaluator:ephemeral@172.30.0.2:5432/m3_reference?sslmode=disable",
            "M3_EVALUATOR_NETWORK_POLICY": "m3-evaluator-internal-network-v1",
            "M3_EVALUATOR_NETWORK_INTERFACE": "eth0",
            "M3_EVALUATOR_DATABASE_CIDR": "172.30.0.2/32",
        })
        return environment

    def _set_internal_service_policy(self):
        reference = self.cohort["evaluator_isolation"]["reference_store"]
        policy = {
            "network_mode": "bridge",
            "network_policy_id": "m3-evaluator-internal-network-v1",
            "network_interface": "eth0",
            "wireguard_secret_env": None,
            "database_cidr": "172.30.0.2/32",
            "provisioning_mode": "ephemeral_per_protected_job",
            "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
            "require_tls": False,
        }
        reference.update(policy)
        for tier in ("strong", "medium", "weak"):
            lock_path = self.locks / f"{tier}.json"
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            lock["postgres_reference"].update(policy)
            lock_raw = json.dumps(lock, sort_keys=True, separators=(",", ":")).encode("utf-8")
            lock_path.write_bytes(lock_raw)
            self.cohort["run_lock_sha256_by_tier"][tier] = sha256(lock_raw)
        self._rewrite_cohort()

    def test_preflight_accepts_internal_network_postgres_service(self):
        self._set_internal_service_policy()
        connection = FakeConnection(tls_active=False)
        captured = {}

        def connect(dsn, **kwargs):
            captured.update({"dsn": dsn, **kwargs})
            return connection

        result = self._run(
            self.root,
            tier="strong",
            environ=self._internal_environ(),
            connect=connect,
            network_interface_exists=lambda name: name == "eth0",
        )
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["internal_network_service_verified"])
        self.assertFalse(result["job_local_service_verified"])
        self.assertFalse(result["private_network_verified"])
        self.assertFalse(result["execution_allowed"])
        self.assertTrue(result["no_apply"])
        self.assertEqual(captured["sslmode"], "disable")
        self.assertNotIn("ephemeral", json.dumps(result))
        self.assertTrue(connection.closed)

    def test_internal_network_policy_rejects_other_hosts_and_missing_interface(self):
        self._set_internal_service_policy()
        environment = self._internal_environ()
        environment["M3_POSTGRES_DSN"] = environment["M3_POSTGRES_DSN"].replace(
            "172.30.0.2", "172.30.0.3"
        )
        with self.assertRaisesRegex(PreflightError, "postgres_dsn_must_use_internal_service"):
            self._run(
                self.root, tier="strong", environ=environment,
                connect=lambda *args, **kwargs: self.fail("must not connect"),
                network_interface_exists=lambda name: name == "eth0",
            )
        with self.assertRaisesRegex(PreflightError, "internal_postgres_interface_missing"):
            self._run(
                self.root, tier="strong", environ=self._internal_environ(),
                connect=lambda *args, **kwargs: self.fail("must not connect"),
                network_interface_exists=lambda name: False,
            )

    def test_preflight_accepts_loopback_only_ephemeral_postgres_service(self):
        self._set_local_service_policy()
        connection = FakeConnection(tls_active=False)
        captured = {}

        def connect(dsn, **kwargs):
            captured.update({"dsn": dsn, **kwargs})
            return connection

        result = self._run(
            self.root,
            tier="strong",
            environ=self._local_environ(),
            connect=connect,
            network_interface_exists=lambda name: name == "lo",
        )
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["job_local_service_verified"])
        self.assertFalse(result["private_network_verified"])
        self.assertFalse(result["execution_allowed"])
        self.assertTrue(result["no_apply"])
        self.assertEqual(captured["sslmode"], "disable")
        self.assertNotIn("ephemeral", json.dumps(result))

    def test_local_service_policy_rejects_non_loopback_database_route(self):
        self._set_local_service_policy()
        environment = self._local_environ()
        environment["M3_POSTGRES_DSN"] = "postgresql://m3_evaluator:ephemeral@10.77.0.10:5432/m3_reference?sslmode=disable"
        with self.assertRaisesRegex(PreflightError, "postgres_dsn_must_use_loopback"):
            self._run(
                self.root, tier="strong", environ=environment,
                connect=lambda *args, **kwargs: self.fail("must not connect"),
                network_interface_exists=lambda name: name == "lo",
            )

    def test_local_service_policy_requires_loopback_interface(self):
        self._set_local_service_policy()
        with self.assertRaisesRegex(PreflightError, "local_postgres_loopback_missing"):
            self._run(
                self.root, tier="strong", environ=self._local_environ(),
                connect=lambda *args, **kwargs: self.fail("must not connect"),
                network_interface_exists=lambda name: False,
            )
    def _rewrite_cohort(self):
        raw = json.dumps(self.cohort, sort_keys=True, separators=(",", ":")).encode("utf-8")
        (self.root / COHORT_RELATIVE_PATH).write_bytes(raw)
        registry_path = self.root / REGISTRY_RELATIVE_PATH
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        registry["records"][0]["git_blob_sha1"] = git_blob_sha1(raw)
        registry_path.write_text(json.dumps(registry), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
