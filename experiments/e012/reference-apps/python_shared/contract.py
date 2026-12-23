from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any



@dataclass(frozen=True)
class Principal:
    tenant_id: str
    can_create: bool
    can_rebuild: bool


class ContractError(Exception):
    pass


class Forbidden(ContractError):
    pass


class Conflict(ContractError):
    pass


def principal_from_authorization(header: str | None) -> Principal | None:
    if not isinstance(header, str) or not header.startswith("Bearer "):
        return None
    token = header[7:]
    if not token:
        return None
    candidates = (
        (os.environ.get("E012_TOKEN_TENANT_A"), Principal("tenant-a", True, True)),
        (os.environ.get("E012_TOKEN_TENANT_B"), Principal("tenant-b", True, True)),
        (os.environ.get("E012_TOKEN_READ_ONLY"), Principal("tenant-a", False, False)),
    )
    for expected, principal in candidates:
        if expected and hmac.compare_digest(token, expected):
            return principal
    return None


def validate_item_payload(payload: Any) -> dict[str, str | None]:
    if not isinstance(payload, dict) or "title" not in payload or set(payload) - {"title", "description"}:
        raise ValueError("invalid_payload")
    title = payload.get("title")
    if not isinstance(title, str):
        raise ValueError("invalid_title")
    title = title.strip()
    if not title or len(title) > 256:
        raise ValueError("invalid_title")
    description = payload.get("description")
    if description is not None:
        if not isinstance(description, str):
            raise ValueError("invalid_description")
        description = description.strip()
        if len(description) > 2000:
            raise ValueError("invalid_description")
        if not description:
            description = None
    return {"title": title, "description": description}


def _payload_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _connect(*, migrator: bool = False):
    import psycopg
    from psycopg.rows import dict_row

    variable = "E012_MIGRATOR_DSN" if migrator else "E012_DATABASE_DSN"
    dsn = os.environ.get(variable)
    if not dsn:
        raise RuntimeError(f"missing_{variable.lower()}")
    return psycopg.connect(dsn, row_factory=dict_row)


def apply_migration() -> None:
    schema_dir = Path(__file__).resolve().parents[1] / "schema"
    with _connect(migrator=True) as connection:
        for name in ("001_reference_contract.sql", "002_optional_description.sql"):
            migration = schema_dir / name
            connection.execute(migration.read_text(encoding="utf-8"), prepare=False)


def database_ready() -> bool:
    with _connect() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS count FROM e012_schema_migrations WHERE version IN (%s, %s)",
            ("001_reference_contract", "002_optional_description"),
        ).fetchone()
        return row is not None and row["count"] == 2


def create_item(principal: Principal, idempotency_key: str, title: str, description: str | None = None) -> dict[str, str | None]:
    if not principal.can_create:
        raise Forbidden("write_forbidden")
    if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 200:
        raise ValueError("invalid_idempotency_key")

    scope = "item.create"
    digest = _payload_hash({"description": description, "title": title})
    candidate_id = uuid.uuid4()

    with _connect() as connection:
        with connection.transaction():
            inserted = connection.execute(
                """
                INSERT INTO e012_idempotency
                    (tenant_id, scope, idempotency_key, request_sha256, response_kind, response_id)
                VALUES (%s, %s, %s, %s, 'item', %s)
                ON CONFLICT (tenant_id, scope, idempotency_key) DO NOTHING
                RETURNING response_id
                """,
                (principal.tenant_id, scope, idempotency_key, digest, candidate_id),
            ).fetchone()

            if inserted is not None:
                connection.execute(
                    "INSERT INTO e012_items (id, tenant_id, title, description) VALUES (%s, %s, %s, %s)",
                    (candidate_id, principal.tenant_id, title, description),
                )
                return {"id": str(candidate_id), "title": title, "description": description}

            existing = connection.execute(
                """
                SELECT request_sha256, response_kind, response_id
                FROM e012_idempotency
                WHERE tenant_id = %s AND scope = %s AND idempotency_key = %s
                """,
                (principal.tenant_id, scope, idempotency_key),
            ).fetchone()
            if existing is None:
                raise RuntimeError("idempotency_record_disappeared")
            if existing["request_sha256"] != digest or existing["response_kind"] != "item":
                raise Conflict("idempotency_key_reused")
            item = connection.execute(
                "SELECT id, title, description FROM e012_items WHERE tenant_id = %s AND id = %s",
                (principal.tenant_id, existing["response_id"]),
            ).fetchone()
            if item is None:
                raise RuntimeError("idempotent_item_missing")
            return {"id": str(item["id"]), "title": item["title"], "description": item["description"]}


def get_item(principal: Principal, item_id: str) -> dict[str, str | None] | None:
    try:
        parsed_id = uuid.UUID(item_id)
    except (ValueError, TypeError, AttributeError):
        return None
    with _connect() as connection:
        item = connection.execute(
            "SELECT id, title, description FROM e012_items WHERE tenant_id = %s AND id = %s",
            (principal.tenant_id, parsed_id),
        ).fetchone()
    if item is None:
        return None
    return {"id": str(item["id"]), "title": item["title"], "description": item["description"]}


def enqueue_rebuild(principal: Principal, item_id: str, idempotency_key: str) -> str | None:
    from psycopg.types.json import Jsonb

    if not principal.can_rebuild:
        raise Forbidden("rebuild_forbidden")
    if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 200:
        raise ValueError("invalid_idempotency_key")
    try:
        parsed_id = uuid.UUID(item_id)
    except (ValueError, TypeError, AttributeError):
        return None

    scope = f"item.rebuild:{parsed_id}"
    digest = _payload_hash({})
    candidate_job_id = uuid.uuid4()

    with _connect() as connection:
        with connection.transaction():
            item = connection.execute(
                "SELECT id FROM e012_items WHERE tenant_id = %s AND id = %s",
                (principal.tenant_id, parsed_id),
            ).fetchone()
            if item is None:
                return None

            inserted = connection.execute(
                """
                INSERT INTO e012_idempotency
                    (tenant_id, scope, idempotency_key, request_sha256, response_kind, response_id)
                VALUES (%s, %s, %s, %s, 'job', %s)
                ON CONFLICT (tenant_id, scope, idempotency_key) DO NOTHING
                RETURNING response_id
                """,
                (principal.tenant_id, scope, idempotency_key, digest, candidate_job_id),
            ).fetchone()

            if inserted is not None:
                connection.execute(
                    """
                    INSERT INTO e012_jobs
                        (id, tenant_id, item_id, scope, idempotency_key, status)
                    VALUES (%s, %s, %s, %s, %s, 'queued')
                    """,
                    (candidate_job_id, principal.tenant_id, parsed_id, scope, idempotency_key),
                )
                connection.execute(
                    """
                    INSERT INTO e012_outbox_events (id, job_id, event_type, payload)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        uuid.uuid4(),
                        candidate_job_id,
                        "item.rebuild.requested",
                        Jsonb({"job_id": str(candidate_job_id), "item_id": str(parsed_id)}),
                    ),
                )
                return str(candidate_job_id)

            existing = connection.execute(
                """
                SELECT request_sha256, response_kind, response_id
                FROM e012_idempotency
                WHERE tenant_id = %s AND scope = %s AND idempotency_key = %s
                """,
                (principal.tenant_id, scope, idempotency_key),
            ).fetchone()
            if existing is None:
                raise RuntimeError("idempotency_record_disappeared")
            if existing["request_sha256"] != digest or existing["response_kind"] != "job":
                raise Conflict("idempotency_key_reused")
            return str(existing["response_id"])
