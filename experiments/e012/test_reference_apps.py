from __future__ import annotations

import json
import re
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
        cls.image_tags = json.loads((REFERENCE_ROOT / "image-tags.json").read_text())
        cls.compose = (REFERENCE_ROOT / "compose.yml").read_text()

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
        normalized_readme = " ".join(self.readme.split())
        self.assertIn("same PostgreSQL schema", normalized_readme)
        self.assertIn("same PostgreSQL transaction", normalized_readme)
        self.assertIn("no worker execution", normalized_readme.lower())
        self.assertIn("no production queue claim", normalized_readme.lower())
        self.assertIn("Issue #15", normalized_readme)

    def test_staged_candidates_are_not_claimed_as_executed(self) -> None:
        self.assertEqual(self.versions["candidates"]["django"]["status"], "source_ready")
        self.assertEqual(self.versions["candidates"]["rails"]["status"], "source_ready")
        self.assertEqual(self.versions["candidates"]["nestjs"]["status"], "source_ready")
        self.assertEqual(self.versions["candidates"]["fastapi"]["status"], "source_ready")
        self.assertEqual(self.versions["candidates"]["aspnet-core"]["status"], "source_ready")
        for candidate in self.versions["candidates"].values():
            self.assertNotEqual(candidate["status"], "smoke_passed")
        self.assertIn("All five are", self.readme)
        self.assertIn("not considered complete", self.readme)


    def test_image_tags_are_exact_and_platform_bound(self) -> None:
        self.assertEqual(self.image_tags["platform"], "linux/amd64")
        self.assertEqual(
            self.image_tags["images"],
            {
                "postgres": "postgres:16.4-bookworm",
                "python": "python:3.14.11-slim-bookworm",
                "ruby": "ruby:4.0.10-slim-bookworm",
                "node": "node:26.13.0-bookworm-slim",
                "dotnet-sdk": "mcr.microsoft.com/dotnet/sdk:10.0.405-noble",
                "dotnet-aspnet": "mcr.microsoft.com/dotnet/aspnet:10.0.16-noble",
            },
        )

    def test_aspnet_sdk_and_runtime_pins_are_distinct(self) -> None:
        aspnet = self.versions["candidates"]["aspnet-core"]
        self.assertEqual(aspnet["runtime"]["version"], "10.0.16")
        self.assertEqual(aspnet["framework"]["version"], "10.0.16")
        self.assertEqual(aspnet["sdk"]["version"], "10.0.405")
        self.assertIn("10.0.405", aspnet["sdk"]["source"])

    def test_candidate_dockerfiles_require_digest_resolved_base_images(self) -> None:
        for candidate in ("django", "fastapi", "rails", "nestjs"):
            dockerfile = (REFERENCE_ROOT / candidate / "Dockerfile").read_text()
            with self.subTest(candidate=candidate):
                self.assertIn("ARG BASE_IMAGE", dockerfile)
                self.assertIn("FROM --platform=linux/amd64 " + chr(36) + "{BASE_IMAGE}", dockerfile)
                self.assertNotRegex(dockerfile, r"(?m)^FROM (python|ruby|node):")
        dotnet_dockerfile = (REFERENCE_ROOT / "aspnet-core" / "Dockerfile").read_text()
        self.assertIn("ARG SDK_IMAGE", dotnet_dockerfile)
        self.assertIn("ARG RUNTIME_IMAGE", dotnet_dockerfile)
        self.assertIn("FROM --platform=linux/amd64 " + chr(36) + "{SDK_IMAGE}", dotnet_dockerfile)
        self.assertIn("FROM --platform=linux/amd64 " + chr(36) + "{RUNTIME_IMAGE}", dotnet_dockerfile)

    def test_migration_and_application_credentials_are_separated(self) -> None:
        self.assertIn("E012_MIGRATOR_PASSWORD", self.compose)
        self.assertIn("E012_DATABASE_DSN", self.compose)
        self.assertNotIn("E012_MIGRATOR_DSN", self.compose)
        migrate_start = self.compose.index("  migrate:")
        migrate_end = self.compose.index("\n  django:", migrate_start)
        migrate_block = self.compose[migrate_start:migrate_end]
        self.assertIn("E012_MIGRATOR_PASSWORD", migrate_block)
        self.assertIn("psql", migrate_block)
        self.assertIn("E012_MIGRATOR_PASSWORD@db:5432/e012", migrate_block)
        self.assertNotIn("E012_DATABASE_DSN", migrate_block)
        for candidate in ("django", "fastapi", "rails", "nestjs", "aspnet-core"):
            match = re.search(
                rf"(?ms)^  {re.escape(candidate)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)",
                self.compose,
            )
            with self.subTest(candidate=candidate):
                self.assertIsNotNone(match, f"missing Compose service {candidate}")
                block = match.group(1)
                self.assertIn("E012_DATABASE_DSN", block)
                self.assertNotIn("E012_MIGRATOR_PASSWORD", block)
                self.assertNotIn("E012_MIGRATOR_DSN", block)

    def test_database_role_bootstrap_reads_ephemeral_passwords(self) -> None:
        init_sql = (REFERENCE_ROOT / "postgres" / "init-db.sql").read_text()
        self.assertIn(r"\getenv migrator_password E012_MIGRATOR_PASSWORD", init_sql)
        self.assertIn(r"\getenv app_password E012_APP_PASSWORD", init_sql)
        self.assertIn("NOSUPERUSER NOCREATEDB NOCREATEROLE", init_sql)
        self.assertIn("GRANT SELECT, INSERT ON TABLES TO e012_app", init_sql)

    def test_clean_room_smoke_is_gated_on_committed_locks(self) -> None:
        repo_root = ROOT.parent.parent
        workflow = (repo_root / ".github" / "workflows" / "e012-reference-apps.yml").read_text()
        lock_gate = (repo_root / "scripts" / "e012" / "check_reference_lock_state.py").read_text()
        self.assertIn("needs.lock-generation.outputs.lock_ready == 'true'", workflow)
        self.assertIn("actions/upload-artifact@v4", workflow)
        self.assertIn('["git", "ls-files", "--error-unmatch"', lock_gate)
        self.assertIn('ready = "false"', lock_gate)


    def test_build_manifest_records_reproducibility_without_credentials(self) -> None:
        repo_root = ROOT.parent.parent
        manifest_script = (repo_root / "scripts" / "e012" / "create_candidate_manifest.py").read_text()
        workflow = (repo_root / ".github" / "workflows" / "e012-reference-apps.yml").read_text()
        for field in ("source_sha", "runtime", "framework", "dependency_lock", "schema_migrations", "image_lock_sha256", "images"):
            with self.subTest(field=field):
                self.assertIn('"' + field + '"', manifest_script)
        for forbidden in ("E012_DATABASE_DSN", "E012_MIGRATOR_DSN", "E012_TOKEN_TENANT_A", "password"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, manifest_script.lower())
        self.assertIn("create_candidate_manifest.py", workflow)
        self.assertIn("manifest.json", workflow)


    def test_optional_description_migration_is_additive(self) -> None:
        migration = (REFERENCE_ROOT / "schema" / "002_optional_description.sql").read_text()
        self.assertIn("ADD COLUMN IF NOT EXISTS description TEXT", migration)
        self.assertIn("002_optional_description", migration)
        self.assertIn("002_optional_description.sql", self.compose)
        self.assertIn("optional description", self.readme.lower())

    def test_dotnet_lock_and_images_are_in_the_clean_room_gate(self) -> None:
        repo_root = ROOT.parent.parent
        lock_gate = (repo_root / "scripts" / "e012" / "check_reference_lock_state.py").read_text()
        workflow = (repo_root / ".github" / "workflows" / "e012-reference-apps.yml").read_text()
        self.assertIn('ROOT / "aspnet-core/packages.lock.json"', lock_gate)
        self.assertIn('"dotnet-sdk"', lock_gate)
        self.assertIn("dotnet restore --use-lock-file", workflow)
        self.assertIn("aspnet-core", workflow)

    def test_workflow_dispatch_supports_gateway_correlation(self) -> None:
        workflow = (ROOT.parents[1] / ".github" / "workflows" / "e012-reference-apps.yml").read_text()
        self.assertIn("run-name: E-012 reference app matrix / ${{ inputs.gateway_request_id", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        for input_name in ("gateway_request_id", "source_issue_number", "actor_id", "actor_login"):
            self.assertRegex(workflow, rf"(?m)^\s+{input_name}:$")


if __name__ == "__main__":
    unittest.main()
