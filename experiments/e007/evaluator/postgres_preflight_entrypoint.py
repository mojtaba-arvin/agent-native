#!/usr/bin/env python3
"""Fail-closed, preflight-only entrypoint for the protected M3 PostgreSQL job."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.m3_qualification_dataset import build_dataset
from scripts.m3_qualification_store import SCHEMA_REVISION, verify_qualification_store

try:
    from .adapter import AdapterError, validate_run_lock
    from .postgres_reference import ReferenceStoreError, verify_reference_store_from_environment
    from .wireguard_config import WireGuardConfigError, validate_internal_postgres_dsn, validate_local_postgres_dsn, validate_postgres_dsn_route, validate_wireguard_config
except ImportError:
    from adapter import AdapterError, validate_run_lock
    from postgres_reference import ReferenceStoreError, verify_reference_store_from_environment
    from wireguard_config import WireGuardConfigError, validate_internal_postgres_dsn, validate_local_postgres_dsn, validate_postgres_dsn_route, validate_wireguard_config

TIERS = ("strong", "medium", "weak")
COHORT_RELATIVE_PATH = "experiments/e007/m3-cohort-preregistration.json"
REGISTRY_RELATIVE_PATH = "research/registry/preregistrations.json"
LOCK_RELATIVE_TEMPLATE = "experiments/e007/evaluator/run-locks/{tier}.json"
DIGEST_IMAGE = re.compile(r"^[A-Za-z0-9./:_-]+@sha256:[a-f0-9]{64}$")
SHA256 = re.compile(r"^[a-f0-9]{64}$")


class PreflightError(ValueError):
    """Stable, non-sensitive cohort preflight failure."""


def _read_object(path: Path, code: str) -> tuple[dict[str, Any], bytes]:
    if path.is_symlink():
        raise PreflightError(code)
    try:
        raw = path.read_bytes()
        value = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PreflightError(code) from error
    if not isinstance(value, dict):
        raise PreflightError(code)
    return value, raw


def _git_blob_sha1(raw: bytes) -> str:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha1(header + raw).hexdigest()


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _positive_int(value: Any) -> bool:
    return type(value) is int and value > 0


def _reject_secret_material(value: Any) -> None:
    forbidden_keys = {"dsn", "password", "connection_string", "secret_value", "credential_value", "api_key"}
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str) and key.lower() in forbidden_keys:
                raise PreflightError("private_connection_material_in_manifest")
            _reject_secret_material(child)
    elif isinstance(value, list):
        for child in value:
            _reject_secret_material(child)
    elif isinstance(value, str) and value.lower().startswith(("postgres://", "postgresql://")):
        raise PreflightError("private_connection_material_in_manifest")


def _validate_cohort(
    cohort: dict[str, Any], tier: str, root: Path
) -> tuple[dict[str, Any], dict[str, Any]]:
    if cohort.get("schema_version") != 1:
        raise PreflightError("m3_cohort_schema_invalid")
    if not isinstance(cohort.get("cohort_id"), str) or not cohort["cohort_id"].strip():
        raise PreflightError("m3_cohort_id_missing")
    if (
        cohort.get("status") not in {"frozen", "ready_for_manual_dispatch"}
        or cohort.get("preregistered") is not True
        or cohort.get("no_apply") is not True
        or type(cohort.get("execution_allowed")) is not bool
    ):
        raise PreflightError("m3_cohort_not_preregistered")

    tasks = cohort.get("tasks")
    if not isinstance(tasks, list) or len(tasks) != 3:
        raise PreflightError("m3_task_set_incomplete")
    task_ids: list[str] = []
    for task in tasks:
        if not isinstance(task, dict):
            raise PreflightError("m3_task_set_invalid")
        task_id, public_task = task.get("task_id"), task.get("public_task")
        if not isinstance(task_id, str) or not task_id or not isinstance(public_task, str):
            raise PreflightError("m3_task_set_invalid")
        task_path = root / public_task
        if task_path.is_symlink() or not task_path.is_file() or root.resolve() not in task_path.resolve().parents:
            raise PreflightError("m3_public_task_missing")
        task_ids.append(task_id)
    if len(set(task_ids)) != 3:
        raise PreflightError("m3_task_ids_not_unique")

    tiers = cohort.get("model_tiers")
    versions = cohort.get("immutable_model_versions")
    if not isinstance(tiers, dict) or set(tiers) != set(TIERS):
        raise PreflightError("m3_model_tiers_incomplete")
    if not isinstance(versions, dict) or set(versions) != set(TIERS):
        raise PreflightError("m3_model_versions_incomplete")
    for model_tier in TIERS:
        model = tiers[model_tier]
        if not isinstance(model, dict):
            raise PreflightError("m3_model_tiers_incomplete")
        model_id, revision = model.get("model_id"), model.get("model_revision")
        if not isinstance(model_id, str) or not model_id.strip():
            raise PreflightError("m3_model_identity_incomplete")
        if not isinstance(revision, str) or not revision.strip() or versions.get(model_tier) != revision:
            raise PreflightError("m3_model_revision_mismatch")
    provider = cohort.get("model_provider")
    if not isinstance(provider, str) or not provider.strip():
        raise PreflightError("m3_model_provider_missing")

    repetitions = cohort.get("repetitions_per_cell")
    seed = cohort.get("randomization_seed")
    if not _positive_int(repetitions) or type(seed) is not int or seed < 0:
        raise PreflightError("m3_trial_design_incomplete")
    expected_order = {f"{task_id}:{model_tier}" for task_id in task_ids for model_tier in TIERS}
    order = cohort.get("randomized_order")
    if (
        not isinstance(order, list)
        or len(order) != 9
        or any(not isinstance(item, str) for item in order)
        or len(set(order)) != 9
        or set(order) != expected_order
    ):
        raise PreflightError("m3_randomized_order_invalid")

    sampling = cohort.get("sampling_parameters")
    if (
        not isinstance(sampling, dict)
        or not {"temperature", "top_p", "seed"}.issubset(sampling)
        or type(sampling.get("seed")) is not int
        or sampling["seed"] < 0
    ):
        raise PreflightError("m3_sampling_parameters_missing")
    budgets = cohort.get("token_tool_wall_time_budgets")
    required_budgets = {"max_input_tokens", "max_output_tokens", "max_tool_calls", "max_wall_seconds"}
    if not isinstance(budgets, dict) or not required_budgets.issubset(budgets):
        raise PreflightError("m3_trial_budgets_incomplete")
    if any(not _positive_int(budgets[key]) for key in required_budgets):
        raise PreflightError("m3_trial_budgets_invalid")
    for key in ("per_run_cost_ceiling_usd", "cohort_cost_ceiling_usd"):
        amount = cohort.get(key)
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount != 0:
            raise PreflightError("m3_paid_execution_not_authorized")

    runner = cohort.get("runner")
    if not isinstance(runner, dict):
        raise PreflightError("m3_runner_incomplete")
    if not all(isinstance(runner.get(key), str) and runner[key].strip() for key in ("kind", "hardware")):
        raise PreflightError("m3_runner_incomplete")
    if not isinstance(runner.get("image_digest"), str) or not DIGEST_IMAGE.fullmatch(runner["image_digest"]):
        raise PreflightError("m3_runner_image_not_pinned")

    isolation = cohort.get("evaluator_isolation")
    if not isinstance(isolation, dict) or isolation.get("implemented") is not True:
        raise PreflightError("m3_evaluator_isolation_not_verified")
    if isolation.get("required") is not True or isolation.get("agent_reference_data_separation_required") is not True:
        raise PreflightError("m3_evaluator_isolation_contract_invalid")
    reference_store = isolation.get("reference_store")
    required_reference_fields = {
        "engine", "provisioned", "schema", "manifest_table", "schema_revision",
        "dataset_revision", "dataset_sha256", "connection_secret_name",
        "agent_network_access", "evaluator_role", "network_mode",
        "agent_network_mode", "network_policy_id", "network_interface",
        "wireguard_secret_env", "database_cidr", "reference_table",
        "expected_case_count", "purpose", "qualification_eligible",
        "provisioning_mode", "service_image", "require_tls",
    }
    if not isinstance(reference_store, dict) or not required_reference_fields.issubset(reference_store):
        raise PreflightError("m3_reference_store_incomplete")
    if reference_store.get("engine") != "postgresql" or reference_store.get("provisioned") is not True:
        raise PreflightError("m3_reference_store_not_provisioned")
    if reference_store.get("agent_network_access") is not False:
        raise PreflightError("m3_agent_database_route_not_denied")
    if reference_store.get("connection_secret_name") != "M3_POSTGRES_DSN":
        raise PreflightError("m3_connection_secret_scope_invalid")
    if reference_store.get("agent_network_mode") != "none":
        raise PreflightError("m3_network_mode_invalid")
    policy = reference_store.get("network_policy_id")
    if policy == "m3-evaluator-job-local-postgres-v1":
        if reference_store.get("network_mode") != "host":
            raise PreflightError("m3_network_mode_invalid")
        expected_local = {
            "network_interface": "lo",
            "database_cidr": "127.0.0.1/32",
            "wireguard_secret_env": None,
            "require_tls": False,
            "provisioning_mode": "ephemeral_per_protected_job",
            "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
        }
        if any(reference_store.get(key) != value for key, value in expected_local.items()):
            raise PreflightError("m3_local_postgres_policy_invalid")
    elif policy == "m3-evaluator-internal-network-v1":
        expected_internal = {
            "network_mode": "bridge",
            "network_interface": "eth0",
            "database_cidr": "172.30.0.2/32",
            "wireguard_secret_env": None,
            "require_tls": False,
            "provisioning_mode": "ephemeral_per_protected_job",
            "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
        }
        if any(reference_store.get(key) != value for key, value in expected_internal.items()):
            raise PreflightError("m3_internal_postgres_policy_invalid")
    elif policy == "m3-evaluator-wireguard-v1":
        if reference_store.get("network_mode") != "host":
            raise PreflightError("m3_network_mode_invalid")
        expected_remote = {
            "network_interface": "wg0",
            "wireguard_secret_env": "M3_EVALUATOR_WIREGUARD_CONFIG",
            "require_tls": True,
            "provisioning_mode": "owner_managed_remote",
            "service_image": None,
        }
        if any(reference_store.get(key) != value for key, value in expected_remote.items()):
            raise PreflightError("m3_wireguard_policy_invalid")
        if not isinstance(reference_store.get("database_cidr"), str) or not reference_store["database_cidr"].strip():
            raise PreflightError("m3_database_cidr_missing")
    else:
        raise PreflightError("m3_network_policy_invalid")
    if not isinstance(reference_store.get("evaluator_role"), str) or not reference_store["evaluator_role"]:
        raise PreflightError("m3_evaluator_role_missing")
    for key in ("schema", "manifest_table", "reference_table", "schema_revision", "dataset_revision", "purpose"):
        if not isinstance(reference_store.get(key), str) or not reference_store[key].strip():
            raise PreflightError("m3_reference_store_incomplete")
    if type(reference_store.get("expected_case_count")) is not int or reference_store["expected_case_count"] < 1:
        raise PreflightError("m3_reference_case_count_invalid")
    if reference_store.get("qualification_eligible") is not False:
        raise PreflightError("m3_synthetic_reference_must_remain_nonqualifying")
    if not isinstance(reference_store.get("dataset_sha256"), str) or not SHA256.fullmatch(reference_store["dataset_sha256"]):
        raise PreflightError("m3_reference_dataset_digest_invalid")

    qualification_dataset = isolation.get("qualification_dataset")
    required_qualification_fields = {
        "engine", "schema", "manifest_table", "tenants_table", "records_table",
        "legacy_records_table", "shared_skus_table", "schema_revision",
        "dataset_revision", "dataset_sha256", "source_dataset_id", "source_doi",
        "source_license", "source_archive_sha256", "source_workbook_sha256",
        "tenant_count", "record_count", "legacy_record_count", "shared_sku_count",
        "qualification_eligible", "access_policy", "agent_network_access",
        "raw_customer_id_retained", "raw_source_rows_retained",
        "agent_workspace_access", "provisioning_mode", "tenant_semantics", "purpose",
    }
    if not isinstance(qualification_dataset, dict) or not required_qualification_fields.issubset(qualification_dataset):
        raise PreflightError("m3_qualification_dataset_incomplete")
    expected_qualification_constants = {
        "engine": "postgresql",
        "schema": "m3_qualification",
        "manifest_table": "dataset_manifest",
        "tenants_table": "tenants",
        "records_table": "records",
        "legacy_records_table": "legacy_records",
        "shared_skus_table": "shared_skus",
        "schema_revision": SCHEMA_REVISION,
        "qualification_eligible": True,
        "access_policy": "evaluator_select_only",
        "agent_network_access": False,
        "raw_customer_id_retained": False,
        "raw_source_rows_retained": False,
        "agent_workspace_access": False,
        "provisioning_mode": "ephemeral_per_protected_job",
        "tenant_semantics": "synthetic_customer_id_partitions_not_organizations",
    }
    if any(qualification_dataset.get(key) != value for key, value in expected_qualification_constants.items()):
        raise PreflightError("m3_qualification_dataset_policy_invalid")
    for key in ("dataset_sha256", "source_archive_sha256", "source_workbook_sha256"):
        if not isinstance(qualification_dataset.get(key), str) or not SHA256.fullmatch(qualification_dataset[key]):
            raise PreflightError("m3_qualification_dataset_digest_invalid")
    source_manifest, _ = _read_object(
        root / "experiments/e007/reference-fixtures/m3-qualification-source.json",
        "m3_qualification_source_manifest_invalid",
    )
    expected_source_values = {
        "dataset_revision": source_manifest["dataset_revision"],
        "dataset_sha256": source_manifest["expected_dataset_sha256"],
        "source_dataset_id": source_manifest["source_dataset_id"],
        "source_doi": source_manifest["doi"],
        "source_license": source_manifest["license"],
        "source_archive_sha256": source_manifest["source_archive_sha256"],
        "source_workbook_sha256": source_manifest["expected_workbook_sha256"],
        "tenant_count": source_manifest["max_tenants"],
        "record_count": source_manifest["max_tenants"] * source_manifest["records_per_tenant"],
    }
    if any(qualification_dataset.get(key) != value for key, value in expected_source_values.items()):
        raise PreflightError("m3_qualification_dataset_source_pin_mismatch")
    if (
        type(qualification_dataset.get("legacy_record_count")) is not int
        or not 0 < qualification_dataset["legacy_record_count"] <= qualification_dataset["record_count"]
        or type(qualification_dataset.get("shared_sku_count")) is not int
        or qualification_dataset["shared_sku_count"] < source_manifest["min_shared_skus"]
        or not isinstance(qualification_dataset.get("purpose"), str)
        or not qualification_dataset["purpose"].strip()
    ):
        raise PreflightError("m3_qualification_dataset_counts_invalid")
    owner_setup = isolation.get("owner_setup_required")
    if not isinstance(owner_setup, list) or owner_setup:
        raise PreflightError("m3_owner_setup_incomplete")

    continuity = cohort.get("candidate_hash_continuity")
    if not isinstance(continuity, dict) or continuity.get("proposal_validation_plan_required") is not True:
        raise PreflightError("m3_candidate_hash_continuity_missing")
    artifact_policy = cohort.get("raw_artifact_policy")
    required_artifact_flags = {
        "preserve_failures", "preserve_timeouts", "preserve_ineligible", "unknown_cost_is_not_zero"
    }
    if not isinstance(artifact_policy, dict) or any(artifact_policy.get(key) is not True for key in required_artifact_flags):
        raise PreflightError("m3_raw_artifact_policy_incomplete")

    lock_hashes = cohort.get("run_lock_sha256_by_tier")
    if not isinstance(lock_hashes, dict) or set(lock_hashes) != set(TIERS):
        raise PreflightError("m3_run_lock_pins_incomplete")
    if any(not isinstance(value, str) or not SHA256.fullmatch(value) for value in lock_hashes.values()):
        raise PreflightError("m3_run_lock_pins_invalid")
    _reject_secret_material(cohort)
    return reference_store, qualification_dataset


def _validate_registry(registry: dict[str, Any], cohort_sha1: str) -> None:
    records = registry.get("records")
    if not isinstance(records, list):
        raise PreflightError("m3_preregistration_registry_invalid")
    matches = [
        record for record in records
        if isinstance(record, dict) and record.get("path") == COHORT_RELATIVE_PATH
    ]
    if len(matches) != 1:
        raise PreflightError("m3_cohort_not_registered")
    record = matches[0]
    if (
        record.get("kind") != "cohort_manifest"
        or record.get("status") not in {"frozen", "ready_for_manual_dispatch"}
        or record.get("no_apply") is not True
        or record.get("git_blob_sha1") != cohort_sha1
        or not isinstance(record.get("decision_event_id"), str)
        or not record["decision_event_id"]
    ):
        raise PreflightError("m3_cohort_registry_pin_invalid")


def _validate_run_lock(
    lock: dict[str, Any],
    lock_raw: bytes,
    cohort: dict[str, Any],
    reference_store: dict[str, Any],
    qualification_dataset: dict[str, Any],
    tier: str,
    root: Path,
) -> None:
    try:
        validate_run_lock(lock)
    except AdapterError as error:
        raise PreflightError("m3_run_lock_invalid") from error
    if _sha256(lock_raw) != cohort["run_lock_sha256_by_tier"][tier]:
        raise PreflightError("m3_run_lock_digest_mismatch")
    model = cohort["model_tiers"][tier]
    if (
        lock["provider"] != cohort["model_provider"]
        or lock["model_id"] != model["model_id"]
        or lock["model_revision"] != model["model_revision"]
        or lock["repetitions"] != cohort["repetitions_per_cell"]
        or lock["randomization_seed"] != cohort["randomization_seed"]
    ):
        raise PreflightError("m3_run_lock_cohort_mismatch")
    reference = lock["postgres_reference"]
    expected = {
        "connection_secret_env": reference_store["connection_secret_name"],
        "wireguard_secret_env": reference_store["wireguard_secret_env"],
        "network_policy_id": reference_store["network_policy_id"],
        "network_interface": reference_store["network_interface"],
        "network_mode": reference_store["network_mode"],
        "agent_network_mode": reference_store["agent_network_mode"],
        "database_cidr": reference_store["database_cidr"],
        "evaluator_role": reference_store["evaluator_role"],
        "schema": reference_store["schema"],
        "manifest_table": reference_store["manifest_table"],
        "reference_table": reference_store["reference_table"],
        "expected_case_count": reference_store["expected_case_count"],
        "purpose": reference_store["purpose"],
        "qualification_eligible": reference_store["qualification_eligible"],
        "provisioning_mode": reference_store["provisioning_mode"],
        "service_image": reference_store["service_image"],
        "schema_revision": reference_store["schema_revision"],
        "dataset_revision": reference_store["dataset_revision"],
        "dataset_sha256": reference_store["dataset_sha256"],
        "require_tls": reference_store["require_tls"],
    }
    if reference != expected:
        raise PreflightError("m3_run_lock_reference_mismatch")
    if lock.get("qualification_dataset") != qualification_dataset:
        raise PreflightError("m3_run_lock_qualification_dataset_mismatch")
    corpus = root / "experiments/e007/corpus.json"
    trace_schema = root / "experiments/e007/trace.schema.json"
    if _sha256(corpus.read_bytes()) != lock["corpus_sha256"]:
        raise PreflightError("m3_corpus_digest_mismatch")
    if _sha256(trace_schema.read_bytes()) != lock["trace_schema_sha256"]:
        raise PreflightError("m3_trace_schema_digest_mismatch")
    _reject_secret_material(lock)


def run_preflight(
    root: Path,
    *,
    tier: str,
    environ: Mapping[str, str],
    connect: Callable[..., Any],
    network_interface_exists: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    if tier not in TIERS:
        raise PreflightError("m3_model_tier_invalid")
    root = root.resolve()
    cohort_path = root / COHORT_RELATIVE_PATH
    registry_path = root / REGISTRY_RELATIVE_PATH
    cohort, cohort_raw = _read_object(cohort_path, "m3_cohort_preregistration_missing")
    registry, _ = _read_object(registry_path, "m3_preregistration_registry_invalid")
    reference_store, qualification_dataset = _validate_cohort(cohort, tier, root)
    _validate_registry(registry, _git_blob_sha1(cohort_raw))
    locks: dict[str, tuple[dict[str, Any], bytes]] = {}
    for model_tier in TIERS:
        lock_path = root / LOCK_RELATIVE_TEMPLATE.format(tier=model_tier)
        lock, lock_raw = _read_object(lock_path, "m3_run_lock_missing")
        _validate_run_lock(lock, lock_raw, cohort, reference_store, qualification_dataset, model_tier, root)
        locks[model_tier] = (lock, lock_raw)
    lock, lock_raw = locks[tier]
    reference = lock["postgres_reference"]
    dsn = environ.get(reference["connection_secret_env"])
    if not dsn:
        raise ReferenceStoreError("postgres_connection_secret_missing")
    expected_network_values = {
        "M3_EVALUATOR_NETWORK_POLICY": reference["network_policy_id"],
        "M3_EVALUATOR_NETWORK_INTERFACE": reference["network_interface"],
        "M3_EVALUATOR_DATABASE_CIDR": reference["database_cidr"],
    }
    for key, expected_value in expected_network_values.items():
        if environ.get(key) != expected_value:
            raise PreflightError(f"{key.lower()}_mismatch")
    interface_exists = network_interface_exists or (
        lambda name: (Path("/sys/class/net") / name).is_dir()
    )
    if reference["network_policy_id"] == "m3-evaluator-job-local-postgres-v1":
        try:
            validate_local_postgres_dsn(dsn, database_cidr=reference["database_cidr"])
        except WireGuardConfigError as error:
            raise PreflightError(str(error)) from error
        if not interface_exists("lo"):
            raise PreflightError("local_postgres_loopback_missing")
        job_local_service_verified = True
        private_network_verified = False
        internal_network_service_verified = False
    elif reference["network_policy_id"] == "m3-evaluator-internal-network-v1":
        try:
            validate_internal_postgres_dsn(dsn, database_cidr=reference["database_cidr"])
        except WireGuardConfigError as error:
            raise PreflightError(str(error)) from error
        if not interface_exists("eth0"):
            raise PreflightError("internal_postgres_interface_missing")
        job_local_service_verified = False
        private_network_verified = False
        internal_network_service_verified = True
    else:
        wireguard_config = environ.get(reference["wireguard_secret_env"])
        if not wireguard_config:
            raise PreflightError("wireguard_config_missing")
        try:
            validate_wireguard_config(wireguard_config, database_cidr=reference["database_cidr"])
            validate_postgres_dsn_route(dsn, database_cidr=reference["database_cidr"])
        except WireGuardConfigError as error:
            raise PreflightError(str(error)) from error
        if not interface_exists(reference["network_interface"]):
            raise PreflightError("wireguard_interface_missing")
        job_local_service_verified = False
        private_network_verified = True
        internal_network_service_verified = False
    additional_allowed_relations = {
        qualification_dataset["schema"]: {
            qualification_dataset["manifest_table"],
            qualification_dataset["tenants_table"],
            qualification_dataset["records_table"],
            qualification_dataset["legacy_records_table"],
            qualification_dataset["shared_skus_table"],
        }
    }
    result = verify_reference_store_from_environment(
        reference,
        environ=environ,
        connect=connect,
        additional_allowed_relations=additional_allowed_relations,
    )
    qualification_archive = environ.get("M3_QUALIFICATION_SOURCE_ARCHIVE_PATH")
    qualification_manifest_path = environ.get("M3_QUALIFICATION_SOURCE_MANIFEST_PATH")
    if not qualification_archive or not qualification_manifest_path:
        raise PreflightError("m3_qualification_source_missing")
    archive_path = Path(qualification_archive)
    source_manifest_path = Path(qualification_manifest_path)
    if (
        archive_path.is_symlink() or not archive_path.is_file()
        or source_manifest_path.is_symlink() or not source_manifest_path.is_file()
    ):
        raise PreflightError("m3_qualification_source_mount_invalid")
    dataset, summary = build_dataset(archive_path, source_manifest_path)
    expected_qualification = {
        "dataset_revision": summary["dataset_revision"],
        "schema_revision": SCHEMA_REVISION,
        "dataset_sha256": summary["derived_dataset_sha256"],
        "source_archive_sha256": summary["source_archive_sha256"],
        "source_workbook_sha256": summary["source_workbook_sha256"],
        "source_dataset_id": dataset["source"]["dataset_id"],
        "source_doi": dataset["source"]["doi"],
        "source_license": dataset["source"]["license"],
        "tenant_count": summary["tenant_count"],
        "record_count": summary["record_count"],
        "legacy_record_count": summary["legacy_record_count"],
        "shared_sku_count": len(summary["cross_tenant_shared_skus"]),
        "qualification_eligible": True,
    }
    if any(qualification_dataset.get(key) != value for key, value in expected_qualification.items()):
        raise PreflightError("m3_qualification_dataset_runtime_mismatch")
    qualification_result = verify_qualification_store(
        dsn, dataset, summary, connect=connect
    )
    if (
        qualification_result.get("qualification_dataset_loaded") is not True
        or qualification_result.get("qualification_store_digest_verified") is not True
        or qualification_result.get("qualification_store_read_only") is not True
        or qualification_result.get("qualification_dataset_sha256") != qualification_dataset["dataset_sha256"]
        or qualification_result.get("qualification_store_content_sha256") is None
        or qualification_result.get("qualification_schema_revision") != qualification_dataset["schema_revision"]
    ):
        raise PreflightError("m3_qualification_store_verification_incomplete")
    return {
        "status": "verified",
        "cohort_id": cohort["cohort_id"],
        "tier": tier,
        "run_lock_sha256": _sha256(lock_raw),
        "schema_revision": result["schema_revision"],
        "dataset_revision": result["dataset_revision"],
        "dataset_sha256": result["dataset_sha256"],
        "qualification_dataset_loaded": True,
        "qualification_dataset_revision": qualification_result["qualification_dataset_revision"],
        "qualification_schema_revision": qualification_result["qualification_schema_revision"],
        "qualification_dataset_sha256": qualification_result["qualification_dataset_sha256"],
        "qualification_dataset_eligible": True,
        "qualification_store_content_sha256": qualification_result["qualification_store_content_sha256"],
        "qualification_store_digest_verified": True,
        "qualification_store_read_only": True,
        "tls_verified": result["tls_verified"],
        "read_only_privileges_verified": result["read_only_privileges_verified"],
        "network_policy_verified": True,
        "private_network_verified": private_network_verified,
        "job_local_service_verified": job_local_service_verified,
        "internal_network_service_verified": internal_network_service_verified,
        "reference_case_count": result.get("reference_case_count"),
        "reference_dataset_content_verified": result.get("reference_dataset_content_verified"),
        "execution_allowed": cohort["execution_allowed"],
        "no_apply": cohort["no_apply"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", choices=TIERS, required=True)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[3])
    args = parser.parse_args()
    try:
        import psycopg
        result = run_preflight(
            args.root, tier=args.tier, environ=os.environ,
            connect=psycopg.connect,
        )
    except (PreflightError, ReferenceStoreError) as error:
        print(f"INVALID: {error}")
        return 1
    except ImportError:
        print("INVALID: postgres_driver_unavailable")
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
