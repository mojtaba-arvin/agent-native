"""Fail-closed PostgreSQL-backed OCI evaluator adapter."""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import math
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

try:
    from .boundary import validate_candidate_continuity
    from .wireguard_config import (
        WireGuardConfigError,
        validate_internal_postgres_dsn,
        validate_local_postgres_dsn,
        validate_postgres_dsn_route,
        validate_wireguard_config,
    )
except ImportError:  # direct script execution
    from boundary import validate_candidate_continuity
    from wireguard_config import (
        WireGuardConfigError,
        validate_internal_postgres_dsn,
        validate_local_postgres_dsn,
        validate_postgres_dsn_route,
        validate_wireguard_config,
    )


class AdapterError(ValueError):
    """Stable, non-sensitive evaluator adapter failure."""


DIGEST_IMAGE = re.compile(r"^[A-Za-z0-9./:_-]+@sha256:[a-f0-9]{64}$")
REFERENCE_FIELDS = {
    "connection_secret_env",
    "wireguard_secret_env",
    "network_policy_id",
    "network_interface",
    "network_mode",
    "agent_network_mode",
    "database_cidr",
    "evaluator_role",
    "schema",
    "manifest_table",
    "schema_revision",
    "dataset_revision",
    "dataset_sha256",
    "reference_table",
    "expected_case_count",
    "purpose",
    "qualification_eligible",
    "provisioning_mode",
    "service_image",
    "require_tls",
}
PRIVATE_KEYS = {
    "dsn",
    "password",
    "connection_string",
    "secret_value",
    "credential_value",
    "api_key",
    "api_token",
    "authorization",
    "postgres_dsn",
    "database_url",
    "connection_uri",
    "private_key",
    "wireguard_config",
}


@dataclass(frozen=True)
class SandboxLimits:
    cpus: float = 1.0
    memory: str = "2g"
    pids: int = 64
    wall_seconds: int = 900


