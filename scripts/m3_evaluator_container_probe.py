#!/usr/bin/env python3
"""Verify the synthetic PostgreSQL custody contract from an isolated evaluator container."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path("/workspace")
sys.path.insert(0, str(ROOT / "experiments" / "e007" / "evaluator"))

import psycopg  # noqa: E402
from postgres_reference import verify_reference_store  # noqa: E402


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def main() -> int:
    fixture_path = ROOT / "experiments/e007/reference-fixtures/m3-postgres-ci-v1.json"
    manifest_path = ROOT / "experiments/e007/reference-fixtures/m3-postgres-ci-v1.manifest.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    digest = hashlib.sha256(canonical_json(fixture)).hexdigest()
    if digest != manifest.get("dataset_sha256") or manifest.get("qualification_eligible") is not False:
        raise SystemExit("m3_container_fixture_contract_invalid")

    dsn = os.environ.get("M3_POSTGRES_DSN", "")
    parsed = urlsplit(dsn)
    if (
        parsed.scheme != "postgresql"
        or parsed.hostname != "172.30.0.2"
        or parsed.port != 5432
        or parsed.path != "/m3_reference"
        or parsed.query != "sslmode=disable"
    ):
        raise SystemExit("m3_container_dsn_policy_invalid")

    with psycopg.connect(dsn, sslmode="disable") as connection:
        verify_reference_store(
            connection,
            expected_role="m3_evaluator",
            schema="m3_reference",
            manifest_table="dataset_manifest",
            schema_revision=manifest["schema_revision"],
            dataset_revision=manifest["dataset_revision"],
            dataset_sha256=manifest["dataset_sha256"],
            reference_table="reference_cases",
            expected_case_count=manifest["case_count"],
            expected_purpose=manifest["purpose"],
            qualification_eligible=False,
            require_tls=False,
        )

    for address in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            connection = socket.create_connection(address, timeout=2)
        except OSError:
            continue
        else:
            connection.close()
            raise SystemExit("m3_container_public_egress_available")

    evidence = {
        "schema_version": 1,
        "database_connected": True,
        "reference_digest_verified": True,
        "evaluator_role_read_only": True,
        "outbound_egress_blocked": True,
        "qualification_eligible": False,
        "model_or_cohort_dispatched": False,
    }
    Path("/out/attestation.json").write_text(
        json.dumps(evidence, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
