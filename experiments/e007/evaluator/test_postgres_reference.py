from __future__ import annotations

import hashlib
import json
import os
import unittest
from pathlib import Path
from urllib.parse import urlparse

try:
    from .postgres_reference import ReferenceStoreError, verify_reference_store, verify_reference_store_from_environment
except ImportError:  # direct test-module execution
    from postgres_reference import ReferenceStoreError, verify_reference_store, verify_reference_store_from_environment


class FakeCursor:
    def __init__(
        self,
        identity=("m3_evaluator", "m3_reference", 160000, True, False, False, False, False, False),
        privileges=(True, False, True, False, False, False, False, False, False),
        rows=(("schema-v1", "dataset-v1", "a" * 64),),
        error=None,
        membership=False,
        database_privileges=(True, False, False),
        relation_grants=None,
        sequence_grants=(),
        create_schemas=(),
    ):
        self.identity = identity
        self.privileges = privileges
        self.membership = membership
        self.database_privileges = database_privileges
        self.relation_grants = relation_grants if relation_grants is not None else (
            ("m3_reference", "dataset_manifest", "r", True, False, False, False, False, False, False),
        )
        self.sequence_grants = sequence_grants
        self.create_schemas = create_schemas
        self.rows = rows
        self.error = error
        self.calls = []
        self.closed = False

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if self.error:
            raise self.error

    def fetchone(self):
        call_count = len(self.calls)
        if call_count == 1:
            return self.identity
        if call_count == 2:
            return (self.membership,)
        if call_count == 3:
            return self.database_privileges
        return self.privileges

    def fetchall(self):
        call_count = len(self.calls)
        if call_count == 4:
            return self.relation_grants
        if call_count == 5:
            return self.sequence_grants
        if call_count == 6:
            return self.create_schemas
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

    def test_rejects_database_create_or_temp_privileges(self):
        for privileges in ((True, True, False), (True, False, True), (False, False, False)):
            with self.subTest(privileges=privileges), self.assertRaises(ReferenceStoreError):
                self.verify(FakeCursor(database_privileges=privileges))

    def test_rejects_select_on_any_other_relation_including_public_grants(self):
        for relation in (
            ("public", "unrelated", "r", True, False, False, False, False, False, False),
            ("m3_reference", "another_table", "r", True, False, False, False, False, False, False),
        ):
            with self.subTest(relation=relation), self.assertRaisesRegex(
                ReferenceStoreError, "evaluator_role_can_read_other_relation"
            ):
                self.verify(FakeCursor(relation_grants=(
                    ("m3_reference", "dataset_manifest", "r", True, False, False, False, False, False, False),
                    relation,
                )))

    def test_rejects_sequence_privileges(self):
        with self.assertRaisesRegex(ReferenceStoreError, "evaluator_role_has_sequence_privileges"):
            self.verify(FakeCursor(sequence_grants=(("m3_reference", "private_seq", True, False, False),)))

    def test_rejects_schema_create_privilege(self):
        with self.assertRaisesRegex(ReferenceStoreError, "evaluator_role_has_schema_create"):
            self.verify(FakeCursor(create_schemas=(("m3_reference",),)))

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

    def test_local_service_policy_uses_loopback_and_allows_only_local_transport(self):
        cursor = FakeCursor(identity=("m3_evaluator", "m3_reference", 160000, False, False, False, False, False, False))
        connection = FakeConnection(cursor)
        captured = {}
        reference = {
            "connection_secret_env": "M3_POSTGRES_DSN",
            "network_policy_id": "m3-evaluator-job-local-postgres-v1",
            "network_interface": "lo",
            "network_mode": "host",
            "agent_network_mode": "none",
            "database_cidr": "127.0.0.1/32",
            "require_tls": False,
            "schema": "m3_reference",
            "manifest_table": "dataset_manifest",
            "schema_revision": "schema-v1",
            "dataset_revision": "dataset-v1",
            "dataset_sha256": "a" * 64,
        }
        def connect(dsn, **kwargs):
            captured.update({"dsn": dsn, **kwargs})
            return connection
        result = verify_reference_store_from_environment(
            reference,
            environ={"M3_POSTGRES_DSN": "postgresql://user:pass@127.0.0.1:5432/m3_reference?sslmode=disable"},
            connect=connect,
        )
        self.assertEqual(captured["sslmode"], "disable")
        self.assertFalse(result["tls_verified"])
        self.assertEqual(result["status"], "verified")

    def test_remote_policy_cannot_disable_tls(self):
        reference = {
            "connection_secret_env": "M3_POSTGRES_DSN",
            "network_policy_id": "m3-evaluator-wireguard-v1",
            "require_tls": False,
        }
        with self.assertRaisesRegex(ReferenceStoreError, "remote_postgres_tls_downgrade_rejected"):
            verify_reference_store_from_environment(
                reference,
                environ={"M3_POSTGRES_DSN": "postgresql://user:pass@127.0.0.1:5432/m3_reference?sslmode=disable"},
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )

    def test_local_service_policy_rejects_remote_host_before_connect(self):
        reference = {
            "connection_secret_env": "M3_POSTGRES_DSN",
            "network_policy_id": "m3-evaluator-job-local-postgres-v1",
            "network_interface": "lo",
            "network_mode": "host",
            "agent_network_mode": "none",
            "database_cidr": "127.0.0.1/32",
            "require_tls": False,
        }
        with self.assertRaisesRegex(ReferenceStoreError, "local_postgres_dsn_policy_invalid"):
            verify_reference_store_from_environment(
                reference,
                environ={"M3_POSTGRES_DSN": "postgresql://user:pass@10.77.0.10:5432/m3_reference?sslmode=disable"},
                connect=lambda *args, **kwargs: self.fail("must not connect"),
            )
    def test_missing_environment_secret_fails_closed(self):
        reference = {"connection_secret_env": "M3_POSTGRES_DSN", "schema": "m3_reference", "manifest_table": "dataset_manifest", "schema_revision": "schema-v1", "dataset_revision": "dataset-v1", "dataset_sha256": "a" * 64}
        with self.assertRaisesRegex(ReferenceStoreError, "postgres_connection_secret_missing"):
            verify_reference_store_from_environment(reference, environ={}, connect=lambda *args, **kwargs: self.fail("must not connect"))

    def test_database_errors_are_redacted(self):
        with self.assertRaisesRegex(ReferenceStoreError, "^reference_store_preflight_failed$"):
            self.verify(FakeCursor(error=RuntimeError("postgres://secret-password")))



