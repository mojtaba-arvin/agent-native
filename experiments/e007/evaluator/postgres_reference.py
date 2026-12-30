"""Fail-closed PostgreSQL reference-store preflight for the protected M3 evaluator.

The evaluator role may read only the manifest and explicitly pinned reference
tables. Reference rows and database diagnostics are never returned.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

try:
    from .wireguard_config import validate_internal_postgres_dsn, validate_local_postgres_dsn
except ImportError:
    from wireguard_config import validate_internal_postgres_dsn, validate_local_postgres_dsn


class ReferenceStoreError(ValueError):
    """Stable, non-sensitive reference-store preflight failure."""


_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_SHA256 = re.compile(r"^[a-f0-9]{64}$")
LOCAL_SERVICE_POLICY = "m3-evaluator-job-local-postgres-v1"


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ReferenceStoreError(field + "_invalid")
    return value


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify_reference_store(
    connection: Any,
    *,
    expected_role: str,
    schema: str,
    manifest_table: str,
    schema_revision: str,
    dataset_revision: str,
    dataset_sha256: str,
    reference_table: str | None = None,
    expected_case_count: int | None = None,
    expected_purpose: str | None = None,
    qualification_eligible: bool | None = None,
    require_tls: bool = True,
    additional_allowed_relations: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Verify identity, transport, least privilege and frozen dataset contents."""
    role = _identifier(expected_role, "expected_role")
    schema_name = _identifier(schema, "schema")
    manifest_name = _identifier(manifest_table, "manifest_table")
    reference_name = _identifier(reference_table, "reference_table") if reference_table is not None else None
    if reference_name == manifest_name:
        raise ReferenceStoreError("reference_table_must_be_distinct")
    if not isinstance(schema_revision, str) or not schema_revision.strip():
        raise ReferenceStoreError("schema_revision_invalid")
    if not isinstance(dataset_revision, str) or not dataset_revision.strip():
        raise ReferenceStoreError("dataset_revision_invalid")
    if not isinstance(dataset_sha256, str) or not _SHA256.fullmatch(dataset_sha256):
        raise ReferenceStoreError("dataset_sha256_invalid")
    if reference_name is not None:
        if not isinstance(expected_case_count, int) or expected_case_count < 1:
            raise ReferenceStoreError("reference_case_count_invalid")
        if not isinstance(expected_purpose, str) or not expected_purpose.strip():
            raise ReferenceStoreError("reference_purpose_invalid")
        if not isinstance(qualification_eligible, bool):
            raise ReferenceStoreError("qualification_eligibility_invalid")

    allowed_tables = {manifest_name}
    if reference_name is not None:
        allowed_tables.add(reference_name)
    allowed_relations = {schema_name: allowed_tables}
    for additional_schema, tables in (additional_allowed_relations or {}).items():
        if (
            not isinstance(additional_schema, str)
            or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", additional_schema)
            or not isinstance(tables, set)
            or not tables
            or any(not isinstance(table, str) or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", table) for table in tables)
            or additional_schema in allowed_relations
        ):
            raise ReferenceStoreError("additional_readonly_relation_policy_invalid")
        allowed_relations[additional_schema] = tables
    allowed_relation_ids = {
        (allowed_schema, table)
        for allowed_schema, tables in allowed_relations.items()
        for table in tables
    }

    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT current_user, current_database(), "
            "current_setting('server_version_num')::integer, "
            "COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()), false), "
            "(SELECT rolsuper FROM pg_roles WHERE rolname = current_user), "
            "(SELECT rolcreatedb FROM pg_roles WHERE rolname = current_user), "
            "(SELECT rolcreaterole FROM pg_roles WHERE rolname = current_user), "
            "(SELECT rolreplication FROM pg_roles WHERE rolname = current_user), "
            "(SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user)"
        )
        identity = cursor.fetchone()
        if not identity or len(identity) != 9:
            raise ReferenceStoreError("connection_identity_unavailable")
        (actual_role, database, server_version, tls_active, is_superuser,
         can_create_db, can_create_role, can_replicate, can_bypass_rls) = identity
        if actual_role != role:
            raise ReferenceStoreError("evaluator_role_mismatch")
        if any(value is not False for value in (
            is_superuser, can_create_db, can_create_role, can_replicate, can_bypass_rls
        )):
            raise ReferenceStoreError("evaluator_role_is_privileged")
        if require_tls and tls_active is not True:
            raise ReferenceStoreError("tls_required")

        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_roles r "
            "WHERE r.rolname <> current_user "
            "AND pg_has_role(current_user, r.oid, 'MEMBER'))"
        )
        membership = cursor.fetchone()
        if not membership or len(membership) != 1:
            raise ReferenceStoreError("role_membership_probe_unavailable")
        if membership[0] is not False:
            raise ReferenceStoreError("evaluator_role_has_memberships")

        cursor.execute(
            "SELECT "
            "has_database_privilege(current_user, current_database(), 'CONNECT'), "
            "has_database_privilege(current_user, current_database(), 'CREATE'), "
            "has_database_privilege(current_user, current_database(), 'TEMP')"
        )
        database_privileges = cursor.fetchone()
        if not database_privileges or len(database_privileges) != 3:
            raise ReferenceStoreError("database_privilege_probe_unavailable")
        can_connect, can_create_database_objects, can_create_temp = database_privileges
        if can_connect is not True:
            raise ReferenceStoreError("database_connect_privilege_missing")
        if can_create_database_objects is not False or can_create_temp is not False:
            raise ReferenceStoreError("evaluator_role_database_privileged")

        cursor.execute(
            "SELECT n.nspname, c.relname, c.relkind, "
            "has_table_privilege(current_user, c.oid, 'SELECT'), "
            "has_table_privilege(current_user, c.oid, 'INSERT'), "
            "has_table_privilege(current_user, c.oid, 'UPDATE'), "
            "has_table_privilege(current_user, c.oid, 'DELETE'), "
            "has_table_privilege(current_user, c.oid, 'TRUNCATE'), "
            "has_table_privilege(current_user, c.oid, 'REFERENCES'), "
            "has_table_privilege(current_user, c.oid, 'TRIGGER') "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') "
            "AND c.relkind IN ('r', 'p', 'v', 'm', 'f') "
            "AND (has_table_privilege(current_user, c.oid, 'SELECT') OR "
            "has_table_privilege(current_user, c.oid, 'INSERT') OR "
            "has_table_privilege(current_user, c.oid, 'UPDATE') OR "
            "has_table_privilege(current_user, c.oid, 'DELETE') OR "
            "has_table_privilege(current_user, c.oid, 'TRUNCATE') OR "
            "has_table_privilege(current_user, c.oid, 'REFERENCES') OR "
            "has_table_privilege(current_user, c.oid, 'TRIGGER'))"
        )
        relation_grants = cursor.fetchall()
        visible_relations: set[tuple[str, str]] = set()
        for grant in relation_grants:
            if len(grant) != 10:
                raise ReferenceStoreError("relation_privilege_probe_unavailable")
            grant_schema, grant_table, _kind, can_select, *other_grants = grant
            if (grant_schema, grant_table) not in allowed_relation_ids:
                raise ReferenceStoreError("evaluator_role_can_read_other_relation")
            if can_select is not True or any(value is not False for value in other_grants):
                raise ReferenceStoreError("evaluator_role_excessive_privileges")
            visible_relations.add((grant_schema, grant_table))
        if visible_relations != allowed_relation_ids:
            raise ReferenceStoreError("required_read_privilege_missing")

        cursor.execute(
            "SELECT n.nspname, c.relname, "
            "has_sequence_privilege(current_user, c.oid, 'USAGE'), "
            "has_sequence_privilege(current_user, c.oid, 'SELECT'), "
            "has_sequence_privilege(current_user, c.oid, 'UPDATE') "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') "
            "AND c.relkind = 'S' "
            "AND (has_sequence_privilege(current_user, c.oid, 'USAGE') OR "
            "has_sequence_privilege(current_user, c.oid, 'SELECT') OR "
            "has_sequence_privilege(current_user, c.oid, 'UPDATE'))"
        )
        if cursor.fetchall():
            raise ReferenceStoreError("evaluator_role_has_sequence_privileges")

        cursor.execute(
            "SELECT n.nspname FROM pg_namespace n "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') "
            "AND has_schema_privilege(current_user, n.oid, 'CREATE')"
        )
        if cursor.fetchall():
            raise ReferenceStoreError("evaluator_role_has_schema_create")

        for allowed_schema, tables in allowed_relations.items():
            for table in sorted(tables):
                qualified = f"{allowed_schema}.{table}"
                cursor.execute(
                    "SELECT "
                    "has_schema_privilege(current_user, %s, 'USAGE'), "
                    "has_schema_privilege(current_user, %s, 'CREATE'), "
                    "has_table_privilege(current_user, %s, 'SELECT'), "
                    "has_table_privilege(current_user, %s, 'INSERT'), "
                    "has_table_privilege(current_user, %s, 'UPDATE'), "
                    "has_table_privilege(current_user, %s, 'DELETE'), "
                    "has_table_privilege(current_user, %s, 'TRUNCATE'), "
                    "has_table_privilege(current_user, %s, 'REFERENCES'), "
                    "has_table_privilege(current_user, %s, 'TRIGGER')",
                    (allowed_schema, allowed_schema, qualified, qualified, qualified,
                     qualified, qualified, qualified, qualified),
                )
                privileges = cursor.fetchone()
                if not privileges or len(privileges) != 9:
                    raise ReferenceStoreError("privilege_probe_unavailable")
                usage, create, select, insert, update, delete, truncate, references, trigger = privileges
                if usage is not True or select is not True:
                    raise ReferenceStoreError("required_read_privilege_missing")
                if any(value is not False for value in (
                    create, insert, update, delete, truncate, references, trigger
                )):
                    raise ReferenceStoreError("evaluator_role_excessive_privileges")

        if reference_name is None:
            cursor.execute(
                f'SELECT schema_revision, dataset_revision, dataset_sha256 '
                f'FROM "{schema_name}"."{manifest_name}" WHERE active = TRUE'
            )
            rows = cursor.fetchall()
            if len(rows) != 1 or len(rows[0]) != 3:
                raise ReferenceStoreError("active_dataset_manifest_not_unique")
            actual_schema, actual_dataset, actual_digest = rows[0]
            actual_count = None
        else:
            cursor.execute(
                f'SELECT schema_revision, dataset_revision, dataset_sha256, '
                f'case_count, purpose, qualification_eligible '
                f'FROM "{schema_name}"."{manifest_name}" WHERE active = TRUE'
            )
            rows = cursor.fetchall()
            if len(rows) != 1 or len(rows[0]) != 6:
                raise ReferenceStoreError("active_dataset_manifest_not_unique")
            (actual_schema, actual_dataset, actual_digest, actual_count,
             actual_purpose, actual_qualification_eligible) = rows[0]
        if (actual_schema, actual_dataset, actual_digest) != (
            schema_revision, dataset_revision, dataset_sha256
        ):
            raise ReferenceStoreError("reference_dataset_revision_mismatch")

        if reference_name is not None:
            if (actual_count, actual_purpose, actual_qualification_eligible) != (
                expected_case_count, expected_purpose, qualification_eligible
            ):
                raise ReferenceStoreError("reference_dataset_manifest_mismatch")
            cursor.execute(
                f'SELECT task_id, case_id, expected_assertions, score_weight '
                f'FROM "{schema_name}"."{reference_name}" ORDER BY case_order'
            )
            case_rows = cursor.fetchall()
            if len(case_rows) != expected_case_count:
                raise ReferenceStoreError("reference_dataset_case_count_mismatch")
            cases = [
                {
                    "task_id": task_id,
                    "case_id": case_id,
                    "expected_assertions": expected_assertions,
                    "score_weight": float(score_weight),
                }
                for task_id, case_id, expected_assertions, score_weight in case_rows
            ]
            canonical_dataset = {
                "schema_version": 1,
                "schema_revision": schema_revision,
                "dataset_revision": dataset_revision,
                "purpose": expected_purpose,
                "qualification_eligible": qualification_eligible,
                "cases": cases,
            }
            actual_content_digest = hashlib.sha256(_canonical_json(canonical_dataset)).hexdigest()
            if actual_content_digest != dataset_sha256:
                raise ReferenceStoreError("reference_dataset_content_digest_mismatch")

        return {
            "status": "verified",
            "database": database,
            "server_version_num": server_version,
            "evaluator_role": role,
            "schema": schema_name,
            "manifest_table": manifest_name,
            "reference_table": reference_name,
            "schema_revision": schema_revision,
            "dataset_revision": dataset_revision,
            "dataset_sha256": dataset_sha256,
            "reference_case_count": actual_count,
            "tls_verified": bool(tls_active),
            "read_only_privileges_verified": True,
            "reference_dataset_content_verified": reference_name is not None,
        }
    except ReferenceStoreError:
        raise
    except Exception as error:
        raise ReferenceStoreError("reference_store_preflight_failed") from error
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass


