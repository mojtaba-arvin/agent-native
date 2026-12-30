from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from evaluator.adapter import (
        AdapterError, SandboxLimits, build_evaluator_command, classify_trial_failure,
        run_evaluator, validate_candidate_task_membership,
        validate_public_score_summary, validate_run_lock,
    )
    from evaluator.repeated_trials import TrialError, aggregate_trials
    from evaluator.telemetry import TelemetryError, normalize_ollama, normalize_openai_compatible, normalize_usage, preserve_raw_trace
except ModuleNotFoundError:
    from adapter import (
        AdapterError, SandboxLimits, build_evaluator_command, classify_trial_failure,
        run_evaluator, validate_candidate_task_membership,
        validate_public_score_summary, validate_run_lock,
    )
    from repeated_trials import TrialError, aggregate_trials
    from telemetry import TelemetryError, normalize_ollama, normalize_openai_compatible, normalize_usage, preserve_raw_trace



class TelemetryTests(unittest.TestCase):
    def test_missing_fields_remain_unknown_not_zero(self):
        usage = normalize_usage({})
        self.assertIsNone(usage.input_tokens)
        self.assertIsNone(usage.output_tokens)
        self.assertIsNone(usage.cost_usd)
        self.assertIsNone(usage.tool_calls)
        self.assertIsNone(usage.retries)
        self.assertIsNone(usage.interventions)
        self.assertIsNone(usage.as_dict()["total_tokens"])

    def test_openai_compatible_usage_is_normalized(self):
        usage = normalize_openai_compatible({"usage": {"prompt_tokens": 12, "completion_tokens": 7}})
        self.assertEqual((usage.input_tokens, usage.output_tokens), (12, 7))
        self.assertEqual(usage.as_dict()["total_tokens"], 19)
        self.assertIsNone(usage.cost_usd)
        raw = {"usage": {"prompt_tokens": 12, "completion_tokens": 7}}
        self.assertEqual(usage.raw_sha256, hashlib.sha256(json.dumps(raw, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest())

    def test_ollama_usage_does_not_invent_cost_or_tool_counts(self):
        usage = normalize_ollama({"prompt_eval_count": 8, "eval_count": 4})
        self.assertEqual((usage.input_tokens, usage.output_tokens), (8, 4))
        self.assertIsNone(usage.cost_usd)
        self.assertIsNone(usage.tool_calls)

    def test_partial_usage_is_not_reported_as_complete(self):
        usage = normalize_openai_compatible({"usage": {"prompt_tokens": 8}})
        self.assertEqual(usage.input_tokens, 8)
        self.assertIsNone(usage.output_tokens)
        self.assertIsNone(usage.as_dict()["total_tokens"])

    def test_malformed_and_non_finite_usage_rejected(self):
        for record in ({"input_tokens": -1}, {"output_tokens": True}, {"cost_usd": float("nan")}, {"tool_calls": 1.5}):
            with self.subTest(record=record), self.assertRaises(TelemetryError):
                normalize_usage(record)

    def test_contradictory_provider_fields_rejected(self):
        with self.assertRaisesRegex(TelemetryError, "contradictory_input_tokens"):
            normalize_openai_compatible({"input_tokens": 10, "usage": {"prompt_tokens": 11}})

    def test_non_object_usage_rejected(self):
        with self.assertRaises(TelemetryError):
            normalize_openai_compatible({"usage": []})

    def test_raw_trace_is_preserved_byte_for_byte_and_create_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, destination = root / "raw.jsonl", root / "evidence" / "raw.jsonl"
            original = b'{"event":"provider\\nraw"}\\n'
            source.write_bytes(original)
            evidence = preserve_raw_trace(source, destination)
            self.assertEqual(destination.read_bytes(), original)
            self.assertEqual(evidence["bytes"], len(original))
            with self.assertRaisesRegex(TelemetryError, "destination_exists"):
                preserve_raw_trace(source, destination)


class RepeatedTrialTests(unittest.TestCase):
    def rows(self):
        return [
            {"trial_id": "t1", "task_id": "crud", "candidate_id": "model-a", "randomized_order": 2, "accepted": True, "input_tokens": 100, "cost_usd": None},
            {"trial_id": "t2", "task_id": "crud", "candidate_id": "model-a", "randomized_order": 1, "accepted": False, "input_tokens": None, "cost_usd": 0.02},
            {"trial_id": "t3", "task_id": "crud", "candidate_id": "model-a", "randomized_order": 3, "accepted": True, "input_tokens": 120, "cost_usd": 0.03},
        ]

    def test_randomized_repeated_trials_and_confidence_intervals(self):
        first = aggregate_trials(self.rows(), seed=42, bootstrap_samples=1000)
        second = aggregate_trials(self.rows(), seed=42, bootstrap_samples=1000)
        self.assertEqual(first, second)
        group = first["groups"][0]
        self.assertEqual(group["accepted"], 2)
        self.assertIsNotNone(group["acceptance_wilson_95"])
        self.assertEqual(group["randomized_order"], [1, 2, 3])
        self.assertFalse(group["metrics"]["input_tokens"]["complete"])
        self.assertEqual(group["metrics"]["input_tokens"]["observed"], 2)
        self.assertFalse(group["metrics"]["cost_usd"]["complete"])
        self.assertEqual(group["metrics"]["cost_usd"]["observed"], 2)

    def test_duplicate_trial_id_rejected(self):
        rows = self.rows()
        rows[1]["trial_id"] = "t1"
        with self.assertRaises(TrialError):
            aggregate_trials(rows, bootstrap_samples=1000)

    def test_duplicate_randomized_order_rejected_as_contradiction(self):
        rows = self.rows()
        rows[1]["randomized_order"] = 2
        with self.assertRaisesRegex(TrialError, "duplicate_randomized_order"):
            aggregate_trials(rows, bootstrap_samples=1000)

    def test_malformed_metrics_rejected(self):
        rows = self.rows()
        rows[0]["cost_usd"] = -0.1
        with self.assertRaises(TrialError):
            aggregate_trials(rows, bootstrap_samples=1000)


class EvaluatorAdapterTests(unittest.TestCase):
    def lock(self):
        return {
            "schema_version": 4,
            "provider": "local-ollama",
            "model_id": "provider/model",
            "model_revision": "sha256:" + "d" * 64,
            "tool_catalog_version": "tools-v1",
            "tool_policy_sha256": "a" * 64,
            "context_limit": 8192,
            "corpus_sha256": "e" * 64,
            "trace_schema_sha256": "f" * 64,
            "qualification_dataset": {
                "engine": "postgresql",
                "schema": "m3_qualification",
                "manifest_table": "dataset_manifest",
                "tenants_table": "tenants",
                "records_table": "records",
                "legacy_records_table": "legacy_records",
                "shared_skus_table": "shared_skus",
                "schema_revision": "m3-qualification-postgres-v1",
                "dataset_revision": "m3-uci-online-retail-qualification-v1",
                "dataset_sha256": "f57dc846afa065f696a3e083356cec9da45982a04382a71204fb98d9799fb6c7",
                "source_dataset_id": "uci-352",
                "source_doi": "10.24432/C5BW33",
                "source_license": "CC BY 4.0",
                "source_archive_sha256": "f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b",
                "source_workbook_sha256": "43465a06f2ccf7c8b5bd2892bc7defb52f97487934fe93b16ae4c3936424676d",
                "tenant_count": 8,
                "record_count": 160,
                "legacy_record_count": 56,
                "shared_sku_count": 3,
                "qualification_eligible": True,
                "access_policy": "evaluator_select_only",
                "agent_network_access": False,
                "raw_customer_id_retained": False,
                "raw_source_rows_retained": False,
                "agent_workspace_access": False,
                "provisioning_mode": "ephemeral_per_protected_job",
                "tenant_semantics": "synthetic_customer_id_partitions_not_organizations",
                "purpose": "M3-only item lookup, backward-compatible descriptive-field, and synthetic partition-isolation reference data",
            },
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
                "schema_revision": "schema-v1",
                "dataset_revision": "dataset-v1",
                "dataset_sha256": "a" * 64,
                "require_tls": True,
            },
            "randomization_seed": 42,
            "repetitions": 5,
            "limits": {"cpus": 1.0, "memory": "2g", "pids": 64, "wall_seconds": 900},
            "agent_image": "registry.example/agent@sha256:" + "b" * 64,
            "evaluator_image": "registry.example/evaluator@sha256:" + "c" * 64,
            "evaluator_command": ["python", "-m", "private_evaluator"],
        }

    def environ(self):
        return {
            "M3_POSTGRES_DSN": "postgresql://evaluator:private@10.77.0.10:5432/m3?sslmode=verify-full",
            "M3_EVALUATOR_WIREGUARD_CONFIG": (
                "[Interface]\n"
                "PrivateKey = AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=\n"
                "Address = 10.77.0.2/32\n"
                "[Peer]\n"
                "PublicKey = AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=\n"
                "Endpoint = 198.51.100.10:51820\n"
                "AllowedIPs = 10.77.0.10/32\n"
            ),
            "M3_EVALUATOR_NETWORK_POLICY": "m3-evaluator-wireguard-v1",
            "M3_EVALUATOR_NETWORK_INTERFACE": "wg0",
            "M3_EVALUATOR_DATABASE_CIDR": "10.77.0.10/32",
        }

    def write_candidate(self, workspace: Path) -> Path:
        payload = {
            "operation": "inventory.topology_smoke",
            "resource": "/inventory/items/smoke",
            "value": {"quantity": 1},
        }
        canonical = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()
        document = {
            "schema_version": "m3-candidate-v1",
            "task_id": "task-a",
            "no_apply": True,
            "apply_invoked": False,
            "candidate": payload,
            "phases": {
                phase: {"candidate_sha256": digest}
                for phase in ("proposal", "validation", "plan")
            },
        }
        path = workspace / "candidate.json"
        path.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
        path.chmod(0o600)
        return path

    def build(self, root: Path, candidate: Path, *, environ=None, interface_exists=None, lock=None, in_container=False, docker_socket_exists=None):
        lock = self.lock() if lock is None else lock
        return build_evaluator_command(
            image=lock["evaluator_image"],
            workspace=root / "workspace",
            candidate=candidate,
            output=root / "output",
            command=lock["evaluator_command"],
            postgres_reference=lock["postgres_reference"],
            environ=self.environ() if environ is None else environ,
            network_interface_exists=(lambda name: name == "wg0") if interface_exists is None else interface_exists,
            docker_socket_exists=docker_socket_exists,
            in_container=in_container,
            limits=SandboxLimits(),
        )

    def test_run_lock_requires_digest_pins_and_network_contract(self):
        validate_run_lock(self.lock())
        bad_image = self.lock()
        bad_image["evaluator_image"] = "registry.example/evaluator:latest"
        with self.assertRaises(AdapterError):
            validate_run_lock(bad_image)
        bad_network = self.lock()
        bad_network["postgres_reference"]["network_mode"] = "none"
        with self.assertRaises(AdapterError):
            validate_run_lock(bad_network)

    def test_internal_network_policy_uses_fixed_service_and_no_wireguard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            lock = self.lock()
            reference = lock["postgres_reference"]
            reference.update({
                "wireguard_secret_env": None,
                "network_policy_id": "m3-evaluator-internal-network-v1",
                "network_interface": "eth0",
                "network_mode": "bridge",
                "database_cidr": "172.30.0.2/32",
                "require_tls": False,
                "provisioning_mode": "ephemeral_per_protected_job",
                "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
            })
            validate_run_lock(lock)
            environment = {
                "M3_POSTGRES_DSN": "postgresql://m3_evaluator:ephemeral@172.30.0.2:5432/m3_reference?sslmode=disable",
                "M3_EVALUATOR_NETWORK_POLICY": "m3-evaluator-internal-network-v1",
                "M3_EVALUATOR_NETWORK_INTERFACE": "eth0",
                "M3_EVALUATOR_DATABASE_CIDR": "172.30.0.2/32",
            }
            command = self.build(
                root, candidate, environ=environment,
                interface_exists=lambda name: name == "eth0", lock=lock,
            )
            rendered = " ".join(command)
            self.assertIn("--network=m3-evaluator-internal", command)
            self.assertNotIn("--network=host", command)
            self.assertIn("M3_POSTGRES_DSN", command)
            self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", command)
            self.assertNotIn(environment["M3_POSTGRES_DSN"], rendered)

    def test_direct_container_mode_runs_lock_command_without_nested_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            lock = self.lock()
            lock["postgres_reference"].update({
                "wireguard_secret_env": None,
                "network_policy_id": "m3-evaluator-internal-network-v1",
                "network_interface": "eth0",
                "network_mode": "bridge",
                "database_cidr": "172.30.0.2/32",
                "require_tls": False,
                "provisioning_mode": "ephemeral_per_protected_job",
                "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
            })
            environment = {
                "M3_POSTGRES_DSN": "postgresql://m3_evaluator:ephemeral@172.30.0.2:5432/m3_reference?sslmode=disable",
                "M3_EVALUATOR_NETWORK_POLICY": "m3-evaluator-internal-network-v1",
                "M3_EVALUATOR_NETWORK_INTERFACE": "eth0",
                "M3_EVALUATOR_DATABASE_CIDR": "172.30.0.2/32",
                "M3_EVALUATOR_CONTAINER": "true",
            }
            command = self.build(
                root, candidate, environ=environment, lock=lock,
                interface_exists=lambda name: name == "eth0",
                in_container=True, docker_socket_exists=lambda: False,
            )
            self.assertEqual(command, lock["evaluator_command"])
            self.assertNotIn("docker", command)

    def test_direct_container_mode_fails_closed_without_container_marker_or_with_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            lock = self.lock()
            lock["postgres_reference"].update({
                "wireguard_secret_env": None,
                "network_policy_id": "m3-evaluator-internal-network-v1",
                "network_interface": "eth0",
                "network_mode": "bridge",
                "database_cidr": "172.30.0.2/32",
                "require_tls": False,
                "provisioning_mode": "ephemeral_per_protected_job",
                "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
            })
            environment = {
                "M3_POSTGRES_DSN": "postgresql://m3_evaluator:ephemeral@172.30.0.2:5432/m3_reference?sslmode=disable",
                "M3_EVALUATOR_NETWORK_POLICY": "m3-evaluator-internal-network-v1",
                "M3_EVALUATOR_NETWORK_INTERFACE": "eth0",
                "M3_EVALUATOR_DATABASE_CIDR": "172.30.0.2/32",
            }
            with self.assertRaisesRegex(AdapterError, "direct_mode_requires_evaluator_container"):
                self.build(root, candidate, environ=environment, lock=lock,
                           interface_exists=lambda name: name == "eth0", in_container=True)
            environment["M3_EVALUATOR_CONTAINER"] = "true"
            with self.assertRaisesRegex(AdapterError, "docker_socket_must_not_be_mounted"):
                self.build(root, candidate, environ=environment, lock=lock,
                           interface_exists=lambda name: name == "eth0", in_container=True,
                           docker_socket_exists=lambda: True)

    def test_command_uses_wireguard_host_network_and_passes_only_dsn_env_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            environment = self.environ()
            command = self.build(root, candidate, environ=environment)
            rendered = " ".join(command)
            self.assertIn("--network=host", command)
            self.assertNotIn("--network=none", command)
            self.assertIn("--read-only", command)
            self.assertIn("--cap-drop=ALL", command)
            self.assertIn("M3_POSTGRES_DSN", command)
            self.assertIn("PGSSLMODE=verify-full", command)
            self.assertIn("M3_EVALUATOR_ROLE=m3_evaluator", command)
            self.assertTrue(any("dst=/input/candidate,readonly" in item for item in command))
            self.assertFalse(any("oracle" in item.lower() for item in command))
            self.assertNotIn(environment["M3_POSTGRES_DSN"], rendered)
            self.assertNotIn(environment["M3_EVALUATOR_WIREGUARD_CONFIG"], rendered)
            self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", command)

    def test_missing_postgres_or_wireguard_secret_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            for key, code in (
                ("M3_POSTGRES_DSN", "postgres_connection_secret_missing"),
                ("M3_EVALUATOR_WIREGUARD_CONFIG", "wireguard_config_missing"),
            ):
                environment = self.environ()
                environment.pop(key)
                with self.subTest(key=key), self.assertRaisesRegex(AdapterError, code):
                    self.build(root, candidate, environ=environment)

    def test_private_route_requires_matching_policy_and_live_interface(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            environment = self.environ()
            environment["M3_EVALUATOR_NETWORK_POLICY"] = "other-policy"
            with self.assertRaisesRegex(AdapterError, "m3_evaluator_network_policy_mismatch"):
                self.build(root, candidate, environ=environment)
            with self.assertRaisesRegex(AdapterError, "wireguard_interface_missing"):
                self.build(root, candidate, interface_exists=lambda name: False)

    def test_private_route_rejects_dsn_outside_pinned_database_cidr(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            environment = self.environ()
            environment["M3_POSTGRES_DSN"] = "postgresql://evaluator:private@8.8.8.8:5432/m3"
            with self.assertRaisesRegex(AdapterError, "postgres_dsn_host_outside_database_cidr"):
                self.build(root, candidate, environ=environment)

    def test_evaluator_output_must_be_empty_before_container_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            output = root / "output"
            output.mkdir()
            (output / "stale-score.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(AdapterError, "evaluator_output_must_be_empty"):
                self.build(root, candidate)

    def test_candidate_symlink_and_outside_workspace_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            real = self.write_candidate(workspace)
            link = workspace / "candidate-link.json"
            link.symlink_to(real)
            with self.assertRaisesRegex(AdapterError, "candidate_must_not_be_symlink"):
                self.build(root, link)
            outside = root / "outside.json"
            outside.write_bytes(real.read_bytes())
            with self.assertRaisesRegex(AdapterError, "candidate_must_be_inside_workspace"):
                self.build(root, outside)

    def test_candidate_must_belong_to_frozen_cohort(self):
        candidate = {"task_id": "task-a"}
        cohort = {"tasks": [{"task_id": "task-a"}, {"task_id": "task-b"}]}
        validate_candidate_task_membership(candidate, cohort)
        with self.assertRaisesRegex(AdapterError, "candidate_task_not_in_preregistered_cohort"):
            validate_candidate_task_membership({"task_id": "unregistered-task"}, cohort)

    def test_candidate_schema_and_private_material_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            document = json.loads(candidate.read_text(encoding="utf-8"))
            document["schema_version"] = "m3-candidate-v0"
            candidate.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(AdapterError, "candidate_schema_invalid"):
                self.build(root, candidate)

            document["schema_version"] = "m3-candidate-v1"
            document["postgres_dsn"] = "postgresql://secret"
            candidate.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(AdapterError, "private_material_in_candidate"):
                self.build(root, candidate)

    def test_candidate_payload_changed_after_hashing_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            candidate = self.write_candidate(workspace)
            document = json.loads(candidate.read_text(encoding="utf-8"))
            document["candidate"]["value"]["quantity"] = 999
            candidate.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(AdapterError, "candidate_payload_hash_mismatch"):
                self.build(root, candidate)

    def public_score(self):
        return {
            "schema_version": "m3-public-score-v1",
            "cohort_id": "M3-TEST-COHORT",
            "task_id": "task-a",
            "tier": "strong",
            "model_id": "provider/model",
            "model_revision": "sha256:" + "d" * 64,
            "candidate_sha256": "a" * 64,
            "dataset_revision": "dataset-v1",
            "dataset_sha256": "c" * 64,
            "status": "completed",
            "accepted": True,
            "score": 0.9,
            "public_failure_class": "none",
            "evidence_sha256": "b" * 64,
        }

    def public_score_expected(self):
        score = self.public_score()
        return {
            key: score[key]
            for key in (
                "cohort_id", "task_id", "tier", "model_id", "model_revision",
                "candidate_sha256", "dataset_revision", "dataset_sha256",
            )
        }

    def test_public_score_accepts_only_expected_sanitized_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            output.mkdir(mode=0o700)
            score_path = output / "score.json"
            score_path.write_text(json.dumps(self.public_score()), encoding="utf-8")
            score_path.chmod(0o644)
            summary = validate_public_score_summary(output, self.public_score_expected())
            self.assertEqual(summary["score"], 0.9)
            self.assertEqual(score_path.stat().st_mode & 0o777, 0o600)

    def test_public_score_rejects_private_fields_extra_files_and_mismatched_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            output.mkdir(mode=0o700)
            score_path = output / "score.json"
            document = self.public_score()
            document["private_diagnostic"] = "hidden assertion"
            score_path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(AdapterError, "public_score_fields_invalid"):
                validate_public_score_summary(output, self.public_score_expected())

            document = self.public_score()
            document["candidate_sha256"] = "f" * 64
            score_path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(AdapterError, "public_score_candidate_sha256_mismatch"):
                validate_public_score_summary(output, self.public_score_expected())

            score_path.write_text(json.dumps(self.public_score()), encoding="utf-8")
            (output / "unexpected.txt").write_text("private", encoding="utf-8")
            with self.assertRaisesRegex(AdapterError, "public_score_output_must_contain_only_score_json"):
                validate_public_score_summary(output, self.public_score_expected())

    def test_public_score_rejects_inconsistent_failure_and_non_finite_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            output.mkdir(mode=0o700)
            score_path = output / "score.json"
            document = self.public_score()
            document.update({
                "status": "failed",
                "accepted": False,
                "score": 0.9,
                "public_failure_class": "agent_failure",
            })
            score_path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(AdapterError, "public_score_failure_inconsistent"):
                validate_public_score_summary(output, self.public_score_expected())
            score_path.write_text(
                json.dumps(self.public_score()).replace("0.9", "NaN"),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(AdapterError, "public_score_non_finite_number"):
                validate_public_score_summary(output, self.public_score_expected())

    def test_failure_domains_are_distinct(self):
        self.assertEqual(classify_trial_failure(sandbox_ok=False), "sandbox_failure")
        self.assertEqual(classify_trial_failure(agent_exit=1, evaluator_exit=0), "agent_failure")
        self.assertEqual(classify_trial_failure(agent_exit=0, evaluator_exit=1), "evaluator_failure")
        self.assertEqual(classify_trial_failure(agent_exit=0, evaluator_exit=0), "completed")
        self.assertEqual(classify_trial_failure(agent_exit=0, evaluator_exit=0, evaluator_timed_out=True), "evaluator_timeout")
        self.assertEqual(classify_trial_failure(agent_exit=-1, agent_timed_out=True, evaluator_exit=0), "agent_timeout")
        self.assertEqual(classify_trial_failure(agent_exit=0, evaluator_exit=None), "evaluator_not_started")

    def test_evaluator_output_is_retained_privately_but_never_returned(self):
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "private"
            result = run_evaluator(
                [sys.executable, "-c",
                 "import sys; print('private-evaluator-secret'); print('private-diagnostic', file=sys.stderr)"],
                timeout=5,
                private_log_dir=private,
            )
            self.assertEqual(result["status"], "evaluator_passed")
            self.assertNotIn("private-evaluator-secret", json.dumps(result))
            self.assertNotIn("private-diagnostic", json.dumps(result))
            stdout = private / "evaluator.stdout.raw"
            stderr = private / "evaluator.stderr.raw"
            self.assertEqual(stdout.read_text(encoding="utf-8"), "private-evaluator-secret" + chr(10))
            self.assertEqual(stderr.read_text(encoding="utf-8"), "private-diagnostic" + chr(10))
            self.assertEqual(result["stdout_sha256"], hashlib.sha256(stdout.read_bytes()).hexdigest())
            self.assertEqual(result["stderr_sha256"], hashlib.sha256(stderr.read_bytes()).hexdigest())
            self.assertEqual(result["stdout_bytes"], stdout.stat().st_size)
            self.assertEqual(private.stat().st_mode & 0o777, 0o700)
            self.assertEqual(stdout.stat().st_mode & 0o777, 0o600)
            self.assertEqual(stderr.stat().st_mode & 0o777, 0o600)

    def test_evaluator_rejects_world_readable_private_log_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "public"
            private.mkdir(mode=0o755)
            private.chmod(0o755)
            with self.assertRaisesRegex(AdapterError, "private_log_dir_must_be_owner_only_0700"):
                run_evaluator(
                    [sys.executable, "-c", "print('not-run')"],
                    timeout=5,
                    private_log_dir=private,
                )

    def test_evaluator_rejects_symlinked_private_log_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "private"
            target.mkdir(mode=0o700)
            link = root / "private-link"
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(AdapterError, "private_log_dir_must_not_traverse_symlink"):
                run_evaluator(
                    [sys.executable, "-c", "print('not-run')"],
                    timeout=5,
                    private_log_dir=link,
                )

    def test_evaluator_timeout_keeps_partial_output_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "private"
            result = run_evaluator(
                [sys.executable, "-c",
                 "import time; print('partial-private-secret', flush=True); time.sleep(3)"],
                timeout=1,
                private_log_dir=private,
            )
            self.assertEqual(result["status"], "evaluator_timeout")
            self.assertNotIn("partial-private-secret", json.dumps(result))
            self.assertIn("partial-private-secret", (private / "evaluator.stdout.raw").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
