import json
import os
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from lifecycle_evidence import build_manifest, record


class LifecycleEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary_directory.name)
        self.environment = patch.dict(os.environ, {
            "E002_LIFECYCLE_EVIDENCE_DIR": str(self.directory),
            "E002_SOURCE_SHA": "a" * 40,
            "GITHUB_RUN_ID": "12345",
            "GITHUB_WORKFLOW": "Agent Native CI",
        })
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        self.temporary_directory.cleanup()

    def test_record_writes_source_pinned_jsonl_and_redacts_secrets(self):
        record(
            "python.fixture_test",
            "public",
            "16.4",
            "durable_commit",
            {
                "job_id": "job-fixture-1",
                "lease_token": 7,
                "password": "must-not-appear",
            },
        )
        artifact = self.directory / "python-python_fixture_test.jsonl"
        item = json.loads(artifact.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(item["source_sha"], "a" * 40)
        self.assertEqual(item["run_id"], "12345")
        self.assertEqual(item["stage"], "durable_commit")
        self.assertEqual(item["details"]["password"], "[REDACTED]")
        self.assertEqual(item["details"]["lease_token"], 7)
        self.assertNotIn("must-not-appear", artifact.read_text(encoding="utf-8"))

    def test_manifest_pins_run_source_and_artifact_digests(self):
        record("rust.fixture_test", "e002_test", "16.4", "rollback", {
            "job_id": "job-fixture-2",
            "fixture_ids": ["item-fixture-1"],
        })
        record("python.fixture_test", "public", "16.4", "retry", {
            "event_id": "event-fixture-1",
        })
        args = Namespace(
            directory=str(self.directory),
            source_sha="a" * 40,
            run_id="12345",
            workflow="Agent Native CI",
            event_name="pull_request",
            test_command="cargo test; python -m unittest",
            require_test=["rust.fixture_test", "python.fixture_test"],
        )
        manifest = build_manifest(args)
        self.assertEqual(manifest["source_sha"], "a" * 40)
        self.assertEqual(manifest["run_id"], "12345")
        self.assertEqual(manifest["record_count"], 2)
        self.assertEqual(set(manifest["test_names"]), set(args.require_test))
        self.assertIn("job-fixture-2", manifest["fixture_ids"])
        self.assertIn("item-fixture-1", manifest["fixture_ids"])
        self.assertEqual(len(manifest["artifacts"]), 2)
        self.assertTrue(all(len(item["sha256"]) == 64 for item in manifest["artifacts"]))
        self.assertTrue((self.directory / "manifest.json").is_file())

    def test_manifest_rejects_source_sha_mismatch(self):
        record("rust.fixture_test", "e002_test", "16.4", "rollback", {})
        args = Namespace(
            directory=str(self.directory),
            source_sha="b" * 40,
            run_id="12345",
            workflow="Agent Native CI",
            event_name="pull_request",
            test_command="cargo test",
            require_test=["rust.fixture_test"],
        )
        with self.assertRaisesRegex(ValueError, "source SHA mismatch"):
            build_manifest(args)


if __name__ == "__main__":
    unittest.main()
