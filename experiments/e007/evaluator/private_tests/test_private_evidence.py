from __future__ import annotations

import hashlib
import json
import tarfile
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from scripts.m3_hidden_oracle import (
    HiddenOracleError,
    build_private_manifest,
    generate_hidden_fixture,
    verify_private_evidence_file,
)
from scripts.m3_private_evidence import (
    ALLOWED_MEMBERS,
    PrivateEvidenceError,
    build_archive,
    decrypt_archive,
    encrypt_archive,
    key_identifier,
    load_private_key,
    read_archive,
    write_encrypted_file,
)


SERVICE_IMAGE = "amd64/postgres:16.16@sha256:" + "a" * 64
EVALUATOR_IMAGE = "ghcr.io/mojtaba-arvin/agent-native-m3-evaluator@sha256:" + "b" * 64
GENERATOR_SHA = "c" * 40
SEED = bytes(range(32))


def _archive_material():
    fixture, fixture_manifest, fixture_bytes, fixture_manifest_bytes = generate_hidden_fixture(
        seed=SEED,
        run_id="123456",
        run_attempt="1",
        service_image=SERVICE_IMAGE,
        generator_git_sha=GENERATOR_SHA,
    )
    raw_trace = (
        b'{"event":"fixture_generated","database_connected":false}\n'
        b'{"event":"postgres_custody_verified","database_connected":true}\n'
    )
    key = bytes(reversed(range(32)))
    private_manifest = build_private_manifest(
        seed=SEED,
        fixture_bytes=fixture_bytes,
        manifest=fixture_manifest,
        raw_trace_bytes=raw_trace,
        evaluator_image=EVALUATOR_IMAGE,
        gateway_request_id="gateway-test-request-123",
        gateway_source_issue_number="18000",
        target_issue_number="1192",
        private_evidence_key_id=key_identifier(key),
    )
    entries = {
        "private-evidence-manifest.json": json.dumps(private_manifest, sort_keys=True, separators=(",", ":")).encode() + b"\n",
        "seed.bin": SEED,
        "fixture.json": fixture_bytes,
        "fixture-manifest.json": fixture_manifest_bytes,
        "raw-trace.jsonl": raw_trace,
    }
    return key, entries, fixture


class PrivateEvidenceTests(unittest.TestCase):
    def test_round_trip_reproduces_seeded_fixture_without_public_plaintext(self) -> None:
        key, entries, fixture = _archive_material()
        archive = build_archive(entries)
        encrypted = encrypt_archive(archive, key, nonce=b"n" * 12)
        decrypted = decrypt_archive(encrypted, key)
        self.assertEqual(decrypted, entries)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-evidence.enc"
            path.write_bytes(encrypted)
            readback = verify_private_evidence_file(
                encrypted_path=str(path),
                key=key,
                expected_evaluator_image=EVALUATOR_IMAGE,
                expected_run_id="123456",
                expected_run_attempt="1",
                expected_generator_git_sha=GENERATOR_SHA,
            )
        self.assertTrue(readback["private_evidence_verified"])
        self.assertTrue(readback["seed_reproduction_verified"])
        self.assertTrue(readback["dataset_digest_verified"])
        self.assertFalse(readback["qualification_eligible"])
        self.assertFalse(readback["execution_allowed"])
        self.assertFalse(readback["model_or_cohort_dispatched"])
        self.assertTrue(readback["no_apply"])
        self.assertEqual(readback["case_count"], 9)
        self.assertEqual(len(fixture["cases"]), 9)
        self.assertNotIn("seed", readback)
        self.assertNotIn("fixture", readback)
        self.assertNotIn("expected_assertions", readback)

    def test_readback_rejects_a_different_workflow_run_identity(self) -> None:
        key, entries, _ = _archive_material()
        encrypted = encrypt_archive(build_archive(entries), key, nonce=b"r" * 12)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-evidence.enc"
            path.write_bytes(encrypted)
            with self.assertRaises(HiddenOracleError):
                verify_private_evidence_file(
                    encrypted_path=str(path),
                    key=key,
                    expected_evaluator_image=EVALUATOR_IMAGE,
                    expected_run_id="999999",
                    expected_run_attempt="1",
                    expected_generator_git_sha=GENERATOR_SHA,
                )

    def test_seed_is_deterministic_and_changes_dataset_digest(self) -> None:
        args = {
            "run_id": "123456",
            "run_attempt": "1",
            "service_image": SERVICE_IMAGE,
            "generator_git_sha": GENERATOR_SHA,
        }
        first = generate_hidden_fixture(seed=SEED, **args)
        second = generate_hidden_fixture(seed=SEED, **args)
        other = generate_hidden_fixture(seed=b"x" * 32, **args)
        self.assertEqual(first[2], second[2])
        self.assertEqual(first[3], second[3])
        self.assertNotEqual(first[1]["dataset_sha256"], other[1]["dataset_sha256"])
        self.assertFalse(first[0]["qualification_eligible"])
        self.assertTrue(all(case["expected_assertions"] for case in first[0]["cases"]))

    def test_tampering_and_wrong_key_are_rejected(self) -> None:
        key, entries, _ = _archive_material()
        encrypted = bytearray(encrypt_archive(build_archive(entries), key, nonce=b"z" * 12))
        encrypted[-1] ^= 0x01
        with self.assertRaises(PrivateEvidenceError):
            decrypt_archive(bytes(encrypted), key)
        with self.assertRaises(PrivateEvidenceError):
            decrypt_archive(bytes(encrypted), b"w" * 32)

    def test_key_file_must_have_private_image_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_path = Path(directory) / "key"
            key_path.write_bytes(b"k" * 32)
            key_path.chmod(0o400)
            with self.assertRaises(PrivateEvidenceError):
                load_private_key(key_path)
            key_path.chmod(0o444)
            self.assertEqual(load_private_key(key_path), b"k" * 32)

    def test_archive_rejects_unexpected_members_and_path_traversal(self) -> None:
        with self.assertRaises(PrivateEvidenceError):
            build_archive({"../../public.json": b"not allowed"})
        buffer = BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            member = tarfile.TarInfo("../seed.bin")
            member.size = 1
            archive.addfile(member, BytesIO(b"x"))
        with self.assertRaises(PrivateEvidenceError):
            read_archive(buffer.getvalue())

    def test_encrypted_file_metadata_is_content_addressed(self) -> None:
        key, entries, _ = _archive_material()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "private-evidence.enc"
            info = write_encrypted_file(build_archive(entries), key, output)
            self.assertEqual(info["sha256"], hashlib.sha256(output.read_bytes()).hexdigest())
            self.assertEqual(info["key_id"], key_identifier(key))
            self.assertEqual(info["size_bytes"], output.stat().st_size)


if __name__ == "__main__":
    unittest.main()
