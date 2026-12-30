from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import run_m3_evaluator_container as broker

from scripts import m3_evaluator_container_entrypoint as entrypoint


class EvaluatorEntrypointDiagnosticTests(unittest.TestCase):
    def test_runtime_error_keeps_stable_code_in_failure_attestation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output_dir = root / "public-output"
            private_log_dir = root / "private-logs"
            private_evidence_dir = root / "private-evidence"
            output_dir.mkdir()
            private_log_dir.mkdir()
            private_evidence_dir.mkdir()

            with patch.object(
                entrypoint,
                "_require_container_boundary",
                side_effect=RuntimeError("postgres_reference_fixture_invalid"),
            ):
                result = entrypoint.main([
                    "--mode", "hidden-oracle-preflight",
                    "--output-dir", str(output_dir),
                    "--private-log-dir", str(private_log_dir),
                    "--private-evidence-output-dir", str(private_evidence_dir),
                ])

            self.assertEqual(result, 2)
            failure = json.loads((output_dir / "failure.json").read_text(encoding="utf-8"))
            self.assertEqual(failure["error_code"], "postgres_reference_fixture_invalid")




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
