from __future__ import annotations

import unittest

from scripts.setup_m3_ephemeral_postgres import _reset_evaluator_role


class FakeCursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, role_exists: bool):
        self.role_exists = role_exists
        self.statements: list[str] = []

    def execute(self, statement, params=None):
        self.statements.append(str(statement))
        if str(statement) == "SELECT 1 FROM pg_roles WHERE rolname = %s":
            return FakeCursor({"present": 1} if self.role_exists else None)
        return FakeCursor(None)


class M3PostgresProvisioningTests(unittest.TestCase):
    def test_existing_role_database_grants_are_revoked_before_drop(self) -> None:
        connection = FakeConnection(role_exists=True)

        _reset_evaluator_role(connection)

        revoke = "REVOKE ALL PRIVILEGES ON DATABASE m3_reference FROM m3_evaluator"
        drop = "DROP ROLE IF EXISTS m3_evaluator"
        self.assertIn(revoke, connection.statements)
        self.assertIn(drop, connection.statements)
        self.assertLess(connection.statements.index(revoke), connection.statements.index(drop))

    def test_missing_role_is_dropped_idempotently_without_revoke(self) -> None:
        connection = FakeConnection(role_exists=False)

        _reset_evaluator_role(connection)

        self.assertNotIn(
            "REVOKE ALL PRIVILEGES ON DATABASE m3_reference FROM m3_evaluator",
            connection.statements,
        )
        self.assertEqual(connection.statements[-1], "DROP ROLE IF EXISTS m3_evaluator")


if __name__ == "__main__":
    unittest.main()
