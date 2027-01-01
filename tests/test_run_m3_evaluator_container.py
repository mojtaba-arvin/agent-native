from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import run_m3_evaluator_container as broker

from scripts.m3_error_redaction import safe_error_code


class EvaluatorErrorRedactionTests(unittest.TestCase):
    def test_runtime_error_keeps_stable_code_in_failure_attestation(self):
        error = RuntimeError("postgres_reference_fixture_invalid")
        self.assertEqual(safe_error_code(error), "postgres_reference_fixture_invalid")

    def test_runtime_error_does_not_expose_unstructured_private_diagnostics(self):
        error = RuntimeError("password=private-value")
        self.assertEqual(safe_error_code(error), "RuntimeError")

    def test_known_boundary_errors_keep_their_stable_codes(self):
        class StableBoundaryError(RuntimeError):
            pass

        self.assertEqual(
            safe_error_code(
                StableBoundaryError("m3_evaluator_boundary_invalid"),
                (StableBoundaryError,),
            ),
            "m3_evaluator_boundary_invalid",
        )


class HiddenOracleTargetBindingTests(unittest.TestCase):
    def test_hidden_preflight_target_issue_comes_from_workflow_environment(self):
        attestation = {"target_issue_number": "564"}
        self.assertTrue(
            broker._hidden_oracle_target_issue_matches(
                attestation, {"M3_TARGET_ISSUE_NUMBER": "564"}
            )
        )
        self.assertFalse(
            broker._hidden_oracle_target_issue_matches(
                attestation, {"M3_TARGET_ISSUE_NUMBER": "1192"}
            )
        )
        self.assertFalse(
            broker._hidden_oracle_target_issue_matches(attestation, {})
        )
        self.assertFalse(
            broker._hidden_oracle_target_issue_matches(
                {"target_issue_number": "not-an-issue"},
                {"M3_TARGET_ISSUE_NUMBER": "564"},
            )
        )


class FakeResponse:
    def __init__(self, payload: bytes, url: str):
        self.payload = payload
        self.url = url
        self.offset = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def geturl(self):
        return self.url

    def read(self, size: int = -1):
        if self.offset >= len(self.payload):
            return b""
        if size < 0:
            size = len(self.payload) - self.offset
        chunk = self.payload[self.offset:self.offset + size]
        self.offset += len(chunk)
        return chunk


class QualificationSourceDownloadTests(unittest.TestCase):
    def _fixture(self, root: Path, payload: bytes, url: str = "https://archive.ics.uci.edu/static/public/352/online+retail.zip"):
        manifest_dir = root / "experiments" / "e007" / "reference-fixtures"
        manifest_dir.mkdir(parents=True)
        manifest = {
            "qualification_eligible": True,
            "download_url": url,
            "source_archive_sha256": hashlib.sha256(payload).hexdigest(),
            "expected_dataset_sha256": "f" * 64,
            "dataset_revision": "m3-uci-online-retail-qualification-v1",
        }
        (manifest_dir / "m3-qualification-source.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )
        return manifest

    def test_downloads_only_pinned_uci_archive_and_copies_manifest_read_only(self):
        payload = b"public UCI archive fixture"
        url = "https://archive.ics.uci.edu/static/public/352/online+retail.zip"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = self._fixture(root, payload, url)
            download_dir = root / "download"
            download_dir.mkdir()
            with patch.object(broker, "ROOT", root), patch.object(
                broker, "urlopen", return_value=FakeResponse(payload, url)
            ):
                archive, manifest_copy, loaded = broker._download_qualification_source(download_dir)
            self.assertEqual(archive.read_bytes(), payload)
            self.assertEqual(json.loads(manifest_copy.read_text(encoding="utf-8")), manifest)
            self.assertEqual(loaded["expected_dataset_sha256"], "f" * 64)
            self.assertEqual(archive.stat().st_mode & 0o777, 0o400)
            self.assertEqual(manifest_copy.stat().st_mode & 0o777, 0o400)

    def test_rejects_non_uci_source_host_before_download(self):
        payload = b"archive"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._fixture(root, payload, "https://example.com/online-retail.zip")
            with patch.object(broker, "ROOT", root), patch.object(broker, "urlopen") as download:
                with self.assertRaisesRegex(broker.BrokerError, "qualification_source_provenance_invalid"):
                    broker._download_qualification_source(root / "download")
                download.assert_not_called()

    def test_rejects_archive_digest_mismatch(self):
        payload = b"archive"
        url = "https://archive.ics.uci.edu/static/public/352/online+retail.zip"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = self._fixture(root, payload, url)
            manifest["source_archive_sha256"] = "0" * 64
            (root / "experiments/e007/reference-fixtures/m3-qualification-source.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )
            download_dir = root / "download"
            download_dir.mkdir()
            with patch.object(broker, "ROOT", root), patch.object(
                broker, "urlopen", return_value=FakeResponse(payload, url)
            ):
                with self.assertRaisesRegex(broker.BrokerError, "qualification_source_archive_digest_mismatch"):
                    broker._download_qualification_source(download_dir)


if __name__ == "__main__":
    unittest.main()
