#!/usr/bin/env python3
"""Hermetic tests for the self-discovering T02 measured launcher."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SOURCE = "c29572fc6e9588feed6fb6085d39a548a88e5938"
IMAGE = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "a" * 64
TOKEN_KEY = "b" * 64
WRAPPER_SOURCE = Path(__file__).with_name("run-t02-measured.sh")


def write_file(path, data, mode=0o600):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if isinstance(data, (dict, list)):
        data = json.dumps(data, sort_keys=True) + "\n"
    path.write_text(data, encoding="utf-8")
    path.chmod(mode)


def make_state(home, run_id="20261215T120000Z-012345abcdef", rust_dsn=None, go_dsn=None):
    root = home / ".local/state/agent-native/t02"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    state = root / run_id
    state.mkdir(mode=0o700)
    (state / "host-probe").mkdir(mode=0o700)
    (state / "host-probe/loadgen-calibration").mkdir(mode=0o700)

    host_fingerprint = b"synthetic-host-fingerprint\n"
    (state / "host-fingerprint.txt").write_bytes(host_fingerprint)
    (state / "host-fingerprint.txt").chmod(0o600)
    fingerprint_sha = hashlib.sha256(host_fingerprint).hexdigest()

    probe = {
        "source_sha": SOURCE,
        "image_ref": IMAGE,
        "token_hmac_key_sha256": TOKEN_KEY,
    }
    probe_bytes = (json.dumps(probe, sort_keys=True) + "\n").encode()
    (state / "host-probe/host-probe.json").write_bytes(probe_bytes)
    (state / "host-probe/host-probe.json").chmod(0o600)
    probe_sha = hashlib.sha256(probe_bytes).hexdigest()

    prereg = {
        "status": "frozen",
        "source_sha": SOURCE,
        "image_ref": IMAGE,
        "host_probe_sha256": probe_sha,
        "host_fingerprint_sha256": fingerprint_sha,
        "token_hmac_key_sha256": TOKEN_KEY,
    }
    prereg_bytes = (json.dumps(prereg, sort_keys=True) + "\n").encode()
    prereg_sha = hashlib.sha256(prereg_bytes).hexdigest()
    (state / "preregistration.json").write_bytes(prereg_bytes)
    (state / "preregistration.json").chmod(0o600)
    write_file(state / "preregistration.sha256", f"{prereg_sha}  preregistration.json\n")

    lock = {
        "source_sha": SOURCE,
        "image_ref": IMAGE,
        "platform": "linux/amd64",
        "provenance": "GitHub artifact attestation",
        "sbom_sha256": "c" * 64,
    }
    write_file(state / "image-lock.json", lock)
    write_file(state / "image-source.json", {"source_sha": SOURCE, "image_ref": IMAGE})

    receipt = {
        "schema_version": 1,
        "task": "T02-preflight",
        "status": "verified",
        "source_sha": SOURCE,
        "image_ref": IMAGE,
        "preregistration_sha256": prereg_sha,
        "asset_sha256": "d" * 64,
        "asset_size": 1024,
        "receipt_sha256": "e" * 64,
        "release_url": "https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-preflight-test",
        "asset_url": "https://github.com/mojtaba-arvin/agent-native/releases/download/t02-preflight-test/evidence.tar.gz",
        "receipt_url": "https://github.com/mojtaba-arvin/agent-native/releases/download/t02-preflight-test/receipt.json",
    }
    write_file(state / "preflight-publication-receipt.json", receipt)

    for name in (
        "host-fingerprint.sha256",
        "cgroup-candidate-rust.txt",
        "cgroup-candidate-go.txt",
        "cgroup-postgres-rust.txt",
        "cgroup-postgres-go.txt",
        "postgres-storage-profile.txt",
    ):
        write_file(state / name, "synthetic evidence\n")
    write_file(state / "host-probe/loadgen-calibration/calibration.json", {"status": "pass"})
    rust_dsn = rust_dsn or "postgresql://rust:private-one@127.0.0.1:5433/agent_native"
    go_dsn = go_dsn or "postgresql://go:private-two@127.0.0.1:5434/agent_native"
    write_file(
        state / "pg-credentials.env",
        f"export T02_RUST_DSN='{rust_dsn}'\nexport T02_GO_DSN='{go_dsn}'\n",
    )
    write_file(
        state / "postgres-containers.env",
        "export PG_RUST=t02-rust\nexport PG_GO=t02-go\nexport VOL_RUST=t02-rust-data\nexport VOL_GO=t02-go-data\n",
    )
    return state


class T02MeasuredLauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.home.mkdir(mode=0o700)
        self.launcher = self.base / "bundle"
        self.launcher.mkdir(mode=0o700)
        shutil.copy2(WRAPPER_SOURCE, self.launcher / "run-t02-measured.sh")
        stub = self.launcher / "run-t02-external.sh"
        stub.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "[[ -n \"${T02_RUST_DSN:-}\" && -n \"${T02_GO_DSN:-}\" ]]\n"
            "[[ \"${T02_RUST_DSN}\" != \"${T02_GO_DSN}\" ]]\n"
            "[[ \"${T02_HOST_PROBE_DIR}\" == \"${T02_RUNTIME_STATE_DIR}\" ]]\n"
            "[[ \"${T02_PREREGISTRATION}\" == \"${T02_RUNTIME_STATE_DIR}/preregistration.json\" ]]\n"
            "[[ \"$1\" == \"$EXPECTED_IMAGE_REF\" ]]\n"
            "printf 'invoked\\n' > \"$RUNNER_SENTINEL\"\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        self.sentinel = self.base / "runner-invoked"
        self.env = os.environ.copy()
        self.env.update({
            "HOME": str(self.home),
            "RUNNER_SENTINEL": str(self.sentinel),
            "EXPECTED_IMAGE_REF": IMAGE,
        })
        self.script = self.launcher / "run-t02-measured.sh"

    def tearDown(self):
        self.temp.cleanup()

    def run_wrapper(self, extra=None):
        env = self.env.copy()
        if extra:
            env.update(extra)
        return subprocess.run(
            ["bash", str(self.script)],
            cwd=self.base,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_auto_discovers_one_verified_state_without_printing_credentials(self):
        state = make_state(self.home)
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.sentinel.exists())
        self.assertIn(state.name, result.stdout)
        self.assertNotIn("private-one", result.stdout + result.stderr)
        self.assertNotIn("private-two", result.stdout + result.stderr)
        self.assertNotIn("T02_RUST_DSN", self.env)

    def test_missing_state_fails_before_dispatch(self):
        result = self.run_wrapper()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Run the preflight command first", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_multiple_states_fail_closed(self):
        make_state(self.home, "20261215T120000Z-012345abcdef")
        make_state(self.home, "20261215T120100Z-abcdef012345")
        result = self.run_wrapper()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Multiple verified T02 preflight states", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_explicit_state_disambiguates_multiple_valid_states(self):
        state = make_state(self.home, "20261215T120000Z-012345abcdef")
        make_state(self.home, "20261215T120100Z-abcdef012345")
        result = self.run_wrapper({"T02_RUNTIME_STATE_DIR": str(state)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.sentinel.exists())

    def test_insecure_directory_permissions_fail_before_dispatch(self):
        state = make_state(self.home)
        state.chmod(0o755)
        result = self.run_wrapper({"T02_RUNTIME_STATE_DIR": str(state)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("permissions must be 0700", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_missing_publication_receipt_fails_before_dispatch(self):
        state = make_state(self.home)
        (state / "preflight-publication-receipt.json").unlink()
        result = self.run_wrapper({"T02_RUNTIME_STATE_DIR": str(state)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("preflight-publication-receipt.json", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_preregistration_checksum_mismatch_fails_before_dispatch(self):
        state = make_state(self.home)
        (state / "preregistration.json").write_text("{}\n", encoding="utf-8")
        (state / "preregistration.json").chmod(0o600)
        result = self.run_wrapper({"T02_RUNTIME_STATE_DIR": str(state)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SHA-256 verification failed", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_symlinked_private_file_fails_before_dispatch(self):
        state = make_state(self.home)
        target = state / "pg-credentials.env"
        real = state / "pg-credentials.real"
        target.rename(real)
        target.symlink_to(real)
        result = self.run_wrapper({"T02_RUNTIME_STATE_DIR": str(state)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("symlink file is not accepted", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_image_lock_mismatch_fails_before_dispatch(self):
        state = make_state(self.home)
        lock_path = state / "image-lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        lock["image_ref"] = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "f" * 64
        write_file(lock_path, lock)
        result = self.run_wrapper({"T02_RUNTIME_STATE_DIR": str(state)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("image-lock pins do not match", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_publication_receipt_must_bind_exact_preregistration(self):
        state = make_state(self.home)
        receipt_path = state / "preflight-publication-receipt.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt["preregistration_sha256"] = "f" * 64
        write_file(receipt_path, receipt)
        result = self.run_wrapper({"T02_RUNTIME_STATE_DIR": str(state)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not bind this frozen preregistration", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_host_probe_pin_mismatch_fails_before_dispatch(self):
        state = make_state(self.home)
        probe_path = state / "host-probe/host-probe.json"
        probe = json.loads(probe_path.read_text(encoding="utf-8"))
        probe["source_sha"] = "f" * 40
        write_file(probe_path, probe)
        result = self.run_wrapper({"T02_RUNTIME_STATE_DIR": str(state)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("host probe source/image pins do not match", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_consumed_preregistration_fails_before_dispatch(self):
        state = make_state(self.home)
        claim_dir = state / "cohort-claim"
        claim_dir.mkdir(mode=0o700)
        claim_file = claim_dir / "claim.json"
        claim_file.write_text('{"schema_version":1,"status":"failed"}\\n', encoding="utf-8")
        claim_file.chmod(0o600)
        result = self.run_wrapper({"T02_RUNTIME_STATE_DIR": str(state)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already been consumed", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_equal_database_dsns_fail_before_dispatch(self):
        same = "postgresql://same:secret@127.0.0.1:5433/agent_native"
        make_state(self.home, rust_dsn=same, go_dsn=same)
        result = self.run_wrapper()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be distinct", result.stderr)
        self.assertFalse(self.sentinel.exists())


if __name__ == "__main__":
    unittest.main()
