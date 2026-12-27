"""Safe reset helpers for the disposable M3 PostgreSQL reference role."""

from __future__ import annotations


def reset_evaluator_role(connection) -> None:
    """Revoke persistent database grants before recreating the evaluator role.

    Dropping the reference schema removes object-level grants, but PostgreSQL
    database privileges survive and otherwise make a second DROP ROLE fail.
    """
    existing_role = connection.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s",
        ("m3_evaluator",),
    ).fetchone()
    if existing_role is not None:
        connection.execute(
            "REVOKE ALL PRIVILEGES ON DATABASE m3_reference FROM m3_evaluator"
        )
    connection.execute("DROP ROLE IF EXISTS m3_evaluator")
