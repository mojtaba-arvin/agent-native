"""Fail-closed PostgreSQL reference-store preflight for the protected M3 evaluator.

This module accepts a DB-API connection supplied by the protected evaluator
runtime. It never accepts a DSN from the run lock and never returns reference
rows or raw database diagnostics.
"""
from __future__ import annotations

import re
from typing import Any

class ReferenceStoreError(ValueError):
    """Stable, non-sensitive reference-store preflight failure."""

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_SHA256 = re.compile(r"^[a-f0-9]{64}$")


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ReferenceStoreError(field + "_invalid")
    return value


def verify_reference_store(
    connection: Any,
    *,
    expected_role: str,
    schema: str,
    manifest_table: str,
    schema_revision: str,
    dataset_revision: str,
    dataset_sha256: str,
    require_tls: bool = True,
) -> dict[str, Any]:
    """Verify identity, TLS, least privilege and frozen dataset metadata.

    The manifest table must expose exactly the metadata columns selected below.
    Its contents are private: only equality checks and non-secret identifiers
    are returned. The caller must pass a connection created from an
    Environment-scoped secret, never from run-lock data.
    """
    role = _identifier(expected_role, "expected_role")
    schema_name = _identifier(schema, "schema")
    table_name = _identifier(manifest_table, "manifest_table")
    if not isinstance(schema_revision, str) or not schema_revision.strip():
        raise ReferenceStoreError("schema_revision_invalid")
    if not isinstance(dataset_revision, str) or not dataset_revision.strip():
        raise ReferenceStoreError("dataset_revision_invalid")
    if not isinstance(dataset_sha256, str) or not _SHA256.fullmatch(dataset_sha256):
        raise ReferenceStoreError("dataset_sha256_invalid")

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
        for grant in relation_grants:
            if len(grant) != 10:
                raise ReferenceStoreError("relation_privilege_probe_unavailable")
            grant_schema, grant_table, _kind, can_select, *other_grants = grant
            if (grant_schema, grant_table) != (schema_name, table_name):
                raise ReferenceStoreError("evaluator_role_can_read_other_relation")
            if can_select is not True or any(value is not False for value in other_grants):
                raise ReferenceStoreError("evaluator_role_excessive_privileges")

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
            (schema_name, schema_name, f"{schema_name}.{table_name}",
             f"{schema_name}.{table_name}", f"{schema_name}.{table_name}",
             f"{schema_name}.{table_name}", f"{schema_name}.{table_name}",
             f"{schema_name}.{table_name}", f"{schema_name}.{table_name}"),
        )
        privileges = cursor.fetchone()
        if not privileges or len(privileges) != 9:
            raise ReferenceStoreError("privilege_probe_unavailable")
        usage, create, select, insert, update, delete, truncate, references, trigger = privileges
        if usage is not True or select is not True:
            raise ReferenceStoreError("required_read_privilege_missing")
        if any(value is not False for value in (create, insert, update, delete, truncate, references, trigger)):
            raise ReferenceStoreError("evaluator_role_excessive_privileges")

        # Table and column names are validated identifiers; values remain parameters.
        cursor.execute(
            f'SELECT schema_revision, dataset_revision, dataset_sha256 '
            f'FROM "{schema_name}"."{table_name}" WHERE active = TRUE'
        )
        rows = cursor.fetchall()
        if len(rows) != 1:
            raise ReferenceStoreError("active_dataset_manifest_not_unique")
        actual_schema, actual_dataset, actual_digest = rows[0]
        if (actual_schema, actual_dataset, actual_digest) != (
            schema_revision, dataset_revision, dataset_sha256
        ):
            raise ReferenceStoreError("reference_dataset_revision_mismatch")
        return {
            "status": "verified",
            "database": database,
            "server_version_num": server_version,
            "evaluator_role": role,
            "schema": schema_name,
            "manifest_table": table_name,
            "schema_revision": schema_revision,
            "dataset_revision": dataset_revision,
            "dataset_sha256": dataset_sha256,
            "tls_verified": bool(tls_active),
            "read_only_privileges_verified": True,
        }
    except ReferenceStoreError:
        raise
    except Exception as error:
        # Never leak driver errors, SQL text, connection data, or reference rows.
        raise ReferenceStoreError("reference_store_preflight_failed") from error
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass


def verify_reference_store_from_environment(reference: dict[str, Any], *, environ: Any, connect: Any) -> dict[str, Any]:
    """Open a TLS-verified connection using only the named protected env secret."""
    if not isinstance(reference, dict):
        raise ReferenceStoreError("postgres_reference_invalid")
    secret_name = reference.get("connection_secret_env")
    if not isinstance(secret_name, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{2,127}", secret_name):
        raise ReferenceStoreError("postgres_secret_env_name_invalid")
    dsn = environ.get(secret_name)
    if not isinstance(dsn, str) or not dsn.strip():
        raise ReferenceStoreError("postgres_connection_secret_missing")
    connection = None
    try:
        # Explicit keyword overrides any weaker sslmode in the connection string.
        connection = connect(dsn, sslmode="verify-full")
        return verify_reference_store(
            connection,
            expected_role=reference.get("evaluator_role", "m3_evaluator"),
            schema=reference["schema"],
            manifest_table=reference["manifest_table"],
            schema_revision=reference["schema_revision"],
            dataset_revision=reference["dataset_revision"],
            dataset_sha256=reference["dataset_sha256"],
            require_tls=True,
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
