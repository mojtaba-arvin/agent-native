from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent
REFERENCE_ROOT = ROOT / "reference-apps"


class ReferenceAppsContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.versions = json.loads((REFERENCE_ROOT / "versions.json").read_text())
        cls.schema = (REFERENCE_ROOT / "schema" / "001_reference_contract.sql").read_text()
        cls.readme = (REFERENCE_ROOT / "README.md").read_text()

    def test_candidate_versions_are_explicit_and_source_backed(self) -> None:
        self.assertEqual(self.versions["schema_version"], 1)
        self.assertEqual(self.versions["evidence_date"], "2026-12-23")
        self.assertEqual(
            set(self.versions["candidates"]),
            {"django", "fastapi", "rails", "nestjs", "aspnet-core"},
        )
        self.assertEqual(self.versions["database"]["engine"], "PostgreSQL")
        self.assertEqual(self.versions["database"]["version"], "16.4")
        for candidate, record in self.versions["candidates"].items():
            with self.subTest(candidate=candidate):
                self.assertIn(record["status"], {"planned", "source_ready", "smoke_passed"})
                for component in ("runtime", "framework"):
                    pin = record[component]
                    self.assertTrue(pin["name"].strip())
                    self.assertTrue(pin["version"].strip())
                    self.assertTrue(pin["source"].startswith("https://"))
        serialized = json.dumps(self.versions).lower()
        for forbidden in ("postgres://", "postgresql://", "bearer ", "password=", "token="):
            self.assertNotIn(forbidden, serialized)

    def test_schema_has_tenant_scoped_idempotency_and_durable_outbox(self) -> None:
        for table in (
            "e012_schema_migrations",
            "e012_items",
            "e012_idempotency",
            "e012_jobs",
            "e012_outbox_events",
        ):
            with self.subTest(table=table):
                self.assertIn(f"CREATE TABLE IF NOT EXISTS {table} (", self.schema)
        self.assertIn("PRIMARY KEY (tenant_id, scope, idempotency_key)", self.schema)
        self.assertIn("UNIQUE (tenant_id, scope, idempotency_key)", self.schema)
        self.assertIn("REFERENCES e012_items (tenant_id, id)", self.schema)
        self.assertIn("REFERENCES e012_jobs (id)", self.schema)
        self.assertIn("UNIQUE (job_id, event_type)", self.schema)
        self.assertIn("INSERT INTO e012_schema_migrations", self.schema)
        self.assertIn("VALUES ('001_reference_contract')", self.schema)
        self.assertTrue(self.schema.lstrip().startswith("BEGIN;"))
        self.assertTrue(self.schema.rstrip().endswith("COMMIT;"))

    def test_contract_documents_limits_of_job_admission_evidence(self) -> None:
        self.assertIn("same PostgreSQL schema", self.readme)
        self.assertIn("same PostgreSQL transaction", self.readme)
        self.assertIn("no worker execution", self.readme.lower())
        self.assertIn("no production queue claim", self.readme.lower())
        self.assertIn("Issue #15", self.readme)

    def test_staged_candidates_are_not_claimed_as_executed(self) -> None:
        self.assertEqual(self.versions["candidates"]["django"]["status"], "source_ready")
        self.assertEqual(self.versions["candidates"]["rails"]["status"], "source_ready")
        self.assertEqual(self.versions["candidates"]["nestjs"]["status"], "source_ready")
        self.assertEqual(self.versions["candidates"]["fastapi"]["status"], "source_ready")
        self.assertEqual(self.versions["candidates"]["aspnet-core"]["status"], "planned")
        for candidate in self.versions["candidates"].values():
            self.assertNotEqual(candidate["status"], "smoke_passed")
        self.assertIn("FastAPI and ASP.NET Core remain", self.readme)
        self.assertIn("not considered complete", self.readme)


if __name__ == "__main__":
    unittest.main()
