"""Provision the ephemeral M3 PostgreSQL reference store from inside its evaluator container.

The caller receives the generated evaluator DSN in-process only. This module never
writes DSNs to GitHub Actions environment files or prints credentials.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from ipaddress import ip_address
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = ROOT / "experiments" / "e007" / "reference-fixtures" / "m3-postgres-ci-v1.json"
MANIFEST_PATH = ROOT / "experiments" / "e007" / "reference-fixtures" / "m3-postgres-ci-v1.manifest.json"
EVALUATOR_ROLE = "m3_evaluator"
SERVICE_IMAGE = "amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986"


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def provision_reference_store(admin_dsn: str, *, evaluator_host: str) -> tuple[str, dict]:
    """Create the synthetic CI store and return its DSN only to the in-container caller."""
    if not isinstance(admin_dsn, str) or not admin_dsn:
        raise RuntimeError("postgres_admin_connection_missing")
    try:
        address = ip_address(evaluator_host)
    except ValueError as error:
        raise RuntimeError("evaluator_database_host_invalid") from error
    if str(address) not in {"127.0.0.1", "172.30.0.2"}:
        raise RuntimeError("evaluator_database_host_not_allowlisted")

    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    actual_digest = hashlib.sha256(canonical_json(fixture)).hexdigest()
    if actual_digest != manifest.get("dataset_sha256"):
        raise RuntimeError("m3_reference_fixture_digest_mismatch")
    if fixture.get("dataset_revision") != manifest.get("dataset_revision"):
        raise RuntimeError("m3_reference_fixture_revision_mismatch")
    if fixture.get("schema_revision") != manifest.get("schema_revision"):
        raise RuntimeError("m3_reference_fixture_schema_mismatch")
    if len(fixture.get("cases", [])) != manifest.get("case_count"):
        raise RuntimeError("m3_reference_fixture_case_count_mismatch")
    if manifest.get("qualification_eligible") is not False:
        raise RuntimeError("m3_ci_fixture_must_not_qualify_models")
    if os.environ.get("M3_POSTGRES_SERVICE_IMAGE") != manifest.get("service_image") or manifest.get("service_image") != SERVICE_IMAGE:
        raise RuntimeError("m3_postgres_service_image_mismatch")

    evaluator_password = secrets.token_urlsafe(32)
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute("DROP SCHEMA IF EXISTS m3_reference CASCADE")
        connection.execute("DROP ROLE IF EXISTS m3_evaluator")
        connection.execute(
            sql.SQL(
                "CREATE ROLE m3_evaluator LOGIN PASSWORD {} "
                "NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
            ).format(sql.Literal(evaluator_password))
        )
        connection.execute("REVOKE CREATE, TEMPORARY ON DATABASE m3_reference FROM PUBLIC")
        connection.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        connection.execute("CREATE SCHEMA m3_reference AUTHORIZATION CURRENT_USER")
        connection.execute("REVOKE ALL ON SCHEMA m3_reference FROM PUBLIC")
        connection.execute("GRANT USAGE ON SCHEMA m3_reference TO m3_evaluator")
        connection.execute(
            """
            CREATE TABLE m3_reference.dataset_manifest (
                schema_revision TEXT NOT NULL,
                dataset_revision TEXT PRIMARY KEY,
                dataset_sha256 TEXT NOT NULL CHECK (length(dataset_sha256) = 64),
                case_count INTEGER NOT NULL CHECK (case_count > 0),
                purpose TEXT NOT NULL,
                qualification_eligible BOOLEAN NOT NULL,
                active BOOLEAN NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE m3_reference.reference_cases (
                case_order INTEGER NOT NULL UNIQUE,
                task_id TEXT NOT NULL,
                case_id TEXT NOT NULL,
                expected_assertions JSONB NOT NULL,
                score_weight DOUBLE PRECISION NOT NULL CHECK (score_weight > 0),
                PRIMARY KEY (task_id, case_id)
            )
            """
        )
        connection.execute(
            """
            INSERT INTO m3_reference.dataset_manifest
                (schema_revision, dataset_revision, dataset_sha256, case_count,
                 purpose, qualification_eligible, active)
            VALUES (%s, %s, %s, %s, %s, %s, TRUE)
            """,
            (
                manifest["schema_revision"], manifest["dataset_revision"],
                manifest["dataset_sha256"], manifest["case_count"],
                manifest["purpose"], manifest["qualification_eligible"],
            ),
        )
        for case_order, case in enumerate(fixture["cases"]):
            connection.execute(
                """
                INSERT INTO m3_reference.reference_cases
                    (case_order, task_id, case_id, expected_assertions, score_weight)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (case_order, case["task_id"], case["case_id"],
                 Jsonb(case["expected_assertions"]), case["score_weight"]),
            )
        connection.execute(
            "GRANT SELECT ON TABLE m3_reference.dataset_manifest, "
            "m3_reference.reference_cases TO m3_evaluator"
        )
        connection.execute("REVOKE ALL ON ALL TABLES IN SCHEMA m3_reference FROM PUBLIC")
        connection.execute("REVOKE CREATE ON SCHEMA m3_reference FROM m3_evaluator")
        connection.execute("REVOKE CREATE, TEMPORARY ON DATABASE m3_reference FROM m3_evaluator")
        connection.execute("GRANT CONNECT ON DATABASE m3_reference TO m3_evaluator")

    evaluator_dsn = (
        "postgresql://m3_evaluator:" + evaluator_password
        + f"@{address}:5432/m3_reference?sslmode=disable"
    )
    return evaluator_dsn, manifest


def mask_github_secret(value: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{value}")


def write_github_env(values: dict[str, str]) -> None:
    env_file = os.environ.get("GITHUB_ENV")
    if not env_file:
        raise RuntimeError("github_env_missing")
    with open(env_file, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            if key.endswith("_DSN"):
                mask_github_secret(value)
            handle.write(f"{key}={value}\n")


def main() -> int:
    # Legacy real-cohort workflow path; #1191 follow-up moves this path into
    # the digest-pinned evaluator container. Synthetic custody CI never calls
    # this CLI and never exports a DSN.
    admin_dsn = os.environ.get("M3_POSTGRES_ADMIN_DSN")
    if not admin_dsn:
        raise RuntimeError("postgres_admin_dsn_missing")
    evaluator_dsn, _manifest = provision_reference_store(
        admin_dsn, evaluator_host="127.0.0.1"
    )
    container_dsn = evaluator_dsn.replace("@127.0.0.1:", "@172.30.0.2:")
    write_github_env(
        {
            "M3_POSTGRES_DSN": evaluator_dsn,
            "M3_POSTGRES_CONTAINER_DSN": container_dsn,
            "M3_EVALUATOR_DOCKER_NETWORK": "m3-evaluator-internal",
            "M3_TEST_POSTGRES_DSN": admin_dsn,
            "M3_EVALUATOR_NETWORK_POLICY": "m3-evaluator-job-local-postgres-v1",
            "M3_EVALUATOR_NETWORK_INTERFACE": "lo",
            "M3_EVALUATOR_DATABASE_CIDR": "127.0.0.1/32",
        }
    )
    print("Legacy real-cohort setup complete; synthetic custody CI uses container-local provisioning.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
