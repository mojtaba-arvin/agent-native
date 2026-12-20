import io
import json
import tarfile
import unittest

from adapt_t02_evidence import (
    IMAGE_REF,
    PREREG_SHA,
    SOURCE_SHA,
    canonical_json_bytes,
    compare_payload_objects,
    extract_archive,
    reject_private_fields,
    sha256,
    verify_checksums,
    verify_runner_contract,
    validate_bootstrap_preregistration,
    validate_startup_measurement,
)


def canonical(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


class T02EvidenceAdapterUnitTests(unittest.TestCase):
    def test_canonical_json_bytes_matches_runner_hash_contract(self):
        value = {"z": [1, 2], "a": {"b": "é"}}
        expected = (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8")
        self.assertEqual(canonical_json_bytes(value), expected)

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

    def test_runner_and_workload_are_bound_to_preregistered_source(self):
        workload = b'{"spec_id":"registered-workload"}\\n'
        runner = (
            b"preregistration_workload_spec_hash_mismatch "
            b"preregistration_schedule_hash_mismatch "
            b"preregistration_fixture_hash_mismatch"
        )
        result = verify_runner_contract(runner, workload, {"workload_spec_sha256": sha256(workload)})
        self.assertEqual(result["status"], "verified_by_pinned_runner_source")
        self.assertEqual(result["workload_spec_sha256"], sha256(workload))
        with self.assertRaisesRegex(ValueError, "lacks frozen input-digest checks"):
            verify_runner_contract(b"no prereg checks", workload, {"workload_spec_sha256": sha256(workload)})

    def test_payload_projection_must_match_original_candidate_artifact(self):
        rust = {
            "source_sha": "d84302138b1ac4fce2d971d2ea8a673d2432605e",
            "toolchain_image": "rust:1.100.0-bookworm@sha256:" + "a" * 64,
            "artifact_scope": "complete_linux_amd64_deployable_payload",
            "component_size_bytes": 100,
            "runtime_dependency_size_bytes": 20,
            "payload_size_bytes": 120,
            "payload_sha256": "b" * 64,
            "payload_files": [{"path": "/bin/rust", "size_bytes": 100, "sha256": "c" * 64}],
        }
        go = {
            "source_sha": "1a9a41af5e55ba960329ed9cd5635024bf1f23b7",
            "toolchain_image": "golang:1.23.12-bookworm@sha256:" + "d" * 64,
            "artifact_scope": "complete_linux_amd64_deployable_payload",
            "component_size_bytes": 80,
            "runtime_dependency_size_bytes": 0,
            "payload_size_bytes": 80,
            "payload_sha256": "e" * 64,
            "payload_files": [{"path": "/bin/go", "size_bytes": 80, "sha256": "f" * 64}],
        }
        source = {
            "schema_version": 1,
            "source_sha": SOURCE_SHA,
            "image_ref": IMAGE_REF,
            "platform": "linux/amd64",
            "measurement": "T02 complete candidate-attributable Linux amd64 deployable payload",
            "image_size_bytes_informational_only": 1,
            "boundary": {"included": "candidate files", "rule": "same rule", "shared_excluded_components": ["postgres"]},
            "candidates": {"Rust/Tokio + Hyper": rust, "Go/net/http": go},
        }
        projection = json.loads(json.dumps(source))
        compare_payload_objects(source, projection)
        projection["candidates"]["Go/net/http"]["payload_size_bytes"] += 1
        with self.assertRaisesRegex(ValueError, "projection differs from source artifact"):
            compare_payload_objects(source, projection)

    def test_pinned_runner_contract_attests_pair_input_digest_checks(self):
        runner_source = (
            b"preregistration_workload_spec_hash_mismatch "
            b"preregistration_schedule_hash_mismatch "
            b"preregistration_fixture_hash_mismatch"
        )
        workload_spec = b'{"spec_id":"agent-native.v0.1.rust-go.control-plane"}'
        prereg = {"workload_spec_sha256": sha256(workload_spec)}
        attestation = verify_runner_contract(runner_source, workload_spec, prereg)
        self.assertEqual(attestation["status"], "verified_by_pinned_runner_source")
        self.assertTrue(attestation["pair_input_hashes_checked_before_execution"])
        self.assertTrue(attestation["published_input_file_hashes_verified_by_archive_manifest"])
        with self.assertRaisesRegex(ValueError, "lacks frozen input-digest checks"):
            verify_runner_contract(b"no prereg checks", workload_spec, prereg)
        with self.assertRaisesRegex(ValueError, "workload specification SHA-256"):
            verify_runner_contract(runner_source, b"tampered", prereg)

    def test_legacy_preregistration_remains_readable_without_bootstrap_seed(self):
        self.assertIsNone(validate_bootstrap_preregistration({"schema_version": 1}))

    def test_boolean_preregistration_schema_version_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unsupported preregistration schema version"):
            validate_bootstrap_preregistration({"schema_version": True})

    def test_schema_v2_requires_distinct_preregistered_bootstrap_seed(self):
        prereg = {
            "schema_version": 2,
            "randomization_seed": "00000000000000000000000000000001",
            "bootstrap_seed": 42,
            "bootstrap_resamples": 10000,
        }
        self.assertEqual(validate_bootstrap_preregistration(prereg), 42)
        for invalid in (True, -1, 2**64, "42"):
            broken = dict(prereg, bootstrap_seed=invalid)
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "unsigned_64_bit_bootstrap_seed"):
                    validate_bootstrap_preregistration(broken)
        with self.assertRaisesRegex(ValueError, "distinct_from_randomization_seed"):
            validate_bootstrap_preregistration(dict(prereg, bootstrap_seed=1))
        with self.assertRaisesRegex(ValueError, "bootstrap_resamples_must_equal_10000"):
            validate_bootstrap_preregistration(dict(prereg, bootstrap_resamples=9999))

    def test_startup_measurement_requires_monotonic_start_and_readiness(self):
        run = {
            "startup_ms": 125.0,
            "startup_measurement": {
                "clock": "CLOCK_MONOTONIC",
                "start_monotonic_ns": 1_000_000,
                "ready_monotonic_ns": 126_000_000,
                "ready_probe": "GET /health returned a successful response",
            },
        }
        self.assertEqual(validate_startup_measurement(run), 125.0)
        invalid = dict(run, startup_ms=124.0)
        with self.assertRaisesRegex(ValueError, "does_not_match_monotonic_timestamps"):
            validate_startup_measurement(invalid)
        invalid = {
            "startup_ms": 125.0,
            "startup_measurement": dict(run["startup_measurement"], clock="wall-clock"),
        }
        with self.assertRaisesRegex(ValueError, "monotonic_clock_attestation_missing"):
            validate_startup_measurement(invalid)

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
