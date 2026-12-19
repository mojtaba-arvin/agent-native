from __future__ import annotations

import unittest

try:
    from .postgres_reference import ReferenceStoreError, verify_reference_store, verify_reference_store_from_environment
except ImportError:  # direct test-module execution
    from postgres_reference import ReferenceStoreError, verify_reference_store, verify_reference_store_from_environment


class FakeCursor:
    def __init__(self, identity=("m3_evaluator", "m3_reference", 160000, True, False, False, False, False, False),
                 privileges=(True, False, True, False, False, False, False, False, False),
                 rows=(("schema-v1", "dataset-v1", "a" * 64),), error=None, membership=False):
        self.identity = identity
        self.privileges = privileges
        self.membership = membership
        self.rows = rows
        self.error = error
        self.calls = []
        self.closed = False

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if self.error:
            raise self.error

    def fetchone(self):
        if len(self.calls) == 1:
            return self.identity
        if len(self.calls) == 2:
            return (self.membership,)
        return self.privileges

    def fetchall(self):
        return self.rows

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


class PostgreSQLReferenceTests(unittest.TestCase):
    def verify(self, cursor, **overrides):
        args = {
            "expected_role": "m3_evaluator",
            "schema": "m3_reference",
            "manifest_table": "dataset_manifest",
            "schema_revision": "schema-v1",
            "dataset_revision": "dataset-v1",
            "dataset_sha256": "a" * 64,
        }
        args.update(overrides)
        return verify_reference_store(FakeConnection(cursor), **args)

    def test_accepts_exact_tls_read_only_dataset(self):
        cursor = FakeCursor()
        result = self.verify(cursor)
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["tls_verified"])
        self.assertTrue(result["read_only_privileges_verified"])
        self.assertTrue(cursor.closed)

    def test_rejects_wrong_role(self):
        with self.assertRaisesRegex(ReferenceStoreError, "evaluator_role_mismatch"):
            self.verify(FakeCursor(identity=("postgres", "m3_reference", 160000, True, True, True, True, False, False)))

    def test_rejects_missing_tls(self):
        with self.assertRaisesRegex(ReferenceStoreError, "tls_required"):
            self.verify(FakeCursor(identity=("m3_evaluator", "m3_reference", 160000, False, False, False, False, False, False)))

    def test_rejects_privileged_role_attributes(self):
        for index in (4, 5, 6, 7, 8):
            identity = ["m3_evaluator", "m3_reference", 160000, True, False, False, False, False, False]
            identity[index] = True
            with self.subTest(attribute=index), self.assertRaisesRegex(ReferenceStoreError, "evaluator_role_is_privileged"):
                self.verify(FakeCursor(identity=tuple(identity)))

    def test_rejects_membership_in_other_roles(self):
        with self.assertRaisesRegex(ReferenceStoreError, "evaluator_role_has_memberships"):
            self.verify(FakeCursor(membership=True))

    def test_rejects_any_write_or_ddl_privilege(self):
        for index in (1, 3, 4, 5, 6, 7, 8):
            privileges = [True, False, True, False, False, False, False, False, False]
            privileges[index] = True
            with self.subTest(privilege=index), self.assertRaises(ReferenceStoreError):
                self.verify(FakeCursor(privileges=tuple(privileges)))

    def test_rejects_missing_select_or_usage(self):
        for privileges in (
            (False, False, True, False, False, False, False, False, False),
            (True, False, False, False, False, False, False, False, False),
        ):
            with self.subTest(privileges=privileges), self.assertRaises(ReferenceStoreError):
                self.verify(FakeCursor(privileges=privileges))

    def test_rejects_missing_duplicate_or_mismatched_manifest(self):
        for rows in ((), (("schema-v1", "dataset-v1", "a" * 64),) * 2,
                     (("schema-v2", "dataset-v1", "a" * 64),),
                     (("schema-v1", "dataset-v2", "a" * 64),),
                     (("schema-v1", "dataset-v1", "b" * 64),)):
            with self.subTest(rows=rows), self.assertRaises(ReferenceStoreError):
                self.verify(FakeCursor(rows=rows))

    def test_rejects_invalid_identifiers_and_digest(self):
        for overrides in (
            {"schema": "m3_reference; DROP SCHEMA public"},
            {"manifest_table": "x.y"},
            {"expected_role": "postgres"},
            {"dataset_sha256": "not-a-digest"},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ReferenceStoreError):
                self.verify(FakeCursor(), **overrides)

    def test_environment_secret_is_used_with_verify_full_and_connection_closed(self):
        class Connection(FakeConnection):
            def close(self):
                self.closed = True
        cursor = FakeCursor()
        connection = Connection(cursor)
        captured = {}
        def connect(dsn, **kwargs):
            captured.update({"dsn": dsn, **kwargs})
            return connection
        reference = {"connection_secret_env": "M3_POSTGRES_DSN", "schema": "m3_reference", "manifest_table": "dataset_manifest", "schema_revision": "schema-v1", "dataset_revision": "dataset-v1", "dataset_sha256": "a" * 64}
        result = verify_reference_store_from_environment(reference, environ={"M3_POSTGRES_DSN": "postgresql://user:pass@db/private?sslmode=disable"}, connect=connect)
        self.assertEqual(captured["sslmode"], "verify-full")
        self.assertEqual(captured["dsn"].split("?")[0], "postgresql://user:pass@db/private")
        self.assertTrue(connection.closed)
        self.assertEqual(result["status"], "verified")

    def test_missing_environment_secret_fails_closed(self):
        reference = {"connection_secret_env": "M3_POSTGRES_DSN", "schema": "m3_reference", "manifest_table": "dataset_manifest", "schema_revision": "schema-v1", "dataset_revision": "dataset-v1", "dataset_sha256": "a" * 64}
        with self.assertRaisesRegex(ReferenceStoreError, "postgres_connection_secret_missing"):
            verify_reference_store_from_environment(reference, environ={}, connect=lambda *args, **kwargs: self.fail("must not connect"))

    def test_database_errors_are_redacted(self):
        with self.assertRaisesRegex(ReferenceStoreError, "^reference_store_preflight_failed$"):
            self.verify(FakeCursor(error=RuntimeError("postgres://secret-password")))


if __name__ == "__main__":
    unittest.main()