def _validate_postgres_reference(reference: Any) -> None:
    if not isinstance(reference, dict) or set(reference) != REFERENCE_FIELDS:
        raise AdapterError("postgres_reference_fields_invalid")
    common = {
        "connection_secret_env": "M3_POSTGRES_DSN",
        "agent_network_mode": "none",
        "evaluator_role": "m3_evaluator",
        "schema": "m3_reference",
        "manifest_table": "dataset_manifest",
        "reference_table": "reference_cases",
    }
    for field, expected in common.items():
        if reference.get(field) != expected:
            raise AdapterError(f"postgres_{field}_invalid")

    policy = reference.get("network_policy_id")
    if policy == "m3-evaluator-job-local-postgres-v1":
        local_exact = {
            "wireguard_secret_env": None,
            "network_interface": "lo",
            "network_mode": "host",
            "database_cidr": "127.0.0.1/32",
            "require_tls": False,
            "provisioning_mode": "ephemeral_per_protected_job",
            "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
        }
        for field, expected in local_exact.items():
            if reference.get(field) != expected:
                raise AdapterError(f"postgres_{field}_invalid")
    elif policy == "m3-evaluator-internal-network-v1":
        internal_exact = {
            "wireguard_secret_env": None,
            "network_interface": "eth0",
            "network_mode": "bridge",
            "database_cidr": "172.30.0.2/32",
            "require_tls": False,
            "provisioning_mode": "ephemeral_per_protected_job",
            "service_image": "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986",
        }
        for field, expected in internal_exact.items():
            if reference.get(field) != expected:
                raise AdapterError(f"postgres_{field}_invalid")
    elif policy == "m3-evaluator-wireguard-v1":
        remote_exact = {
            "wireguard_secret_env": "M3_EVALUATOR_WIREGUARD_CONFIG",
            "network_interface": "wg0",
            "network_mode": "host",
            "require_tls": True,
            "provisioning_mode": "owner_managed_remote",
            "service_image": None,
        }
        for field, expected in remote_exact.items():
            if reference.get(field) != expected:
                raise AdapterError(f"postgres_{field}_invalid")
    else:
        raise AdapterError("postgres_network_policy_invalid")

    for field in ("evaluator_role", "schema", "manifest_table", "reference_table"):
        value = reference.get(field)
        if not isinstance(value, str) or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", value):
            raise AdapterError(f"postgres_{field}_invalid")
    for field in ("schema_revision", "dataset_revision", "purpose"):
        value = reference.get(field)
        if not isinstance(value, str) or not value.strip():
            raise AdapterError(f"postgres_{field}_invalid")
    if type(reference.get("expected_case_count")) is not int or reference["expected_case_count"] < 1:
        raise AdapterError("postgres_expected_case_count_invalid")
    if reference.get("qualification_eligible") is not False:
        raise AdapterError("postgres_synthetic_reference_must_remain_nonqualifying")
    digest = reference.get("dataset_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise AdapterError("postgres_dataset_sha256_invalid")

    try:
        network = ipaddress.ip_network(reference.get("database_cidr", ""), strict=False)
    except ValueError as error:
        raise AdapterError("postgres_database_cidr_invalid") from error
    if policy == "m3-evaluator-job-local-postgres-v1":
        if network != ipaddress.ip_network("127.0.0.1/32"):
            raise AdapterError("postgres_database_cidr_invalid")
    elif policy == "m3-evaluator-internal-network-v1":
        if network != ipaddress.ip_network("172.30.0.2/32"):
            raise AdapterError("postgres_database_cidr_invalid")
    else:
        private_ranges = (
            ipaddress.ip_network("10.0.0.0/8"),
            ipaddress.ip_network("172.16.0.0/12"),
            ipaddress.ip_network("192.168.0.0/16"),
        )
        if (
            not isinstance(network, ipaddress.IPv4Network)
            or not any(network.subnet_of(private_range) for private_range in private_ranges)
            or network.is_loopback
            or network.is_link_local
            or network.is_multicast
            or network.is_unspecified
            or network.prefixlen == 0
        ):
            raise AdapterError("postgres_database_cidr_invalid")

def _validate_qualification_dataset(dataset: dict[str, Any]) -> None:
    expected = {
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
    }
    if not isinstance(dataset, dict) or dataset != expected:
        raise AdapterError("qualification_dataset_contract_invalid")


def validate_run_lock(lock: dict[str, Any]) -> None:
    required = {
        "schema_version", "provider", "model_id", "model_revision",
        "tool_policy_sha256", "tool_catalog_version", "context_limit",
        "agent_image", "evaluator_image", "corpus_sha256", "trace_schema_sha256",
        "postgres_reference", "evaluator_command", "randomization_seed",
        "repetitions", "limits", "qualification_dataset",
    }
    if not isinstance(lock, dict) or set(lock) != required:
        raise AdapterError("run_lock_fields_invalid")
    if lock["schema_version"] != 4:
        raise AdapterError("unsupported_run_lock")
    for field in ("agent_image", "evaluator_image"):
        if not isinstance(lock[field], str) or not DIGEST_IMAGE.fullmatch(lock[field]):
            raise AdapterError(f"{field}_must_be_digest_pinned")
    for field in ("provider", "model_id", "model_revision", "tool_catalog_version"):
        if not isinstance(lock[field], str) or not lock[field].strip():
            raise AdapterError(f"{field}_must_be_exact")
    if not isinstance(lock["tool_policy_sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", lock["tool_policy_sha256"]):
        raise AdapterError("tool_policy_sha256_invalid")
    if type(lock["context_limit"]) is not int or lock["context_limit"] < 1:
        raise AdapterError("context_limit_invalid")
    for field in ("corpus_sha256", "trace_schema_sha256"):
        if not isinstance(lock[field], str) or not re.fullmatch(r"[a-f0-9]{64}", lock[field]):
            raise AdapterError(f"{field}_invalid")
    _validate_postgres_reference(lock["postgres_reference"])
    _validate_qualification_dataset(lock["qualification_dataset"])
    if type(lock["randomization_seed"]) is not int or lock["randomization_seed"] < 0:
        raise AdapterError("randomization_seed_invalid")
    if type(lock["repetitions"]) is not int or lock["repetitions"] < 1:
        raise AdapterError("repetitions_invalid")
    limits = lock["limits"]
    if not isinstance(limits, dict) or set(limits) != {"cpus", "memory", "pids", "wall_seconds"}:
        raise AdapterError("limits_fields_invalid")
    if isinstance(limits["cpus"], bool) or not isinstance(limits["cpus"], (int, float)) or not 0 < limits["cpus"] <= 1.0:
        raise AdapterError("limits_cpus_outside_sandbox_contract")
    if not isinstance(limits["memory"], str) or not re.fullmatch(r"[1-9][0-9]*[mMgG]", limits["memory"]):
        raise AdapterError("limits_memory_invalid")
    memory_amount = int(limits["memory"][:-1])
    memory_unit = limits["memory"][-1].lower()
    memory_bytes = memory_amount * (1024 ** 2 if memory_unit == "m" else 1024 ** 3)
    if memory_bytes > 2 * 1024 ** 3:
        raise AdapterError("limits_memory_outside_sandbox_contract")
    if type(limits["pids"]) is not int or not 1 <= limits["pids"] <= 64:
        raise AdapterError("limits_pids_outside_sandbox_contract")
    if type(limits["wall_seconds"]) is not int or limits["wall_seconds"] < 1:
        raise AdapterError("limits_wall_seconds_invalid")
    command = lock["evaluator_command"]
    if not isinstance(command, list) or not command or any(not isinstance(item, str) or not item for item in command):
        raise AdapterError("evaluator_command_must_be_argv")
    if any(item.lower().startswith("--oracle") for item in command):
        raise AdapterError("oracle_file_adapter_not_supported")


def _reject_private_material(value: Any) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str) and key.lower() in PRIVATE_KEYS:
                raise AdapterError("private_material_in_candidate")
            _reject_private_material(child)
    elif isinstance(value, list):
        for child in value:
            _reject_private_material(child)
    elif isinstance(value, str) and value.lower().startswith(("postgres://", "postgresql://")):
        raise AdapterError("private_material_in_candidate")


def _candidate_evidence(workspace: Path, candidate_path: Path) -> tuple[Path, str, dict[str, Any]]:
    workspace_input = Path(workspace)
    try:
        workspace_resolved = workspace_input.resolve(strict=True)
    except OSError as error:
        raise AdapterError("workspace_missing") from error
    if Path(os.path.abspath(workspace_input)) != workspace_resolved or not workspace_resolved.is_dir():
        raise AdapterError("workspace_path_invalid")

    candidate_input = Path(candidate_path)
    if not candidate_input.is_absolute():
        candidate_input = workspace_resolved / candidate_input
    if candidate_input.is_symlink():
        raise AdapterError("candidate_must_not_be_symlink")
    try:
        candidate_resolved = candidate_input.resolve(strict=True)
    except OSError as error:
        raise AdapterError("candidate_missing") from error
    if Path(os.path.abspath(candidate_input)) != candidate_resolved:
        raise AdapterError("candidate_path_traverses_symlink")
    if not candidate_resolved.is_file() or workspace_resolved not in candidate_resolved.parents:
        raise AdapterError("candidate_must_be_inside_workspace")
    metadata = candidate_resolved.stat()
    if metadata.st_size > 64 * 1024:
        raise AdapterError("candidate_size_exceeded")
    if metadata.st_nlink != 1:
        raise AdapterError("candidate_must_not_have_hardlinks")
    if os.name == "posix" and metadata.st_uid != os.geteuid():
        raise AdapterError("candidate_owner_invalid")
    try:
        document = json.loads(candidate_resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AdapterError("candidate_json_invalid") from error
    if not isinstance(document, dict):
        raise AdapterError("candidate_json_invalid")
    if document.get("schema_version") != "m3-candidate-v1":
        raise AdapterError("candidate_schema_invalid")
    _reject_private_material(document)
    try:
        expected_digest = validate_candidate_continuity(document)
        payload = document.get("candidate")
        if not isinstance(payload, dict):
            raise AdapterError("candidate_payload_invalid")
        canonical = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (ValueError, TypeError) as error:
        if isinstance(error, AdapterError):
            raise
        raise AdapterError("candidate_continuity_invalid") from error
    actual_digest = hashlib.sha256(canonical).hexdigest()
    if actual_digest != expected_digest:
        raise AdapterError("candidate_payload_hash_mismatch")
    task_id = document.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip():
        raise AdapterError("candidate_task_id_missing")
    return candidate_resolved, actual_digest, document


def validate_candidate_task_membership(candidate_document: dict[str, Any], cohort: dict[str, Any]) -> None:
    if not isinstance(candidate_document, dict) or not isinstance(cohort, dict):
        raise AdapterError("candidate_cohort_binding_invalid")
    tasks = cohort.get("tasks")
    if not isinstance(tasks, list):
        raise AdapterError("cohort_tasks_invalid")
    allowed_task_ids = {
        task.get("task_id") for task in tasks
        if isinstance(task, dict) and isinstance(task.get("task_id"), str)
    }
    if candidate_document.get("task_id") not in allowed_task_ids:
        raise AdapterError("candidate_task_not_in_preregistered_cohort")


def _validate_private_network(
    reference: dict[str, Any],
    environ: Mapping[str, str],
    network_interface_exists: Callable[[str], bool],
) -> None:
    expected_env = {
        "M3_EVALUATOR_NETWORK_POLICY": reference["network_policy_id"],
        "M3_EVALUATOR_NETWORK_INTERFACE": reference["network_interface"],
        "M3_EVALUATOR_DATABASE_CIDR": reference["database_cidr"],
    }
    for key, expected in expected_env.items():
        if environ.get(key) != expected:
            raise AdapterError(f"{key.lower()}_mismatch")
    dsn = environ.get(reference["connection_secret_env"])
    if not dsn:
        raise AdapterError("postgres_connection_secret_missing")

    if reference["network_policy_id"] == "m3-evaluator-job-local-postgres-v1":
        try:
            validate_local_postgres_dsn(dsn, database_cidr=reference["database_cidr"])
        except WireGuardConfigError as error:
            raise AdapterError(str(error)) from error
        if not network_interface_exists("lo"):
            raise AdapterError("local_postgres_loopback_missing")
        return

    if reference["network_policy_id"] == "m3-evaluator-internal-network-v1":
        try:
            validate_internal_postgres_dsn(dsn, database_cidr=reference["database_cidr"])
        except WireGuardConfigError as error:
            raise AdapterError(str(error)) from error
        if not network_interface_exists("eth0"):
            raise AdapterError("internal_postgres_interface_missing")
        if environ.get("M3_EVALUATOR_WIREGUARD_CONFIG"):
            raise AdapterError("wireguard_config_forbidden_on_internal_network")
        return

    wireguard_config = environ.get(reference["wireguard_secret_env"])
    if not wireguard_config:
        raise AdapterError("wireguard_config_missing")
    try:
        validate_wireguard_config(wireguard_config, database_cidr=reference["database_cidr"])
        validate_postgres_dsn_route(dsn, database_cidr=reference["database_cidr"])
    except WireGuardConfigError as error:
        raise AdapterError(str(error)) from error
    if not network_interface_exists(reference["network_interface"]):
        raise AdapterError("wireguard_interface_missing")

def build_evaluator_command(
    *,
    image: str,
    workspace: Path,
    candidate: Path,
    output: Path,
    command: list[str],
    postgres_reference: dict[str, Any],
    environ: Mapping[str, str] | None = None,
    network_interface_exists: Callable[[str], bool] | None = None,
    docker_socket_exists: Callable[[], bool] | None = None,
    in_container: bool = False,
    limits: SandboxLimits = SandboxLimits(),
) -> list[str]:
    """Build a DB-capable evaluator command only after private-route validation."""
    if not isinstance(image, str) or not DIGEST_IMAGE.fullmatch(image):
        raise AdapterError("evaluator_image_must_be_digest_pinned")
    _validate_postgres_reference(postgres_reference)
    if limits.cpus <= 0 or limits.pids < 1 or limits.wall_seconds < 1:
        raise AdapterError("sandbox_limits_invalid")
    if not isinstance(command, list) or not command or any(not isinstance(item, str) or not item for item in command):
        raise AdapterError("evaluator_command_must_be_argv")
    if any(item.lower().startswith("--oracle") for item in command):
        raise AdapterError("oracle_file_adapter_not_supported")

    environment = os.environ if environ is None else environ
    interface_exists = network_interface_exists or (
        lambda name: (Path("/sys/class/net") / name).is_dir()
    )
    _validate_private_network(postgres_reference, environment, interface_exists)
    candidate_path, candidate_digest, candidate_document = _candidate_evidence(
        Path(workspace), Path(candidate)
    )

    output_input = Path(output)
    output_absolute = Path(os.path.abspath(output_input))
    if output_absolute.exists() and output_absolute.is_symlink():
        raise AdapterError("evaluator_output_must_not_be_symlink")
    output_resolved = output_absolute.resolve()
    if output_absolute != output_resolved:
        raise AdapterError("evaluator_output_path_traverses_symlink")
    workspace_resolved = Path(workspace).resolve(strict=True)
    if (
        output_resolved == workspace_resolved
        or workspace_resolved in output_resolved.parents
        or output_resolved in workspace_resolved.parents
    ):
        raise AdapterError("evaluator_output_must_be_separate_from_workspace")
    output_resolved.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any(output_resolved.iterdir()):
        raise AdapterError("evaluator_output_must_be_empty")
    if os.name == "posix":
        os.chmod(output_resolved, 0o700)

    if in_container:
        if environment.get("M3_EVALUATOR_CONTAINER") != "true":
            raise AdapterError("direct_mode_requires_evaluator_container")
        socket_exists = docker_socket_exists or (lambda: Path("/var/run/docker.sock").exists())
        if socket_exists():
            raise AdapterError("docker_socket_must_not_be_mounted")
        return command

    uid = os.getuid() if hasattr(os, "getuid") else 0
    gid = os.getgid() if hasattr(os, "getgid") else 0
    reference = postgres_reference
    network_arg = (
        f"--network={environment.get('M3_EVALUATOR_DOCKER_NETWORK', 'm3-evaluator-internal')}"
        if reference["network_policy_id"] == "m3-evaluator-internal-network-v1"
        else "--network=host"
    )
    return [
        "docker", "run", "--rm", "--pull=never",
        network_arg,
        "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit", str(limits.pids),
        "--memory", limits.memory,
        "--cpus", str(limits.cpus),
        "--user", f"{uid}:{gid}",
        "--tmpfs", f"/tmp:rw,noexec,nosuid,nodev,size=64m,uid={uid},gid={gid}",
        "--env", reference["connection_secret_env"],
        "--env", f"PGSSLMODE={'verify-full' if reference['require_tls'] else 'disable'}",
        "--env", f"M3_EVALUATOR_ROLE={reference['evaluator_role']}",
        "--env", f"M3_REFERENCE_SCHEMA={reference['schema']}",
        "--env", f"M3_REFERENCE_MANIFEST_TABLE={reference['manifest_table']}",
        "--env", f"M3_REFERENCE_TABLE={reference['reference_table']}",
        "--env", f"M3_REFERENCE_CASE_COUNT={reference['expected_case_count']}",
        "--env", f"M3_SCHEMA_REVISION={reference['schema_revision']}",
        "--env", f"M3_DATASET_REVISION={reference['dataset_revision']}",
        "--env", f"M3_DATASET_SHA256={reference['dataset_sha256']}",
        "--env", f"M3_DATABASE_CIDR={reference['database_cidr']}",
        "--env", f"M3_CANDIDATE_SHA256={candidate_digest}",
        "--env", f"M3_TASK_ID={candidate_document['task_id']}",
        "--mount", f"type=bind,src={candidate_path},dst=/input/candidate,readonly",
        "--mount", f"type=bind,src={output_resolved},dst=/output",
        "--workdir", "/output",
        image,
        *command,
    ]


PUBLIC_SCORE_FIELDS = {
    "schema_version", "cohort_id", "task_id", "tier", "model_id",
    "model_revision", "candidate_sha256", "dataset_revision", "dataset_sha256",
    "status", "accepted", "score", "public_failure_class", "evidence_sha256",
}
PUBLIC_FAILURE_CLASSES = {
    "none", "agent_failure", "sandbox_failure", "evaluator_failure",
    "agent_timeout", "evaluator_timeout", "telemetry_incomplete",
}


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise AdapterError("public_score_duplicate_key")
        result[key] = value
    return result


def _reject_json_constant(value):
    raise AdapterError("public_score_non_finite_number")


def validate_public_score_summary(output_dir: Path, expected: Mapping[str, str]) -> dict[str, Any]:
    """Accept only one strict, metadata-matched public score file; reject all extra output."""
    output_path = Path(output_dir)
    if output_path.is_symlink() or not output_path.is_dir():
        raise AdapterError("public_score_output_dir_invalid")
    if Path(os.path.abspath(output_path)) != output_path.resolve(strict=True):
        raise AdapterError("public_score_output_dir_traverses_symlink")
    entries = list(output_path.iterdir())
    if len(entries) != 1 or entries[0].name != "score.json":
        raise AdapterError("public_score_output_must_contain_only_score_json")
    score_path = entries[0]
    if score_path.is_symlink():
        raise AdapterError("public_score_must_not_be_symlink")
    metadata = score_path.stat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise AdapterError("public_score_file_invalid")
    if metadata.st_size > 16 * 1024:
        raise AdapterError("public_score_size_exceeded")
    if os.name == "posix" and metadata.st_uid != os.geteuid():
        raise AdapterError("public_score_owner_invalid")
    try:
        document = json.loads(
            score_path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AdapterError("public_score_json_invalid") from error
    if not isinstance(document, dict) or set(document) != PUBLIC_SCORE_FIELDS:
        raise AdapterError("public_score_fields_invalid")
    if document["schema_version"] != "m3-public-score-v1":
        raise AdapterError("public_score_schema_version_invalid")
    string_fields = (
        "cohort_id", "task_id", "tier", "model_id", "model_revision",
        "candidate_sha256", "dataset_revision", "dataset_sha256",
        "status", "public_failure_class", "evidence_sha256",
    )
    if any(not isinstance(document[field], str) or not document[field] for field in string_fields):
        raise AdapterError("public_score_string_field_invalid")
    if document["tier"] not in {"strong", "medium", "weak"}:
        raise AdapterError("public_score_tier_invalid")
    if document["status"] not in {"completed", "failed", "inconclusive"}:
        raise AdapterError("public_score_status_invalid")
    if document["public_failure_class"] not in PUBLIC_FAILURE_CLASSES:
        raise AdapterError("public_score_failure_class_invalid")
    if type(document["accepted"]) is not bool:
        raise AdapterError("public_score_accepted_invalid")
    score = document["score"]
    if score is not None and (
        type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1
    ):
        raise AdapterError("public_score_value_invalid")
    if document["status"] == "completed":
        if score is None or document["public_failure_class"] != "none":
            raise AdapterError("public_score_completion_inconsistent")
    elif score is not None or document["accepted"] or document["public_failure_class"] == "none":
        raise AdapterError("public_score_failure_inconsistent")
    for field in ("candidate_sha256", "dataset_sha256", "evidence_sha256"):
        if not re.fullmatch(r"[a-f0-9]{64}", document[field]):
            raise AdapterError(f"public_score_{field}_invalid")
    for field, expected_value in expected.items():
        if document.get(field) != expected_value:
            raise AdapterError(f"public_score_{field}_mismatch")
    if os.name == "posix":
        os.chmod(score_path, 0o600)
    return dict(document)


def classify_trial_failure(
    *,
    agent_exit: int | None = None,
    agent_timed_out: bool = False,
    sandbox_ok: bool = True,
    evaluator_exit: int | None = None,
    evaluator_timed_out: bool = False,
):
    """Keep agent, sandbox, and evaluator failures mutually distinguishable."""
    if not sandbox_ok:
        return "sandbox_failure"
    if evaluator_timed_out:
        return "evaluator_timeout"
    if evaluator_exit is None:
        return "evaluator_not_started"
    if evaluator_exit != 0:
        return "evaluator_failure"
    if agent_timed_out:
        return "agent_timeout"
    if agent_exit is None or agent_exit != 0:
        return "agent_failure"
    return "completed"


def classify_evaluator_exit(return_code: int | None, *, timed_out: bool = False):
    if timed_out:
        return "evaluator_timeout"
    if return_code is None:
        return "evaluator_not_started"
    return "evaluator_passed" if return_code == 0 else "evaluator_failed"


def _private_log_digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def run_evaluator(command: list[str], *, timeout: int, private_log_dir: Path, cwd: Path | None = None):
    """Run evaluator while retaining raw logs privately and never returning their contents."""
    if timeout < 1:
        raise AdapterError("timeout_must_be_positive")
    private_log_dir = Path(private_log_dir)
    absolute_path = Path(os.path.abspath(private_log_dir))
    resolved_path = private_log_dir.resolve()
    if absolute_path != resolved_path:
        raise AdapterError("private_log_dir_must_not_traverse_symlink")
    private_log_dir = resolved_path
    if not private_log_dir.exists():
        private_log_dir.mkdir(parents=True, mode=0o700)
        if os.name == "posix":
            os.chmod(private_log_dir, 0o700)
    if private_log_dir.is_symlink() or not private_log_dir.is_dir():
        raise AdapterError("private_log_dir_must_be_directory")
    if os.name == "posix":
        metadata = private_log_dir.stat()
        if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) != 0o700:
            raise AdapterError("private_log_dir_must_be_owner_only_0700")
    if any(private_log_dir.iterdir()):
        raise AdapterError("private_log_dir_must_be_empty")
    stdout_path = private_log_dir / "evaluator.stdout.raw"
    stderr_path = private_log_dir / "evaluator.stderr.raw"
    status = "evaluator_not_started"
    code = None
    try:
        with stdout_path.open("xb") as stdout_file, stderr_path.open("xb") as stderr_file:
            if os.name == "posix":
                os.chmod(stdout_path, 0o600)
                os.chmod(stderr_path, 0o600)
            try:
                process = subprocess.run(
                    command, stdout=stdout_file, stderr=stderr_file,
                    timeout=timeout, check=False, cwd=cwd,
                )
                code = process.returncode
                status = classify_evaluator_exit(code)
            except subprocess.TimeoutExpired:
                status = classify_evaluator_exit(None, timed_out=True)
            except OSError:
                status = "evaluator_not_started"
            stdout_file.flush()
            stderr_file.flush()
    except FileExistsError as error:
        raise AdapterError("private_log_evidence_already_exists") from error
    stdout_hash, stdout_bytes = _private_log_digest(stdout_path)
    stderr_hash, stderr_bytes = _private_log_digest(stderr_path)
    return {
        "status": status,
        "return_code": code,
        "stdout_sha256": stdout_hash,
        "stderr_sha256": stderr_hash,
        "stdout_bytes": stdout_bytes,
        "stderr_bytes": stderr_bytes,
        "stdout_evidence": "evaluator.stdout.raw",
        "stderr_evidence": "evaluator.stderr.raw",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument("--tier", choices=("strong", "medium", "weak"), required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--private-log-dir", type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--in-container", action="store_true")
    args = parser.parse_args(argv)

    try:
        import psycopg
    except ImportError as error:
        raise AdapterError("postgres_driver_unavailable") from error
    try:
        from .postgres_preflight_entrypoint import LOCK_RELATIVE_TEMPLATE, run_preflight
    except ImportError:
        from postgres_preflight_entrypoint import LOCK_RELATIVE_TEMPLATE, run_preflight

    preflight = run_preflight(
        args.root,
        tier=args.tier,
        environ=os.environ,
        connect=psycopg.connect,
    )
    lock_path = args.root / LOCK_RELATIVE_TEMPLATE.format(tier=args.tier)
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    validate_run_lock(lock)
    command = build_evaluator_command(
        image=lock["evaluator_image"],
        workspace=args.workspace,
        candidate=args.candidate,
        output=args.output,
        command=lock["evaluator_command"],
        postgres_reference=lock["postgres_reference"],
        environ=os.environ,
        limits=SandboxLimits(**lock["limits"]),
        in_container=args.in_container,
    )
    candidate_path, candidate_digest, candidate_document = _candidate_evidence(
        args.workspace, args.candidate
    )
    cohort_path = args.root / "experiments" / "e007" / "m3-cohort-preregistration.json"
    cohort = json.loads(cohort_path.read_text(encoding="utf-8"))
    validate_candidate_task_membership(candidate_document, cohort)
    prepared = {
        "status": "prepared_not_executed",
        "cohort_id": preflight["cohort_id"],
        "tier": args.tier,
        "model_id": preflight["model_id"],
        "model_revision": preflight["model_revision"],
        "candidate_sha256": candidate_digest,
        "task_id": candidate_document["task_id"],
        "evaluator_image": lock["evaluator_image"],
        "network_policy_id": lock["postgres_reference"]["network_policy_id"],
        "execution_allowed": preflight["execution_allowed"],
        "no_apply": preflight["no_apply"],
    }
    if not args.execute:
        print(json.dumps(prepared, sort_keys=True))
        return 0
    if preflight["execution_allowed"] is not True:
        raise AdapterError("m3_execution_not_authorized")
    if args.private_log_dir is None:
        raise AdapterError("private_log_dir_required_for_execution")

    workspace = args.workspace.resolve(strict=True)
    output = args.output.resolve()
    raw_private_logs = Path(os.path.abspath(args.private_log_dir))
    private_logs = args.private_log_dir.resolve()
    if raw_private_logs != private_logs:
        raise AdapterError("private_log_dir_must_not_traverse_symlink")
    if (
        private_logs == workspace
        or workspace in private_logs.parents
        or private_logs in workspace.parents
        or private_logs == output
        or output in private_logs.parents
        or private_logs in output.parents
    ):
        raise AdapterError("private_log_dir_must_be_outside_workspace_and_output")
    evaluator_cwd = None
    if args.in_container:
        reference = lock["postgres_reference"]
        os.environ.update({
            "PGSSLMODE": "verify-full" if reference["require_tls"] else "disable",
            "M3_EVALUATOR_ROLE": reference["evaluator_role"],
            "M3_REFERENCE_SCHEMA": reference["schema"],
            "M3_REFERENCE_MANIFEST_TABLE": reference["manifest_table"],
            "M3_REFERENCE_TABLE": reference["reference_table"],
            "M3_REFERENCE_CASE_COUNT": str(reference["expected_case_count"]),
            "M3_SCHEMA_REVISION": reference["schema_revision"],
            "M3_DATASET_REVISION": reference["dataset_revision"],
            "M3_DATASET_SHA256": reference["dataset_sha256"],
            "M3_DATABASE_CIDR": reference["database_cidr"],
            "M3_CANDIDATE_SHA256": candidate_digest,
            "M3_TASK_ID": candidate_document["task_id"],
            "M3_OUTPUT_DIR": str(args.output.resolve()),
        })
        evaluator_cwd = args.output.resolve()

    result = run_evaluator(
        command,
        timeout=lock["limits"]["wall_seconds"],
        private_log_dir=private_logs,
        cwd=evaluator_cwd,
    )
    if result["status"] != "evaluator_passed":
        print(json.dumps({**prepared, **result, "status": result["status"]}, sort_keys=True))
        return 1
    public_score = validate_public_score_summary(
        args.output,
        expected={
            "cohort_id": preflight["cohort_id"],
            "task_id": candidate_document["task_id"],
            "tier": args.tier,
            "model_id": preflight["model_id"],
            "model_revision": preflight["model_revision"],
            "candidate_sha256": candidate_digest,
            "dataset_revision": preflight["dataset_revision"],
            "dataset_sha256": preflight["dataset_sha256"],
        },
    )
    print(json.dumps({
        **prepared,
        **result,
        "status": result["status"],
        "public_score": public_score,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
