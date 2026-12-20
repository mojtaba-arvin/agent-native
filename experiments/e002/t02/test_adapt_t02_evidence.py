import io
import json
import tarfile
import unittest

from adapt_t02_evidence import (
    IMAGE_REF,
    PREREG_SHA,
    SOURCE_SHA,
    extract_archive,
    reject_private_fields,
    sha256,
    verify_checksums,
)


def canonical(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


class T02EvidenceAdapterUnitTests(unittest.TestCase):
    def test_extract_archive_reads_only_expected_run_prefix(self):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w:gz") as archive:
            data = b"{}\n"
            info = tarfile.TarInfo("T02/run-1/attempt.json")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        path = self._write_temp(raw.getvalue())
        self.assertEqual(extract_archive(path, "run-1"), {"attempt.json": b"{}\n"})

    def test_extract_archive_rejects_path_traversal(self):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w:gz") as archive:
            data = b"bad"
            info = tarfile.TarInfo("T02/run-1/../escape")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        path = self._write_temp(raw.getvalue())
        with self.assertRaisesRegex(ValueError, "outside expected run prefix|unsafe"):
            extract_archive(path, "run-1")

    def test_extract_archive_rejects_symlink_members(self):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w:gz") as archive:
            info = tarfile.TarInfo("T02/run-1/link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            archive.addfile(info)
        path = self._write_temp(raw.getvalue())
        with self.assertRaisesRegex(ValueError, "non-regular"):
            extract_archive(path, "run-1")

    def test_manifest_and_checksums_are_verified(self):
        payload = b"immutable evidence"
        manifest = {
            "schema_version": 1,
            "task": "T02-preflight",
            "run_id": "run-1",
            "source_sha": SOURCE_SHA,
            "image_ref": IMAGE_REF,
            "preregistration_sha256": PREREG_SHA,
            "files": {"payload.json": sha256(payload)},
        }
        manifest_bytes = canonical(manifest)
        checksums = (
            f"{sha256(payload)}  payload.json\n"
            f"{sha256(manifest_bytes)}  evidence-manifest.json\n"
        ).encode("ascii")
        files = {
            "payload.json": payload,
            "evidence-manifest.json": manifest_bytes,
            "checksums.sha256": checksums,
        }
        receipt = {"run_id": "run-1", "evidence_manifest_sha256": sha256(manifest_bytes)}
        result = verify_checksums(files, receipt, "T02-preflight")
        self.assertEqual(result["files"]["payload.json"], sha256(payload))

    def test_manifest_rejects_extra_archive_members(self):
        payload = b"immutable evidence"
        manifest = {
            "schema_version": 1,
            "task": "T02-preflight",
            "run_id": "run-1",
            "source_sha": SOURCE_SHA,
            "image_ref": IMAGE_REF,
            "preregistration_sha256": PREREG_SHA,
            "files": {"payload.json": sha256(payload)},
        }
        manifest_bytes = canonical(manifest)
        checksums = (
            f"{sha256(payload)}  payload.json\n"
            f"{sha256(manifest_bytes)}  evidence-manifest.json\n"
        ).encode("ascii")
        files = {
            "payload.json": payload,
            "extra.json": b"not allow-listed",
            "evidence-manifest.json": manifest_bytes,
            "checksums.sha256": checksums,
        }
        receipt = {"run_id": "run-1", "evidence_manifest_sha256": sha256(manifest_bytes)}
        with self.assertRaisesRegex(ValueError, "archive allow-list mismatch"):
            verify_checksums(files, receipt, "T02-preflight")

    def test_public_evidence_rejects_private_host_identity_fields(self):
        with self.assertRaisesRegex(ValueError, "private host identity"):
            reject_private_fields({"host_fingerprint_sha256": "a" * 64})

    @staticmethod
    def _write_temp(data):
        import tempfile
        from pathlib import Path
        handle = tempfile.NamedTemporaryFile(delete=False, suffix=".tar.gz")
        handle.write(data)
        handle.close()
        return Path(handle.name)


if __name__ == "__main__":
    unittest.main()
