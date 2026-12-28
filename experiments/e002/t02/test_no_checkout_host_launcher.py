#!/usr/bin/env python3
"""Static contract tests for the standalone T02 host launcher."""
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import unittest

from compare_volume_mounts import compare_records, parse_mountinfo

ROOT = Path(__file__).parent
INSTALLER = (ROOT / "install-t02-host.sh").read_text(encoding="utf-8")
LAUNCHER = (ROOT / "run-t02-local-preflight.sh").read_text(encoding="utf-8")
PRELIGHT = LAUNCHER
PROBE = (ROOT / "probe-t02-host.sh").read_text(encoding="utf-8")
MEASURED = (ROOT / "run-t02-external.sh").read_text(encoding="utf-8")
MEASURED_WRAPPER = (ROOT / "run-t02-measured.sh").read_text(encoding="utf-8")
COMPLETE = (ROOT / "run-t02-complete.sh").read_text(encoding="utf-8")
MEASURED_PUBLISHER = (ROOT / "publish-measured-evidence.py").read_text(encoding="utf-8")
PUBLISHER = MEASURED_PUBLISHER
WORKFLOW = (ROOT.parents[2] / ".github/workflows/t02-host-launcher.yml").read_text(encoding="utf-8")


class StandaloneLauncherTests(unittest.TestCase):
    def test_launcher_has_no_repository_checkout_dependency(self):
        self.assertNotRegex(INSTALLER, re.compile(r"\bgit\s+(?:clone|checkout|pull|worktree)\b"))
        self.assertIn("curl -fsSL", INSTALLER)
        self.assertIn("sha256sum -c", INSTALLER)
        self.assertIn("run-t02-complete.sh", INSTALLER)
        self.assertIn("T02_EXPECTED_SOURCE_SHA", INSTALLER)
        self.assertIn("T02_EXPECTED_SOURCE_SHA", LAUNCHER)
        self.assertIn("T02_EXPECTED_SOURCE_SHA", COMPLETE)
        self.assertIn('SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"', LAUNCHER)
        self.assertNotRegex(LAUNCHER, re.compile(r"\bgit\s+(?:clone|checkout|pull|worktree)\b"))
        self.assertNotRegex(PROBE, re.compile(r"\bgit\s+(?:clone|checkout|pull|worktree)\b"))
        self.assertNotRegex(MEASURED, re.compile(r"\bgit\s+(?:clone|checkout|pull|worktree)\b"))
        self.assertNotRegex(MEASURED_WRAPPER, re.compile(r"\bgit\s+(?:clone|checkout|pull|worktree)\b"))
        self.assertNotRegex(COMPLETE, re.compile(r"\bgit\s+(?:clone|checkout|pull|worktree)\b"))
        self.assertNotIn("RUN-T02:", COMPLETE)
        self.assertIn("Starting the measured ten-pair cohort automatically", COMPLETE)
        self.assertIn("preregistration SHA-256 does not match the protected file", COMPLETE)
        self.assertIn("bash \"$SCRIPT_DIR/run-t02-local-preflight.sh\"", COMPLETE)
        self.assertIn("bash \"$SCRIPT_DIR/run-t02-measured.sh\"", COMPLETE)
        self.assertIn("preflight-publication-receipt.json", MEASURED_WRAPPER)
        self.assertIn("preregistration SHA-256 verification failed", MEASURED_WRAPPER)
        self.assertIn("Multiple verified T02 preflight states", MEASURED_WRAPPER)
        self.assertIn('SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"', MEASURED)
        self.assertIn('"$SCRIPT_DIR/publish-measured-evidence.py"', MEASURED)
        self.assertIn("--cleanup-host-state", MEASURED)
        self.assertIn("def cleanup_host_state", PUBLISHER)
        self.assertIn('["docker", "rm", "-f"', PUBLISHER)
        self.assertIn('["docker", "volume", "rm"', PUBLISHER)
        self.assertIn("shutil.rmtree(runtime_dir)", PUBLISHER)
        self.assertNotIn("run-t02-external.sh", PRELIGHT)
        self.assertNotIn("runner.py", PRELIGHT)
        self.assertNotIn("$PWD/experiments/", LAUNCHER)
        self.assertIn('"$SCRIPT_DIR/probe-t02-host.sh"', LAUNCHER)
        self.assertIn('"$SCRIPT_DIR/publish-preflight-evidence.py"', LAUNCHER)
        self.assertIn('${TMPDIR:-/tmp}/t02-host-preflight-', LAUNCHER)
        self.assertLess(LAUNCHER.index("trap cleanup EXIT"), LAUNCHER.index('mkdir -m 700 -p "$EVIDENCE_DIR"'))
        self.assertIn('rm -rf "$TMP_DIR"', LAUNCHER)
        self.assertIn("Recovery evidence retained", LAUNCHER)
        self.assertIn('install -m 600 "$TMP_DIR/t02-image-lock.json" "$RUNTIME_STATE_DIR/image-lock.json"', LAUNCHER)
        self.assertIn('install -m 600 "$PUBLISH_RECEIPT" "$RUNTIME_STATE_DIR/preflight-publication-receipt.json"', LAUNCHER)
        self.assertIn('chmod 700 "$STATE_ROOT"', LAUNCHER)

    def test_storage_comparison_uses_docker_mediated_mountinfo(self):
        self.assertIn('--mount "type=volume,source=$VOL_RUST,target=/probe,readonly"', PROBE)
        self.assertIn('--mount "type=volume,source=$VOL_GO,target=/probe,readonly"', PROBE)
        self.assertIn('open("/proc/self/mountinfo"', PROBE)
        self.assertIn('compare_volume_mounts.py', PROBE)
        self.assertNotIn("findmnt", PROBE)
        self.assertIn('failure-diagnostic.txt', PROBE)
        self.assertIn('command_template=%s', PROBE)
        self.assertIn('[REDACTED]', PROBE)

    def test_inaccessible_host_mountpoint_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "volume_mountpoint_missing_from_mountinfo"):
            parse_mountinfo("36 25 8:1 / / rw,relatime - ext4 /dev/sda1 rw")

    def test_equivalent_volumes_ignore_different_source_subpaths(self):
        rust = parse_mountinfo(
            "36 25 8:1 /volume-a/data /probe ro,relatime - ext4 /dev/sda1 rw"
        )
        go = parse_mountinfo(
            "37 25 8:1 /volume-b/data /probe ro,relatime - ext4 /dev/sda1 rw"
        )
        report = compare_records(rust, go)
        self.assertTrue(report["identity_match"])
        self.assertNotEqual(rust["root"], go["root"])

    def test_different_filesystem_identity_is_rejected(self):
        rust = parse_mountinfo(
            "36 25 8:1 /volume-a/data /probe ro,relatime - ext4 /dev/sda1 rw"
        )
        different_device = parse_mountinfo(
            "37 25 8:2 /volume-b/data /probe ro,relatime - ext4 /dev/sda2 rw"
        )
        self.assertFalse(compare_records(rust, different_device)["identity_match"])
        different_type = dict(different_device, major_minor="8:1", filesystem_type="xfs")
        self.assertFalse(compare_records(rust, different_type)["identity_match"])

    def test_mocked_git_is_never_invoked_and_no_worktree_is_created(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fakebin = root / "bin"
            fakebin.mkdir()
            sentinel = root / "git-was-called"
            git = fakebin / "git"
            git.write_text("#!/bin/sh\nprintf invoked > \"$GIT_SENTINEL\"\nexit 99\n", encoding="utf-8")
            git.chmod(0o755)
            uname = fakebin / "uname"
            uname.write_text("#!/bin/sh\nprintf \"Darwin\n\"\n", encoding="utf-8")
            uname.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = str(fakebin) + os.pathsep + os.defpath
            env["GIT_SENTINEL"] = str(sentinel)
            result = subprocess.run(["bash", str(ROOT / "run-t02-local-preflight.sh")], cwd=root, env=env, capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Linux amd64 required", result.stderr)
            self.assertFalse(sentinel.exists(), "launcher unexpectedly invoked git")
            self.assertFalse((root / ".git").exists())
            self.assertFalse((root / ".git-worktrees").exists())

    def test_release_contains_complete_checksum_verified_payload(self):
        step = WORKFLOW.split("Package and publish standalone launcher", 1)[1]
        for name in ("run-t02-local-preflight.sh", "probe-t02-host.sh", "compare_volume_mounts.py", "publish-preflight-evidence.py", "run-t02-external.sh", "run-t02-measured.sh", "run-t02-complete.sh", "publish-measured-evidence.py", "failure_assertions.py", "failure-assertions.json"):
            self.assertIn(name, step)
        self.assertIn("sha256sum", step)
        self.assertIn("t02-host-launcher-$SOURCE_SHA", step)
        self.assertIn("gh release upload", step)
        self.assertIn("gh release create", step)
        self.assertIn("t02-host-launcher-$SOURCE_SHA.tar.gz", step)
        self.assertIn('install -m 755 experiments/e002/t02/run-t02-external.sh', step)
        self.assertIn('install -m 755 experiments/e002/t02/run-t02-measured.sh', step)
        self.assertIn('install -m 755 experiments/e002/t02/run-t02-complete.sh', step)
        self.assertIn('install -m 644 experiments/e002/t02/publish-measured-evidence.py', step)
        self.assertIn('install -m 644 experiments/e002/t02/failure_assertions.py', step)
        self.assertIn('install -m 644 experiments/e002/t02/failure-assertions.json', step)
        self.assertIn('install -m 644 experiments/e002/t02/compare_volume_mounts.py', step)

    def test_publisher_and_cleanup_contract_suites(self):
        for name in ("test_publish_preflight_evidence.py", "test_publish_measured_evidence.py", "test_run_t02_measured.py", "test_run_t02_complete.py", "test_launcher_mock.py"):
            result = subprocess.run([sys.executable, str(ROOT / name)], capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
