import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).with_name("cleanup-t02-host-state.py")
SPEC = importlib.util.spec_from_file_location("cleanup_t02_host_state", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

IMAGE = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "a" * 64
RUN_ID = "20261215T120000Z-abcdef123456"


class RuntimeCleanupTests(unittest.TestCase):
    def make_state(self, parent):
        root = Path(parent) / RUN_ID
        (root / "host-probe/loadgen-calibration").mkdir(parents=True)
        resources = {
            "PG_RUST": "t02-pg-rust-20261215T120000Z-abcdef123456",
            "PG_GO": "t02-pg-go-20261215T120000Z-abcdef123456",
            "VOL_RUST": "t02-pg-rust-20261215T120000Z-abcdef123456",
            "VOL_GO": "t02-pg-go-20261215T120000Z-abcdef123456",
        }
        fingerprint = (
            f"image_ref={IMAGE}\nsource_sha={'c' * 40}\n"
            f"postgres_rust_container={resources['PG_RUST']}\npostgres_go_container={resources['PG_GO']}\n"
            f"postgres_rust_volume={resources['VOL_RUST']}\npostgres_go_volume={resources['VOL_GO']}\n"
        ).encode()
        (root / "host-fingerprint.txt").write_bytes(fingerprint)
        fingerprint_sha = MODULE.hashlib.sha256(fingerprint).hexdigest()
        calibration_bytes = json.dumps({"status": "pass"}).encode()
        (root / "host-probe/loadgen-calibration/calibration.json").write_bytes(calibration_bytes)
        probe = {
            "status": "pass", "image_ref": IMAGE, "source_sha": "c" * 40,
            "host_fingerprint_sha256": fingerprint_sha, "token_hmac_key_sha256": "e" * 64,
            "candidate_benchmark_dispatched": False, "preregistration_frozen": False,
            "candidate_source_shas": {"rust": "1" * 40, "go": "2" * 40},
            "postgres": {"distinct_clusters": True, "equivalent_build_and_settings": True},
        }
        probe_bytes = json.dumps(probe).encode()
        (root / "host-probe/host-probe.json").write_bytes(probe_bytes)
        (root / "host-fingerprint.sha256").write_text(fingerprint_sha + "  host-fingerprint.txt" + chr(10))
        storage_profile = b"protected"
        (root / "postgres-storage-profile.txt").write_bytes(storage_profile)
        (root / "image-source.json").write_text(json.dumps({"source_sha": "c" * 40, "image_ref": IMAGE}))
        prereg = {
            "status": "frozen", "image_ref": IMAGE, "source_sha": "c" * 40,
            "host_probe_sha256": MODULE.hashlib.sha256(probe_bytes).hexdigest(),
            "host_fingerprint_sha256": fingerprint_sha, "token_hmac_key_sha256": "e" * 64,
            "candidate_source_shas": {"rust": "1" * 40, "go": "2" * 40},
            "postgres_storage_profile_sha256": MODULE.hashlib.sha256(storage_profile).hexdigest(),
            "load_generator_calibration_sha256": MODULE.hashlib.sha256(calibration_bytes).hexdigest(),
        }
        prereg_bytes = json.dumps(prereg).encode()
        (root / "preregistration.json").write_bytes(prereg_bytes)
        (root / "preregistration.sha256").write_text(MODULE.hashlib.sha256(prereg_bytes).hexdigest() + "  preregistration.json" + chr(10))
        (root / "postgres-containers.env").write_text("".join(f"{key}={value}" + chr(10) for key, value in resources.items()))
        files = MODULE.EXPECTED_FILES - {
            "host-probe/host-probe.json", "host-probe/loadgen-calibration/calibration.json",
            "preregistration.json", "preregistration.sha256", "host-fingerprint.txt",
            "host-fingerprint.sha256", "postgres-containers.env", "image-source.json",
            "postgres-storage-profile.txt",
        }
        for name in files:
            (root / name).write_text("protected", encoding="utf-8")
        (root / "pg-credentials.env").write_text("export T02_RUST_DSN=secret\\n")
        for path in root.rglob("*"):
            if path.is_file():
                path.chmod(0o600)
        (root / "host-probe").chmod(0o700)
        (root / "host-probe/loadgen-calibration").chmod(0o700)
        root.chmod(0o700)
        return root, resources

    def fake_docker(self, resources, wrong_image=False, wrong_volume=False):
        calls = []
        def run(args, **kwargs):
            calls.append(args)
            if args[1] == "inspect":
                container = args[-1]
                if args[2] == "--format":
                    template = args[3]
                    if template == "{{.Config.Image}}":
                        value = "ghcr.io/wrong/image@sha256:" + "b" * 64 if wrong_image else IMAGE
                    else:
                        value = "wrong-volume" if wrong_volume and container == resources["PG_RUST"] else resources["VOL_RUST"] if container == resources["PG_RUST"] else resources["VOL_GO"]
                    return subprocess.CompletedProcess(args, 0, value + "\n", "")
            return subprocess.CompletedProcess(args, 0, "", "")
        return calls, run

    def test_verified_cleanup_removes_exact_state_and_only_owned_resources(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            calls, fake_run = self.fake_docker(resources)
            with patch.object(MODULE.subprocess, "run", side_effect=fake_run):
                MODULE.cleanup(root, root / "preregistration.json", root, IMAGE)
            self.assertFalse(root.exists())
            self.assertEqual(calls[-2], ["docker", "rm", "-f", resources["PG_RUST"], resources["PG_GO"]])
            self.assertEqual(calls[-1], ["docker", "volume", "rm", resources["VOL_RUST"], resources["VOL_GO"]])

    def test_image_mismatch_preserves_state_and_removes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            calls, fake_run = self.fake_docker(resources, wrong_image=True)
            with patch.object(MODULE.subprocess, "run", side_effect=fake_run):
                with self.assertRaisesRegex(ValueError, "image_mismatch"):
                    MODULE.cleanup(root, root / "preregistration.json", root, IMAGE)
            self.assertTrue(root.exists())
            self.assertFalse(any(call[:3] == ["docker", "rm", "-f"] for call in calls))

    def test_unexpected_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root, resources = self.make_state(temp)
            (root / "operator-file.txt").write_text("retain")
            with self.assertRaisesRegex(ValueError, "allow_list_mismatch"):
                MODULE.cleanup(root, root / "preregistration.json", root, IMAGE)
            self.assertTrue(root.exists())


if __name__ == "__main__":
    unittest.main()
