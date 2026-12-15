import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import importlib.util
MODULE_PATH = Path(__file__).parent / "publish-preflight-evidence.py"
SPEC = importlib.util.spec_from_file_location("publish_preflight_evidence", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
ALLOWED, safe_bundle = MODULE.ALLOWED, MODULE.safe_bundle


SOURCE = "c29572fc6e9588feed6fb6085d39a548a88e5938"
IMAGE = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "a" * 64


class EvidencePublisherTests(unittest.TestCase):
    def make_bundle(self, root):
        (root / "host-probe").mkdir()
        (root / "image-source.json").write_text(json.dumps({
            "source_sha": SOURCE, "image_ref": IMAGE, "platform": "linux/amd64"
        }))
        (root / "host-probe" / "host-probe.json").write_text(json.dumps({
            "schema_version": 1, "source_sha": SOURCE, "image_ref": IMAGE,
            "token_hmac_key_sha256": "b" * 64, "status": "pass"
        }))
        prereg = root / "preregistration.json"
        prereg.write_text(json.dumps({
            "schema_version": 1, "status": "frozen", "source_sha": SOURCE,
            "image_ref": IMAGE, "token_hmac_key_sha256": "b" * 64,
            "selection_authorized": False
        }))
        sha = hashlib.sha256(prereg.read_bytes()).hexdigest()
        (root / "preregistration.sha256").write_text(sha + "  preregistration.json\n")
        return sha

    def test_exact_allowlist_builds_manifested_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            archive = Path(temp) / "bundle.tar.gz"
            manifest = safe_bundle(root, SOURCE, IMAGE, prereg_sha, "run-1", archive)
            self.assertEqual(set(manifest["files"]), ALLOWED)
            self.assertTrue(archive.is_file())

    def test_rejects_unexpected_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            (root / "pg-credentials.env").write_text("T02_RUST_DSN=postgresql://secret\n")
            with self.assertRaisesRegex(ValueError, "non-allow-listed"):
                safe_bundle(root, SOURCE, IMAGE, prereg_sha, "run-2", Path(temp) / "x.tar.gz")

    def test_rejects_credential_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            prereg_sha = self.make_bundle(root)
            (root / "host-probe" / "host-probe.json").write_text(json.dumps({
                "source_sha": SOURCE, "image_ref": IMAGE, "database_password": "nope"
            }))
            with self.assertRaisesRegex(ValueError, "disallowed evidence field"):
                safe_bundle(root, SOURCE, IMAGE, prereg_sha, "run-3", Path(temp) / "x.tar.gz")

    def test_rejects_changed_preregistration_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            root.mkdir()
            self.make_bundle(root)
            with self.assertRaisesRegex(ValueError, "preregistration SHA-256 changed"):
                safe_bundle(root, SOURCE, IMAGE, "0" * 64, "run-4", Path(temp) / "x.tar.gz")


if __name__ == "__main__":
    unittest.main()