def verify_reference_store_from_environment(
    reference: dict[str, Any], *, environ: Any, connect: Any,
    additional_allowed_relations: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Connect only with the named job-scoped DSN and enforce the pinned transport mode."""
    if not isinstance(reference, dict):
        raise ReferenceStoreError("postgres_reference_invalid")
    secret_name = reference.get("connection_secret_env")
    if not isinstance(secret_name, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{2,127}", secret_name):
        raise ReferenceStoreError("postgres_secret_env_name_invalid")
    dsn = environ.get(secret_name)
    if not isinstance(dsn, str) or not dsn.strip():
        raise ReferenceStoreError("postgres_connection_secret_missing")

    require_tls = reference.get("require_tls", True)
    if not isinstance(require_tls, bool):
        raise ReferenceStoreError("postgres_tls_policy_invalid")
    network_policy = reference.get("network_policy_id")
    if require_tls:
        if network_policy not in (None, "m3-evaluator-wireguard-v1"):
            raise ReferenceStoreError("remote_postgres_network_policy_invalid")
    elif network_policy == LOCAL_SERVICE_POLICY:
        if (
            reference.get("network_interface") != "lo"
            or reference.get("network_mode") != "host"
            or reference.get("agent_network_mode") != "none"
        ):
            raise ReferenceStoreError("local_postgres_network_policy_invalid")
        try:
            validate_local_postgres_dsn(
                dsn, database_cidr=reference.get("database_cidr", "")
            )
        except ValueError as error:
            raise ReferenceStoreError("local_postgres_dsn_policy_invalid") from error
    elif network_policy == "m3-evaluator-internal-network-v1":
        if (
            reference.get("network_interface") != "eth0"
            or reference.get("network_mode") != "bridge"
            or reference.get("agent_network_mode") != "none"
        ):
            raise ReferenceStoreError("internal_postgres_network_policy_invalid")
        try:
            validate_internal_postgres_dsn(
                dsn, database_cidr=reference.get("database_cidr", "")
            )
        except ValueError as error:
            raise ReferenceStoreError("internal_postgres_dsn_policy_invalid") from error
    else:
        raise ReferenceStoreError("remote_postgres_tls_downgrade_rejected")

    connection = None
    try:
        connection = connect(dsn, sslmode="verify-full" if require_tls else "disable")
        return verify_reference_store(
            connection,
            expected_role=reference.get("evaluator_role", "m3_evaluator"),
            schema=reference["schema"],
            manifest_table=reference["manifest_table"],
            schema_revision=reference["schema_revision"],
            dataset_revision=reference["dataset_revision"],
            dataset_sha256=reference["dataset_sha256"],
            reference_table=reference.get("reference_table"),
            expected_case_count=reference.get("expected_case_count"),
            expected_purpose=reference.get("purpose"),
            qualification_eligible=reference.get("qualification_eligible"),
            require_tls=require_tls,
            additional_allowed_relations=additional_allowed_relations,
        )
    except ReferenceStoreError:
        raise
    except Exception as error:
        raise ReferenceStoreError("reference_store_connection_failed") from error
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
