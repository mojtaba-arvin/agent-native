#!/usr/bin/env python3
"""Protected evaluator-container entrypoint.

The host passes only an ephemeral PostgreSQL admin password, a validated
metadata contract, and (for scoring) agent artifacts. DSNs, database rows,
raw evaluator logs, and private fixtures remain inside this container.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments" / "e007" / "evaluator"))

from experiments.e007.evaluator import evaluator_job  # noqa: E402
from experiments.e007.evaluator.adapter import validate_run_lock  # noqa: E402
from experiments.e007.evaluator.postgres_preflight_entrypoint import LOCK_RELATIVE_TEMPLATE, run_preflight  # noqa: E402
from experiments.e007.evaluator.sandbox_probe import verify_sandbox  # noqa: E402
from scripts.m3_hidden_oracle import canonical_json_bytes, generate_hidden_fixture  # noqa: E402
from scripts.m3_error_redaction import safe_error_code  # noqa: E402
from scripts.m3_schema_validation import validate_schema  # noqa: E402
from scripts.run_m3_evaluator_cell import EvaluatorTrialError, run_cell  # noqa: E402
from scripts.validate_m3_real_cohort_contract import validate_contract  # noqa: E402


class ContainerEntrypointError(RuntimeError):
    """Stable evaluator-container failure without private diagnostics."""


def _provision_and_verify(**kwargs: Any) -> dict[str, Any]:
    # Keep pure entrypoint/diagnostic tests importable without the database driver.
    from scripts.m3_evaluator_container_probe import provision_and_verify

    return provision_and_verify(**kwargs)


def _load_qualification_dataset_contract() -> dict[str, Any]:
    path = ROOT / "experiments" / "e007" / "m3-cohort-draft-postgres.json"
    try:
        draft = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ContainerEntrypointError("m3_qualification_contract_invalid") from error
    contract = draft.get("evaluator_isolation", {}).get("qualification_dataset")
    required = {
        "schema", "manifest_table", "tenants_table", "records_table",
        "legacy_records_table", "shared_skus_table", "schema_revision",
        "dataset_revision", "dataset_sha256", "source_archive_sha256",
        "source_workbook_sha256", "tenant_count", "record_count",
        "legacy_record_count", "shared_sku_count", "qualification_eligible",
    }
    if not isinstance(contract, dict) or not required.issubset(contract):
        raise ContainerEntrypointError("m3_qualification_contract_invalid")
    return contract


def _mount_records() -> dict[str, tuple[str, set[str]]]:
    records: dict[str, tuple[str, set[str]]] = {}
    for line in Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines():
        fields = line.split()
        try:
            separator = fields.index("-")
            mountpoint = fields[4].replace("\\040", " ")
            mount_options = set(fields[5].split(","))
            filesystem = fields[separator + 1]
        except (ValueError, IndexError):
            continue
        records[mountpoint] = (filesystem, mount_options)
    return records


def _require_container_boundary(mode: str) -> None:
    if os.environ.get("M3_EVALUATOR_CONTAINER") != "true":
        raise ContainerEntrypointError("evaluator_container_marker_missing")
    if "M3_POSTGRES_DSN" in os.environ or "M3_POSTGRES_ADMIN_DSN" in os.environ:
        raise ContainerEntrypointError("host_postgres_dsn_must_not_be_inherited")
    if Path("/var/run/docker.sock").exists():
        raise ContainerEntrypointError("docker_socket_must_not_be_mounted")
    if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() == 0:
        raise ContainerEntrypointError("evaluator_container_must_be_non_root")
    for path in (Path("/input"), Path("/output"), Path("/private-logs"), Path("/public-output")):
        if path.is_symlink() or not path.is_dir():
            raise ContainerEntrypointError("evaluator_container_mount_invalid")
    mounts = _mount_records()
    for mountpoint in ("/tmp", "/input", "/output", "/private-logs"):
        filesystem, options = mounts.get(mountpoint, ("", set()))
        if filesystem != "tmpfs" or not {"rw", "noexec", "nosuid", "nodev"}.issubset(options):
            raise ContainerEntrypointError("evaluator_private_tmpfs_policy_invalid")
    public_fs, public_options = mounts.get("/public-output", ("", set()))
    if not public_fs or "rw" not in public_options:
        raise ContainerEntrypointError("public_output_mount_not_writable")
    if Path("/agent-input").exists():
        agent_input = Path("/agent-input")
        if agent_input.is_symlink() or not agent_input.is_dir():
            raise ContainerEntrypointError("agent_artifact_mount_invalid")
        _, agent_options = mounts.get("/agent-input", ("", set()))
        if "ro" not in agent_options:
            raise ContainerEntrypointError("agent_artifact_mount_must_be_read_only")


def _load_run_lock(tier: str) -> dict[str, Any]:
    lock_path = ROOT / LOCK_RELATIVE_TEMPLATE.format(tier=tier)
    if lock_path.is_symlink() or not lock_path.is_file():
        raise ContainerEntrypointError("m3_run_lock_missing")
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        validate_run_lock(lock)
    except Exception as error:
        raise ContainerEntrypointError("m3_run_lock_invalid") from error
    if (
        lock.get("postgres_reference", {}).get("network_policy_id") != "m3-evaluator-internal-network-v1"
        or lock.get("evaluator_image") != os.environ.get("M3_EVALUATOR_IMAGE")
    ):
        raise ContainerEntrypointError("m3_run_lock_runtime_mismatch")
    return lock


def _load_validated_contract(args: argparse.Namespace) -> dict[str, Any]:
    encoded = os.environ.get("M3_VALIDATED_CONTRACT_B64", "")
    if not encoded:
        raise ContainerEntrypointError("validated_contract_missing")
    try:
        contract = json.loads(base64.b64decode(encoded, validate=True))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ContainerEntrypointError("validated_contract_invalid") from error
    if not isinstance(contract, dict) or contract.get("authorized") is not True:
        raise ContainerEntrypointError("validated_contract_not_authorized")
    if os.environ.get("M3_EVALUATOR_IMAGE") != contract.get("evaluator_image"):
        raise ContainerEntrypointError("evaluator_image_contract_mismatch")
    if (
        contract.get("preregistration_id") != args.preregistration_id
        or contract.get("tier") != args.tier
        or contract.get("cell_id") != args.cell_id
        or contract.get("sequence_index") != args.sequence_index
    ):
        raise ContainerEntrypointError("validated_contract_input_mismatch")
    local = validate_contract(
        ROOT,
        preregistration_id=args.preregistration_id,
        tier=args.tier,
        cell_id=args.cell_id,
        sequence_index=args.sequence_index,
        verify_run_history=False,
    )
    if local != contract:
        raise ContainerEntrypointError("validated_contract_mismatch")
    return contract


def _validate_m3_schema(payload: dict[str, Any], schema_name: str) -> None:
    schema_path = ROOT / "experiments" / "e007" / "evaluator" / schema_name
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ContainerEntrypointError("m3_evidence_schema_unavailable") from error
    validate_schema(payload, schema)


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    if os.name == "posix":
        path.chmod(0o600)


def _smoke(args: argparse.Namespace, sandbox_report: dict[str, Any]) -> None:
    if args.agent_artifact_dir is None:
        raise ContainerEntrypointError("agent_artifact_directory_required")
    agent_dir = args.agent_artifact_dir.resolve(strict=True)
    if agent_dir.is_symlink() or not agent_dir.is_dir():
        raise ContainerEntrypointError("agent_artifact_directory_invalid")
    expected = {"candidate.json", "trace.jsonl"}
    if {entry.name for entry in agent_dir.iterdir()} != expected:
        raise ContainerEntrypointError("agent_artifact_entries_invalid")
    evaluator_job.evaluate_candidate(
        agent_dir,
        agent_dir / "candidate.json",
        args.output_dir / "score.json",
        sandbox_report=sandbox_report,
    )


def _preflight(
    args: argparse.Namespace,
    attestation: dict[str, Any],
    contract: dict[str, Any],
) -> None:
    import psycopg

    result = run_preflight(
        ROOT,
        tier=args.tier,
        environ=os.environ,
        connect=psycopg.connect,
    )
    for key in (
        "qualification_dataset_loaded",
        "qualification_dataset_revision",
        "qualification_schema_revision",
        "qualification_dataset_sha256",
        "qualification_store_content_sha256",
        "qualification_dataset_eligible",
        "qualification_store_digest_verified",
        "qualification_store_read_only",
    ):
        if result.get(key) != attestation.get(key):
            raise ContainerEntrypointError("m3_qualification_preflight_readback_mismatch")
    if result.get("execution_allowed") is not True:
        raise ContainerEntrypointError("m3_execution_not_authorized")
    _write_json(args.output_dir / "preflight.json", {
        "schema_version": 1,
        "status": "preflight_passed",
        "execution_allowed": True,
        "cohort_id": result["cohort_id"],
        "preregistration_id": contract["preregistration_id"],
        "tier": args.tier,
        "cell_id": args.cell_id,
        "sequence_index": args.sequence_index,
        "dataset_sha256": result["dataset_sha256"],
        "qualification_dataset_loaded": result["qualification_dataset_loaded"],
        "qualification_dataset_revision": result["qualification_dataset_revision"],
        "qualification_schema_revision": result["qualification_schema_revision"],
        "qualification_dataset_sha256": result["qualification_dataset_sha256"],
        "qualification_dataset_eligible": result["qualification_dataset_eligible"],
        "qualification_store_digest_verified": result["qualification_store_digest_verified"],
        "qualification_store_content_sha256": result["qualification_store_content_sha256"],
        "qualification_store_read_only": result["qualification_store_read_only"],
        "qualification_eligible": True,
        "model_or_cohort_dispatched": False,
        "database_connected": attestation["database_connected"],
        "reference_digest_verified": attestation["reference_digest_verified"],
        "evaluator_role_read_only": attestation["evaluator_role_read_only"],
        "outbound_egress_blocked": attestation["outbound_egress_blocked"],
    })


def _score(
    args: argparse.Namespace,
    attestation: dict[str, Any],
    sandbox_report: dict[str, Any],
    contract: dict[str, Any],
) -> None:
    if args.agent_artifact_dir is None:
        raise ContainerEntrypointError("agent_artifact_directory_required")
    score_dir = args.output_dir / "scores"
    if score_dir.exists():
        if score_dir.is_symlink() or not score_dir.is_dir() or any(score_dir.iterdir()):
            raise ContainerEntrypointError("public_score_output_not_empty")
    else:
        score_dir.mkdir(mode=0o700)
    evidence = run_cell(
        root=ROOT,
        preregistration_id=args.preregistration_id,
        tier=args.tier,
        cell_id=args.cell_id,
        sequence_index=args.sequence_index,
        agent_artifact_dir=args.agent_artifact_dir,
        output_dir=score_dir,
        private_log_dir=args.private_log_dir,
        in_container=True,
        validated_contract=contract,
    )
    for source in score_dir.iterdir():
        if source.is_symlink() or not source.is_file():
            raise ContainerEntrypointError("public_score_output_invalid")
        destination = args.output_dir / source.name
        if destination.exists() or destination.is_symlink():
            raise ContainerEntrypointError("public_score_output_collision")
        shutil.copy2(source, destination)
    shutil.rmtree(score_dir)
    _write_json(args.output_dir / "attestation.json", {
        "schema_version": 1,
        "status": "scoring_completed",
        "cohort_id": contract["cohort_id"],
        "preregistration_id": contract["preregistration_id"],
        "tier": args.tier,
        "cell_id": args.cell_id,
        "sequence_index": args.sequence_index,
        "completed_trials": len(evidence),
        "dataset_sha256": contract["dataset_sha256"],
        "qualification_dataset_loaded": True,
        "qualification_dataset_revision": contract["qualification_dataset"]["dataset_revision"],
        "qualification_schema_revision": contract["qualification_dataset"]["schema_revision"],
        "qualification_dataset_sha256": contract["qualification_dataset"]["dataset_sha256"],
        "qualification_dataset_eligible": True,
        "qualification_store_digest_verified": attestation["qualification_store_digest_verified"],
        "qualification_store_content_sha256": attestation["qualification_store_content_sha256"],
        "qualification_store_read_only": attestation["qualification_store_read_only"],
        "qualification_eligible": True,
        "model_or_cohort_dispatched": True,
        "database_connected": attestation["database_connected"],
        "reference_digest_verified": attestation["reference_digest_verified"],
        "evaluator_role_read_only": attestation["evaluator_role_read_only"],
        "outbound_egress_blocked": attestation["outbound_egress_blocked"],
        "evaluator_sandbox": sandbox_report,
    })


def _hidden_oracle_preflight(args: argparse.Namespace) -> None:
    """Generate and verify a per-run hidden fixture without exporting private data."""
    run_id = os.environ.get("M3_RUN_ID", "")
    run_attempt = os.environ.get("M3_RUN_ATTEMPT", "")
    service_image = os.environ.get("M3_POSTGRES_SERVICE_IMAGE", "")
    generator_git_sha = os.environ.get("M3_GENERATOR_GIT_SHA", "")
    evaluator_image = os.environ.get("M3_EVALUATOR_IMAGE", "")
    gateway_request_id = os.environ.get("M3_GATEWAY_REQUEST_ID", "")
    gateway_source_issue_number = os.environ.get("M3_GATEWAY_SOURCE_ISSUE_NUMBER", "")
    target_issue_number = os.environ.get("M3_TARGET_ISSUE_NUMBER", "")
    if not all((run_id, run_attempt, service_image, generator_git_sha, evaluator_image, gateway_request_id, gateway_source_issue_number, target_issue_number)):
        raise ContainerEntrypointError("hidden_oracle_run_provenance_missing")
    seed = secrets.token_bytes(32)
    fixture, fixture_manifest, fixture_bytes, fixture_manifest_bytes = generate_hidden_fixture(
        seed=seed,
        run_id=run_id,
        run_attempt=run_attempt,
        service_image=service_image,
        generator_git_sha=generator_git_sha,
    )
    private_dir = args.private_log_dir / "hidden-oracle"
    if private_dir.exists():
        if private_dir.is_symlink() or not private_dir.is_dir() or any(private_dir.iterdir()):
            raise ContainerEntrypointError("hidden_oracle_private_workspace_invalid")
    else:
        private_dir.mkdir(mode=0o700, parents=True)
    fixture_path = private_dir / "fixture.json"
    manifest_path = private_dir / "fixture-manifest.json"
    seed_path = private_dir / "seed.bin"
    for path, payload in (
        (fixture_path, fixture_bytes),
        (manifest_path, fixture_manifest_bytes),
        (seed_path, seed),
    ):
        if path.exists() or path.is_symlink():
            raise ContainerEntrypointError("hidden_oracle_private_workspace_collision")
        path.write_bytes(payload)
        path.chmod(0o600)
    os.environ["M3_REFERENCE_FIXTURE_PATH"] = str(fixture_path)
    os.environ["M3_REFERENCE_MANIFEST_PATH"] = str(manifest_path)
    qualification_dataset_contract = _load_qualification_dataset_contract()
    database_attestation = _provision_and_verify(
        run_tests=False,
        require_qualification_dataset=True,
        expected_qualification_dataset=qualification_dataset_contract,
    )
    if (
        database_attestation.get("database_connected") is not True
        or database_attestation.get("reference_digest_verified") is not True
        or database_attestation.get("evaluator_role_read_only") is not True
        or database_attestation.get("outbound_egress_blocked") is not True
        or database_attestation.get("qualification_eligible") is not False
        or database_attestation.get("qualification_dataset_loaded") is not True
        or database_attestation.get("qualification_dataset_eligible") is not True
        or database_attestation.get("qualification_store_digest_verified") is not True
        or database_attestation.get("qualification_store_read_only") is not True
        or database_attestation.get("model_or_cohort_dispatched") is not False
    ):
        raise ContainerEntrypointError("hidden_oracle_database_custody_invalid")
    raw_trace = [
        {
            "event": "hidden_fixture_generated",
            "run_id": run_id,
            "run_attempt": run_attempt,
            "case_count": len(fixture["cases"]),
            "dataset_sha256": fixture_manifest["dataset_sha256"],
            "seed_sha256": hashlib.sha256(seed).hexdigest(),
        },
        {
            "event": "ephemeral_postgres_custody_verified",
            "database_connected": True,
            "reference_digest_verified": True,
            "evaluator_role_read_only": True,
            "outbound_egress_blocked": True,
            "qualification_schema_revision": database_attestation["qualification_schema_revision"],
            "qualification_dataset_sha256": database_attestation["qualification_dataset_sha256"],
            "qualification_store_digest_verified": True,
            "qualification_store_content_sha256": database_attestation["qualification_store_content_sha256"],
            "qualification_store_read_only": True,
        },
    ]
    raw_trace_bytes = b"".join(canonical_json_bytes(event) + b"\\n" for event in raw_trace)
    public_attestation = {
        "schema_version": 1,
        "mode": "hidden_oracle_preflight",
        "status": "hidden_oracle_preflight_passed",
        "run_id": run_id,
        "run_attempt": run_attempt,
        "generator_version": "m3-hidden-oracle-generator-v1",
        "generator_git_sha": generator_git_sha,
        "gateway_request_id": gateway_request_id,
        "gateway_source_issue_number": gateway_source_issue_number,
        "target_issue_number": target_issue_number,
        "evaluator_image_digest": evaluator_image,
        "postgres_service_image": service_image,
        "schema_revision": fixture_manifest["schema_revision"],
        "dataset_revision": fixture_manifest["dataset_revision"],
        "dataset_sha256": fixture_manifest["dataset_sha256"],
        "seed_sha256": hashlib.sha256(seed).hexdigest(),
        "raw_trace_sha256": hashlib.sha256(raw_trace_bytes).hexdigest(),
        "case_count": len(fixture["cases"]),
        "private_fixture_exported": False,
        "private_seed_exported": False,
        "raw_trace_exported": False,
        "database_connected": True,
        "reference_digest_verified": True,
        "evaluator_role_read_only": True,
        "outbound_egress_blocked": True,
        "qualification_eligible": False,
        "qualification_dataset_loaded": True,
        "qualification_dataset_eligible": True,
        "qualification_dataset_revision": database_attestation["qualification_dataset_revision"],
        "qualification_schema_revision": database_attestation["qualification_schema_revision"],
        "qualification_dataset_sha256": database_attestation["qualification_dataset_sha256"],
        "qualification_tenant_count": database_attestation["qualification_tenant_count"],
        "qualification_record_count": database_attestation["qualification_record_count"],
        "qualification_legacy_record_count": database_attestation["qualification_legacy_record_count"],
        "qualification_shared_sku_count": database_attestation["qualification_shared_sku_count"],
        "qualification_store_digest_verified": True,
        "qualification_store_content_sha256": database_attestation["qualification_store_content_sha256"],
        "qualification_store_read_only": True,
        "execution_allowed": False,
        "model_or_cohort_dispatched": False,
        "no_apply": True,
    }
    _validate_m3_schema(public_attestation, "hidden-oracle-attestation.schema.json")
    _write_json(args.output_dir / "attestation.json", public_attestation)
    _write_json(args.output_dir / "preflight.json", {
        "schema_version": 1,
        "status": "hidden_oracle_custody_preflight_passed",
        "dataset_sha256": fixture_manifest["dataset_sha256"],
        "seed_sha256": hashlib.sha256(seed).hexdigest(),
        "raw_trace_sha256": hashlib.sha256(raw_trace_bytes).hexdigest(),
        "case_count": len(fixture["cases"]),
        "database_connected": True,
        "reference_digest_verified": True,
        "evaluator_role_read_only": True,
        "outbound_egress_blocked": True,
        "qualification_eligible": False,
        "qualification_dataset_loaded": True,
        "qualification_dataset_eligible": True,
        "qualification_dataset_revision": database_attestation["qualification_dataset_revision"],
        "qualification_schema_revision": database_attestation["qualification_schema_revision"],
        "qualification_dataset_sha256": database_attestation["qualification_dataset_sha256"],
        "qualification_tenant_count": database_attestation["qualification_tenant_count"],
        "qualification_record_count": database_attestation["qualification_record_count"],
        "qualification_legacy_record_count": database_attestation["qualification_legacy_record_count"],
        "qualification_shared_sku_count": database_attestation["qualification_shared_sku_count"],
        "qualification_store_digest_verified": True,
        "qualification_store_content_sha256": database_attestation["qualification_store_content_sha256"],
        "qualification_store_read_only": True,
        "execution_allowed": False,
        "model_or_cohort_dispatched": False,
        "no_apply": True,
    })


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("smoke", "preflight", "score", "hidden-oracle-preflight"), required=True)
    parser.add_argument("--preregistration-id")
    parser.add_argument("--tier", choices=("strong", "medium", "weak"))
    parser.add_argument("--cell-id")
    parser.add_argument("--sequence-index", type=int)
    parser.add_argument("--agent-artifact-dir", type=Path, default=Path("/agent-input"))
    parser.add_argument("--output-dir", type=Path, default=Path("/public-output"))
    parser.add_argument("--private-log-dir", type=Path, default=Path("/private-logs"))
    parser.add_argument("--private-evidence-output-dir", type=Path, default=Path("/private-evidence-output"))
    parser.add_argument("--private-evidence-input-file", type=Path, default=Path("/private-evidence-input/private-evidence.enc"))
    args = parser.parse_args(argv)

    try:
        _require_container_boundary(args.mode)
        if args.output_dir.is_symlink() or not args.output_dir.is_dir():
            raise ContainerEntrypointError("public_output_mount_invalid")
        if any(args.output_dir.iterdir()):
            raise ContainerEntrypointError("public_output_directory_not_empty")
        sandbox_report = verify_sandbox(args.output_dir)
        if args.mode == "smoke":
            attestation = _provision_and_verify(run_tests=False)
            if attestation.get("qualification_eligible") is not False:
                raise ContainerEntrypointError("synthetic_fixture_must_remain_non_qualifying")
            _smoke(args, sandbox_report)
            _write_json(args.output_dir / "attestation.json", {
                **attestation,
                "mode": "synthetic_topology_smoke",
                "evaluator_sandbox": sandbox_report,
                "qualification_eligible": attestation["qualification_eligible"],
                "model_or_cohort_dispatched": False,
            })
        elif args.mode == "hidden-oracle-preflight":
            _hidden_oracle_preflight(args)
        else:
            if (
                not args.preregistration_id or not args.tier or not args.cell_id
                or args.sequence_index is None
            ):
                raise ContainerEntrypointError("real_cohort_contract_arguments_missing")
            contract = _load_validated_contract(args)
            lock = _load_run_lock(args.tier)
            if (
                lock.get("agent_image") != contract.get("agent_image")
                or lock.get("limits") != contract.get("limits")
                or lock.get("repetitions") != contract.get("repetitions")
                or lock.get("postgres_reference", {}).get("dataset_sha256") != contract.get("dataset_sha256")
                or lock.get("qualification_dataset") != contract.get("qualification_dataset")
            ):
                raise ContainerEntrypointError("m3_run_lock_contract_mismatch")
            expected_reference = lock.get("postgres_reference")
            expected_qualification_dataset = lock.get("qualification_dataset")
            if not isinstance(expected_reference, dict):
                raise ContainerEntrypointError("m3_run_lock_reference_contract_missing")
            if not isinstance(expected_qualification_dataset, dict):
                raise ContainerEntrypointError("m3_run_lock_qualification_dataset_contract_missing")
            attestation = _provision_and_verify(
                run_tests=False,
                expected_reference=expected_reference,
                expected_qualification_dataset=expected_qualification_dataset,
                require_qualification_dataset=True,
            )
            if (
                attestation.get("qualification_dataset_eligible") is not True
                or attestation.get("qualification_dataset_sha256") != expected_qualification_dataset.get("dataset_sha256")
            ):
                raise ContainerEntrypointError("qualification_eligible_reference_dataset_required")
            attestation["qualification_eligible"] = True
            if args.mode == "preflight":
                _write_json(args.output_dir / "attestation.json", {
                    **attestation,
                    "mode": "protected_preflight",
                    "evaluator_sandbox": sandbox_report,
                    "model_or_cohort_dispatched": False,
                })
                _preflight(args, attestation, contract)
            else:
                _score(args, attestation, sandbox_report, contract)
        return 0
    except Exception as error:
        code = safe_error_code(
            error, (ContainerEntrypointError, EvaluatorTrialError)
        )
        if args.output_dir.exists() and args.output_dir.is_dir() and not args.output_dir.is_symlink():
            for partial in args.output_dir.iterdir():
                if partial.is_symlink():
                    continue
                if partial.is_dir():
                    shutil.rmtree(partial)
                elif partial.is_file():
                    partial.unlink()
        if args.private_evidence_output_dir.exists() and args.private_evidence_output_dir.is_dir() and not args.private_evidence_output_dir.is_symlink():
            for partial in args.private_evidence_output_dir.iterdir():
                if partial.is_symlink():
                    continue
                if partial.is_dir():
                    shutil.rmtree(partial)
                elif partial.is_file():
                    partial.unlink()
        _write_json(args.output_dir / "failure.json", {
            "schema_version": 1,
            "status": "failed",
            "error_code": code,
        })
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
