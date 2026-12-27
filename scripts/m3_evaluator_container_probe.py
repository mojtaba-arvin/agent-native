#!/usr/bin/env python3
"""Verify PostgreSQL custody from inside the isolated evaluator container."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments" / "e007" / "evaluator"))

import psycopg  # noqa: E402
from experiments.e007.evaluator.postgres_reference import verify_reference_store_from_environment  # noqa: E402
from scripts.setup_m3_ephemeral_postgres import FIXTURE_PATH, provision_reference_store  # noqa: E402


def provision_and_verify(
    *,
    run_tests: bool = False,
    expected_reference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Provision the ephemeral store and verify it without returning private data."""
    if "M3_POSTGRES_DSN" in os.environ or "M3_POSTGRES_ADMIN_DSN" in os.environ:
        raise RuntimeError("host_postgres_dsn_must_not_be_inherited")
    admin_password = os.environ.get("M3_POSTGRES_ADMIN_PASSWORD")
    if not admin_password:
        raise RuntimeError("m3_container_admin_credential_missing")
    admin_dsn = (
        "postgresql://postgres:" + quote(admin_password, safe="")
        + "@172.30.0.2:5432/m3_reference?sslmode=disable"
    )
    fixture_path = Path(os.environ["M3_REFERENCE_FIXTURE_PATH"]) if os.environ.get("M3_REFERENCE_FIXTURE_PATH") else FIXTURE_PATH
    if fixture_path.is_symlink() or not fixture_path.is_file():
        raise RuntimeError("m3_reference_fixture_file_invalid")
    evaluator_dsn, manifest = provision_reference_store(
        admin_dsn, evaluator_host="172.30.0.2", fixture_path=fixture_path
    )
    # Do not let the admin password or admin DSN reach the scoring subprocess.
    os.environ.pop("M3_POSTGRES_ADMIN_PASSWORD", None)
    os.environ["M3_POSTGRES_DSN"] = evaluator_dsn
    if run_tests:
        os.environ["M3_TEST_POSTGRES_DSN"] = admin_dsn
    else:
        os.environ.pop("M3_TEST_POSTGRES_DSN", None)
    os.environ["M3_EVALUATOR_CONTAINER"] = "true"
    os.environ["M3_EVALUATOR_INTERNAL_NETWORK"] = "true"
    os.environ["M3_EVALUATOR_NETWORK_POLICY"] = "m3-evaluator-internal-network-v1"
    os.environ["M3_EVALUATOR_NETWORK_INTERFACE"] = "eth0"
    os.environ["M3_EVALUATOR_DATABASE_CIDR"] = "172.30.0.2/32"

    parsed = urlsplit(evaluator_dsn)
    if (
        parsed.scheme != "postgresql"
        or parsed.hostname != "172.30.0.2"
        or parsed.port != 5432
        or parsed.path != "/m3_reference"
        or parsed.query != "sslmode=disable"
    ):
        raise RuntimeError("m3_container_dsn_policy_invalid")

    reference = {
        "connection_secret_env": "M3_POSTGRES_DSN",
        "wireguard_secret_env": None,
        "network_policy_id": "m3-evaluator-internal-network-v1",
        "network_interface": "eth0",
        "network_mode": "bridge",
        "agent_network_mode": "none",
        "database_cidr": "172.30.0.2/32",
        "evaluator_role": "m3_evaluator",
        "schema": "m3_reference",
        "manifest_table": "dataset_manifest",
        "reference_table": "reference_cases",
        "expected_case_count": manifest["case_count"],
        "purpose": manifest["purpose"],
        "qualification_eligible": manifest["qualification_eligible"],
        "provisioning_mode": "ephemeral_per_protected_job",
        "service_image": os.environ["M3_POSTGRES_SERVICE_IMAGE"],
        "schema_revision": manifest["schema_revision"],
        "dataset_revision": manifest["dataset_revision"],
        "dataset_sha256": manifest["dataset_sha256"],
        "require_tls": False,
    }
    if expected_reference is not None and reference != expected_reference:
        raise RuntimeError("m3_reference_manifest_run_lock_mismatch")
    verification = verify_reference_store_from_environment(
        reference, environ=os.environ, connect=psycopg.connect
    )
    if (
        verification.get("read_only_privileges_verified") is not True
        or verification.get("reference_dataset_content_verified") is not True
        or verification.get("reference_case_count") != manifest["case_count"]
        or verification.get("tls_verified") is not False
    ):
        raise RuntimeError("m3_container_reference_verification_incomplete")

    for address in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            connection = socket.create_connection(address, timeout=2)
        except OSError:
            continue
        else:
            connection.close()
            raise RuntimeError("m3_container_public_egress_available")

    if run_tests:
        modules = (
            "experiments.e007.evaluator.test_postgres_reference",
            "experiments.e007.evaluator.test_postgres_preflight_entrypoint",
            "tests.test_m3_evaluator_workflow",
            "tests.test_m3_real_cohort_authorization",
        )
        with tempfile.TemporaryFile() as private_test_log:
            for module in modules:
                result = subprocess.run(
                    [sys.executable, "-m", "unittest", module],
                    cwd=ROOT,
                    env=os.environ.copy(),
                    stdout=private_test_log,
                    stderr=private_test_log,
                    check=False,
                )
                if result.returncode != 0:
                    private_test_log.seek(0)
                    diagnostic = private_test_log.read().decode("utf-8", errors="replace")
                    failed = re.search(r"^(?:FAIL|ERROR): ([^\n]+)", diagnostic, re.MULTILINE)
                    test_name = failed.group(1).split(" (", 1)[0] if failed else "unknown_test"
                    raise RuntimeError(f"m3_container_test_suite_failed:{module}:{test_name}")
        os.environ.pop("M3_TEST_POSTGRES_DSN", None)

    return {
        "schema_version": 1,
        "database_connected": True,
        "reference_digest_verified": True,
        "evaluator_role_read_only": True,
        "outbound_egress_blocked": True,
        "qualification_eligible": manifest["qualification_eligible"],
        "model_or_cohort_dispatched": False,
    }


def main() -> int:
    evidence = provision_and_verify(run_tests=True)
    Path("/out/attestation.json").write_text(
        json.dumps(evidence, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    try:
        exit_code = main()
    except Exception as error:
        message = str(error)
        error_code = (
            message
            if re.fullmatch(r"[a-z0-9_.:-]{1,160}", message)
            else "m3_container_unhandled_error"
        )
        Path("/out/failure.json").write_text(
            json.dumps(
                {"schema_version": 1, "error_code": error_code, "error_type": type(error).__name__},
                sort_keys=True,
            ) + "\n",
            encoding="utf-8",
        )
        raise SystemExit(1) from error
    raise SystemExit(exit_code)