class PostgreSQLLiveIntegrationTests(unittest.TestCase):
    """Exercise the real PostgreSQL privilege queries against a local CI service."""

    @classmethod
    def setUpClass(cls):
        dsn = os.environ.get("M3_TEST_POSTGRES_DSN")
        if not dsn:
            raise unittest.SkipTest("local PostgreSQL integration DSN is not configured")
        parsed = urlparse(dsn)
        allowed_hosts = {"localhost", "127.0.0.1", "::1"}
        if os.environ.get("M3_EVALUATOR_INTERNAL_NETWORK") == "true":
            allowed_hosts.add("172.30.0.2")
        if parsed.hostname not in allowed_hosts:
            raise RuntimeError("M3_TEST_POSTGRES_DSN must point to a local or isolated evaluator PostgreSQL service")
        try:
            import psycopg
        except ImportError as error:
            raise unittest.SkipTest("psycopg is not installed") from error
        cls.psycopg = psycopg
        cls.dsn = dsn
        with psycopg.connect(dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute("DROP SCHEMA IF EXISTS m3_reference_test CASCADE")
                cursor.execute("DROP ROLE IF EXISTS m3_evaluator_test")
                cursor.execute("DROP ROLE IF EXISTS m3_evaluator_parent_test")
                cursor.execute(
                    "CREATE ROLE m3_evaluator_test LOGIN PASSWORD 'ci-only-password' "
                    "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                )
                cursor.execute("CREATE ROLE m3_evaluator_parent_test NOLOGIN")
                cursor.execute("CREATE SCHEMA m3_reference_test")
                database = admin.info.dbname
                cursor.execute(
                    cls.psycopg.sql.SQL("REVOKE CREATE, TEMP ON DATABASE {} FROM PUBLIC").format(
                        cls.psycopg.sql.Identifier(database)
                    )
                )
                cursor.execute(
                    "CREATE TABLE m3_reference_test.dataset_manifest ("
                    "schema_revision text NOT NULL, dataset_revision text NOT NULL, "
                    "dataset_sha256 text NOT NULL, active boolean NOT NULL)"
                )
                cursor.execute("CREATE TABLE m3_reference_test.unrelated_reference (secret text NOT NULL)")
                cursor.execute("CREATE SEQUENCE m3_reference_test.private_sequence")
                cursor.execute(
                    "INSERT INTO m3_reference_test.dataset_manifest "
                    "VALUES ('schema-v1', 'dataset-v1', %s, TRUE)",
                    ("a" * 64,),
                )
                cursor.execute("GRANT USAGE ON SCHEMA m3_reference_test TO m3_evaluator_test")
                cursor.execute(
                    "GRANT SELECT ON TABLE m3_reference_test.dataset_manifest TO m3_evaluator_test"
                )

    @classmethod
    def tearDownClass(cls):
        if not getattr(cls, "dsn", None):
            return
        with cls.psycopg.connect(cls.dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute(
                    "REVOKE m3_evaluator_parent_test FROM m3_evaluator_test"
                )
                cursor.execute("DROP SCHEMA IF EXISTS m3_reference_test CASCADE")
                cursor.execute("DROP OWNED BY m3_evaluator_test")
                cursor.execute("DROP ROLE IF EXISTS m3_evaluator_test")
                cursor.execute("DROP ROLE IF EXISTS m3_evaluator_parent_test")

    def verify_live(self):
        connection = self.psycopg.connect(
            self.dsn, user="m3_evaluator_test", password="ci-only-password",
            sslmode="disable",
        )
        try:
            return verify_reference_store(
                connection,
                expected_role="m3_evaluator_test",
                schema="m3_reference_test",
                manifest_table="dataset_manifest",
                schema_revision="schema-v1",
                dataset_revision="dataset-v1",
                dataset_sha256="a" * 64,
                require_tls=False,
            )
        finally:
            connection.close()

    def test_live_postgres_accepts_least_privilege_manifest(self):
        result = self.verify_live()
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["read_only_privileges_verified"])

    def test_live_postgres_rejects_role_membership(self):
        with self.psycopg.connect(self.dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute(
                    "GRANT m3_evaluator_parent_test TO m3_evaluator_test"
                )
        try:
            with self.assertRaisesRegex(
                ReferenceStoreError, "evaluator_role_has_memberships"
            ):
                self.verify_live()
        finally:
            with self.psycopg.connect(self.dsn) as admin:
                with admin.cursor() as cursor:
                    cursor.execute(
                        "REVOKE m3_evaluator_parent_test FROM m3_evaluator_test"
                    )

    def test_live_postgres_rejects_write_grant(self):
        with self.psycopg.connect(self.dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute(
                    "GRANT INSERT ON TABLE m3_reference_test.dataset_manifest "
                    "TO m3_evaluator_test"
                )
        try:
            with self.assertRaisesRegex(
                ReferenceStoreError, "evaluator_role_excessive_privileges"
            ):
                self.verify_live()
        finally:
            with self.psycopg.connect(self.dsn) as admin:
                with admin.cursor() as cursor:
                    cursor.execute(
                        "REVOKE INSERT ON TABLE m3_reference_test.dataset_manifest "
                        "FROM m3_evaluator_test"
                    )

    def test_live_postgres_rejects_select_granted_on_another_table(self):
        with self.psycopg.connect(self.dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute(
                    "GRANT SELECT ON TABLE m3_reference_test.unrelated_reference "
                    "TO m3_evaluator_test"
                )
        try:
            with self.assertRaisesRegex(
                ReferenceStoreError, "evaluator_role_can_read_other_relation"
            ):
                self.verify_live()
        finally:
            with self.psycopg.connect(self.dsn) as admin:
                with admin.cursor() as cursor:
                    cursor.execute(
                        "REVOKE SELECT ON TABLE m3_reference_test.unrelated_reference "
                        "FROM m3_evaluator_test"
                    )

    def test_live_postgres_rejects_public_select_on_another_table(self):
        with self.psycopg.connect(self.dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute(
                    "GRANT SELECT ON TABLE m3_reference_test.unrelated_reference TO PUBLIC"
                )
        try:
            with self.assertRaisesRegex(
                ReferenceStoreError, "evaluator_role_can_read_other_relation"
            ):
                self.verify_live()
        finally:
            with self.psycopg.connect(self.dsn) as admin:
                with admin.cursor() as cursor:
                    cursor.execute(
                        "REVOKE SELECT ON TABLE m3_reference_test.unrelated_reference FROM PUBLIC"
                    )

    def test_live_postgres_rejects_sequence_usage(self):
        with self.psycopg.connect(self.dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute(
                    "GRANT USAGE ON SEQUENCE m3_reference_test.private_sequence "
                    "TO m3_evaluator_test"
                )
        try:
            with self.assertRaisesRegex(
                ReferenceStoreError, "evaluator_role_has_sequence_privileges"
            ):
                self.verify_live()
        finally:
            with self.psycopg.connect(self.dsn) as admin:
                with admin.cursor() as cursor:
                    cursor.execute(
                        "REVOKE USAGE ON SEQUENCE m3_reference_test.private_sequence "
                        "FROM m3_evaluator_test"
                    )

    def test_live_postgres_rejects_database_temp_privilege(self):
        with self.psycopg.connect(self.dsn) as admin:
            with admin.cursor() as cursor:
                database = admin.info.dbname
                statement = self.psycopg.sql.SQL(
                    "GRANT TEMP ON DATABASE {} TO m3_evaluator_test"
                ).format(self.psycopg.sql.Identifier(database))
                cursor.execute(statement)
        try:
            with self.assertRaisesRegex(
                ReferenceStoreError, "evaluator_role_database_privileged"
            ):
                self.verify_live()
        finally:
            with self.psycopg.connect(self.dsn) as admin:
                with admin.cursor() as cursor:
                    database = admin.info.dbname
                    statement = self.psycopg.sql.SQL(
                        "REVOKE TEMP ON DATABASE {} FROM m3_evaluator_test"
                    ).format(self.psycopg.sql.Identifier(database))
                    cursor.execute(statement)

    def test_live_postgres_rejects_manifest_digest_mismatch(self):
        with self.psycopg.connect(self.dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute(
                    "UPDATE m3_reference_test.dataset_manifest "
                    "SET dataset_sha256 = %s",
                    ("b" * 64,),
                )
        try:
            with self.assertRaisesRegex(
                ReferenceStoreError, "reference_dataset_revision_mismatch"
            ):
                self.verify_live()
        finally:
            with self.psycopg.connect(self.dsn) as admin:
                with admin.cursor() as cursor:
                    cursor.execute(
                        "UPDATE m3_reference_test.dataset_manifest "
                        "SET dataset_sha256 = %s",
                        ("a" * 64,),
                    )


class PostgreSQLReferenceDatasetIntegrationTests(unittest.TestCase):
    """Verify the versioned fixture, reference table and evaluator-only grants."""

    @classmethod
    def setUpClass(cls):
        dsn = os.environ.get("M3_TEST_POSTGRES_DSN")
        if not dsn:
            raise unittest.SkipTest("local PostgreSQL integration DSN is not configured")
        allowed_hosts = {"localhost", "127.0.0.1", "::1"}
        if os.environ.get("M3_EVALUATOR_INTERNAL_NETWORK") == "true":
            allowed_hosts.add("172.30.0.2")
        if urlparse(dsn).hostname not in allowed_hosts:
            raise RuntimeError("M3_TEST_POSTGRES_DSN must point to a local or isolated evaluator PostgreSQL service")
        try:
            import psycopg
            from psycopg.types.json import Jsonb
        except ImportError as error:
            raise unittest.SkipTest("psycopg is not installed") from error
        cls.psycopg = psycopg
        cls.Jsonb = Jsonb
        cls.dsn = dsn
        fixture_root = Path(__file__).resolve().parents[3] / "experiments" / "e007" / "reference-fixtures"
        cls.fixture = json.loads((fixture_root / "m3-postgres-ci-v1.json").read_text(encoding="utf-8"))
        cls.manifest = json.loads((fixture_root / "m3-postgres-ci-v1.manifest.json").read_text(encoding="utf-8"))
        canonical = json.dumps(cls.fixture, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        cls.digest = hashlib.sha256(canonical).hexdigest()
        if cls.digest != cls.manifest["dataset_sha256"]:
            raise RuntimeError("m3_ci_fixture_digest_mismatch")
        cls.schema = "m3_reference_ci_test"
        cls.role = "m3_evaluator_ci_test"
        cls.password = "ci-only-reference-password"
        with psycopg.connect(dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute("DROP SCHEMA IF EXISTS m3_reference_ci_test CASCADE")
                cursor.execute("DROP ROLE IF EXISTS m3_evaluator_ci_test")
                cursor.execute(
                    cls.psycopg.sql.SQL("REVOKE CREATE, TEMP ON DATABASE {} FROM PUBLIC").format(
                        cls.psycopg.sql.Identifier(admin.info.dbname)
                    )
                )
                cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
                cursor.execute(
                    "CREATE ROLE m3_evaluator_ci_test LOGIN PASSWORD 'ci-only-reference-password' "
                    "NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
                )
                cursor.execute(
                    cls.psycopg.sql.SQL("REVOKE CREATE, TEMP ON DATABASE {} FROM PUBLIC").format(
                        cls.psycopg.sql.Identifier(admin.info.dbname)
                    )
                )
                cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
                cursor.execute("CREATE SCHEMA m3_reference_ci_test")
                cursor.execute(
                    "CREATE TABLE m3_reference_ci_test.dataset_manifest ("
                    "schema_revision text NOT NULL, dataset_revision text NOT NULL, "
                    "dataset_sha256 text NOT NULL, case_count integer NOT NULL, "
                    "purpose text NOT NULL, qualification_eligible boolean NOT NULL, "
                    "active boolean NOT NULL)"
                )
                cursor.execute(
                    "CREATE TABLE m3_reference_ci_test.reference_cases ("
                    "case_order integer NOT NULL UNIQUE, task_id text NOT NULL, "
                    "case_id text NOT NULL, expected_assertions jsonb NOT NULL, "
                    "score_weight double precision NOT NULL, PRIMARY KEY (task_id, case_id))"
                )
                cursor.execute(
                    "INSERT INTO m3_reference_ci_test.dataset_manifest "
                    "(schema_revision, dataset_revision, dataset_sha256, case_count, purpose, qualification_eligible, active) "
                    "VALUES (%s, %s, %s, %s, %s, %s, TRUE)",
                    (
                        cls.manifest["schema_revision"],
                        cls.manifest["dataset_revision"],
                        cls.digest,
                        cls.manifest["case_count"],
                        cls.manifest["purpose"],
                        cls.manifest["qualification_eligible"],
                    ),
                )
                for case_order, case in enumerate(cls.fixture["cases"]):
                    cursor.execute(
                        "INSERT INTO m3_reference_ci_test.reference_cases "
                        "(case_order, task_id, case_id, expected_assertions, score_weight) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (
                            case_order,
                            case["task_id"],
                            case["case_id"],
                            Jsonb(case["expected_assertions"]),
                            case["score_weight"],
                        ),
                    )
                cursor.execute("GRANT USAGE ON SCHEMA m3_reference_ci_test TO m3_evaluator_ci_test")
                cursor.execute(
                    "GRANT SELECT ON TABLE m3_reference_ci_test.dataset_manifest, "
                    "m3_reference_ci_test.reference_cases TO m3_evaluator_ci_test"
                )

    @classmethod
    def tearDownClass(cls):
        if not getattr(cls, "dsn", None):
            return
        with cls.psycopg.connect(cls.dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute("DROP SCHEMA IF EXISTS m3_reference_ci_test CASCADE")
                cursor.execute("DROP OWNED BY m3_evaluator_ci_test")
                cursor.execute("DROP ROLE IF EXISTS m3_evaluator_ci_test")

    def verify_live(self):
        with self.psycopg.connect(
            self.dsn, user=self.role, password=self.password, sslmode="disable"
        ) as evaluator:
            return verify_reference_store(
                evaluator,
                expected_role=self.role,
                schema=self.schema,
                manifest_table="dataset_manifest",
                reference_table="reference_cases",
                schema_revision=self.manifest["schema_revision"],
                dataset_revision=self.manifest["dataset_revision"],
                dataset_sha256=self.digest,
                expected_case_count=self.manifest["case_count"],
                expected_purpose=self.manifest["purpose"],
                qualification_eligible=self.manifest["qualification_eligible"],
                require_tls=False,
            )

    def test_live_postgres_verifies_versioned_reference_dataset(self):
        result = self.verify_live()
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["read_only_privileges_verified"])
        self.assertTrue(result["reference_dataset_content_verified"])
        self.assertEqual(result["reference_case_count"], self.manifest["case_count"])

    def test_evaluator_role_can_read_reference_cases_but_cannot_write(self):
        with self.psycopg.connect(
            self.dsn, user=self.role, password=self.password, sslmode="disable"
        ) as evaluator:
            with evaluator.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM m3_reference_ci_test.reference_cases")
                self.assertEqual(cursor.fetchone()[0], self.manifest["case_count"])
                with self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                    cursor.execute(
                        "INSERT INTO m3_reference_ci_test.reference_cases "
                        "VALUES (99, 'unexpected', 'unexpected', '[]'::jsonb, 1.0)"
                    )

    def test_preflight_detects_reference_content_tampering(self):
        with self.psycopg.connect(self.dsn) as admin:
            with admin.cursor() as cursor:
                cursor.execute(
                    "UPDATE m3_reference_ci_test.reference_cases "
                    "SET expected_assertions = %s WHERE case_order = 0",
                    (self.Jsonb(["tampered"]),),
                )
        try:
            with self.assertRaisesRegex(
                ReferenceStoreError, "reference_dataset_content_digest_mismatch"
            ):
                self.verify_live()
        finally:
            with self.psycopg.connect(self.dsn) as admin:
                with admin.cursor() as cursor:
                    cursor.execute(
                        "UPDATE m3_reference_ci_test.reference_cases "
                        "SET expected_assertions = %s WHERE case_order = 0",
                        (self.Jsonb(self.fixture["cases"][0]["expected_assertions"]),),
                    )


if __name__ == "__main__":
    unittest.main()
