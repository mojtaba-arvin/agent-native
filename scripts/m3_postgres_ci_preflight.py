"""Run the protected-job PostgreSQL custody preflight without dispatching a cohort."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg

from experiments.e007.evaluator.postgres_reference import (
    ReferenceStoreError,
    verify_reference_store_from_environment,
)


MANIFEST_PATH = ROOT / "experiments" / "e007" / "reference-fixtures" / "m3-postgres-ci-v1.manifest.json"
DRAFT_PATH = ROOT / "experiments" / "e007" / "m3-cohort-draft-postgres.json"


def main() -> int:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    draft = json.loads(DRAFT_PATH.read_text(encoding="utf-8"))
    if draft.get("preregistered") is not False:
        raise RuntimeError("ci_preflight_must_not_use_registered_cohort")
    if draft.get("execution_allowed") is not False or draft.get("no_apply") is not True:
        raise RuntimeError("ci_preflight_must_remain_non_authorizing")
    if manifest.get("qualification_eligible") is not False:
        raise RuntimeError("ci_fixture_must_not_qualify_models")

    if os.environ.get("M3_POSTGRES_SERVICE_IMAGE") != manifest.get("service_image"):
        raise RuntimeError("m3_postgres_service_image_mismatch")

    reference = {
        "connection_secret_env": "M3_POSTGRES_DSN",
        "network_policy_id": "m3-evaluator-job-local-postgres-v1",
        "network_interface": "lo",
        "network_mode": "host",
        "agent_network_mode": "none",
        "database_cidr": "127.0.0.1/32",
        "wireguard_secret_env": None,
        "provisioning_mode": "ephemeral_per_protected_job",
        "service_image": manifest["service_image"],
        "require_tls": False,
        "evaluator_role": "m3_evaluator",
        "schema": "m3_reference",
        "manifest_table": "dataset_manifest",
        "reference_table": "reference_cases",
        "schema_revision": manifest["schema_revision"],
        "dataset_revision": manifest["dataset_revision"],
        "dataset_sha256": manifest["dataset_sha256"],
        "expected_case_count": manifest["case_count"],
        "purpose": manifest["purpose"],
        "qualification_eligible": manifest["qualification_eligible"],
    }
    try:
        result = verify_reference_store_from_environment(
            reference, environ=os.environ, connect=psycopg.connect
        )
    except ReferenceStoreError as error:
        raise SystemExit(str(error)) from error

    if result.get("reference_dataset_content_verified") is not True:
        raise RuntimeError("reference_dataset_content_not_verified")
    if result.get("read_only_privileges_verified") is not True:
        raise RuntimeError("evaluator_read_only_boundary_not_verified")
    if result.get("reference_case_count") != manifest["case_count"]:
        raise RuntimeError("reference_case_count_mismatch")
    if result.get("tls_verified") is not False:
        raise RuntimeError("loopback_service_transport_unexpected")

    print(
        "PostgreSQL custody preflight passed: "
        f"dataset={result['dataset_revision']} "
        f"sha256={result['dataset_sha256']} "
        f"cases={result['reference_case_count']} "
        "read_only=true network=loopback-only tls=not-required-for-loopback "
        "cohort_dispatch=not-authorized"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
