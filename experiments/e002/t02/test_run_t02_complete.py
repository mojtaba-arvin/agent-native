#!/usr/bin/env python3
"""Hermetic tests for the gated end-to-end T02 host command."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

IMAGE = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "a" * 64
WRAPPER_SOURCE = Path(__file__).with_name("run-t02-complete.sh")


class T02CompleteCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.home.mkdir(mode=0o700)
        self.bundle = self.base / "bundle"
        self.bundle.mkdir(mode=0o700)
        self.script = self.bundle / "run-t02-complete.sh"
        self.script.write_text(WRAPPER_SOURCE.read_text(encoding="utf-8"), encoding="utf-8")
        self.script.chmod(0o755)
        self.state = self.home / ".local/state/agent-native/t02/20261215T120000Z-012345abcdef"
        self.sentinel = self.base / "measured-started"
        self.expected_token = "test-token-that-must-not-be-printed"
        self.preflight = self.bundle / "run-t02-local-preflight.sh"
        self.measured = self.bundle / "run-t02-measured.sh"
        self.preflight.write_text(
            r"""#!/usr/bin/env bash
set -euo pipefail
state="$HOME/.local/state/agent-native/t02/20261215T120000Z-012345abcdef"
mkdir -m 700 -p "$state"
printf '{"status":"frozen","image_ref":"%s"}\n' "$EXPECTED_IMAGE_REF" > "$state/preregistration.json"
chmod 600 "$state/preregistration.json"
sha="$(sha256sum "$state/preregistration.json" | awk '{print $1}')"
printf '%s  preregistration.json\n' "$sha" > "$state/preregistration.sha256"
chmod 600 "$state/preregistration.sha256"
if [[ "${PREFLIGHT_MODE:-success}" != "missing-receipt" ]]; then
  printf '{"status":"verified","preregistration_sha256":"%s"}\n' "$sha" > "$state/preflight-publication-receipt.json"
  chmod 600 "$state/preflight-publication-receipt.json"
fi
if [[ "${PREFLIGHT_MODE:-success}" == "bad-digest" ]]; then
  printf 'PREREGISTRATION_SHA256=%064d\n' 1
else
  printf 'PREREGISTRATION_SHA256=%s\n' "$sha"
fi
printf 'export T02_RUNTIME_STATE_DIR=%q\n' "$state"
if [[ "${PREFLIGHT_MODE:-success}" == "fail" ]]; then exit 9; fi
""",
            encoding="utf-8",
        )
        self.preflight.chmod(0o755)
        self.measured.write_text(
            r"""#!/usr/bin/env bash
set -euo pipefail
[[ "$T02_RUNTIME_STATE_DIR" == "$EXPECTED_STATE" ]]
[[ "$GH_TOKEN" == "$EXPECTED_TOKEN" ]]
printf 'started\n' > "$MEASURED_SENTINEL"
""",
            encoding="utf-8",
        )
        self.measured.chmod(0o755)
        self.env = os.environ.copy()
        self.env.update({
            "HOME": str(self.home),
            "GH_TOKEN": self.expected_token,
            "EXPECTED_TOKEN": self.expected_token,
            "EXPECTED_IMAGE_REF": IMAGE,
            "EXPECTED_STATE": str(self.state),
            "MEASURED_SENTINEL": str(self.sentinel),
        })

    def tearDown(self):
        self.temp.cleanup()

    def run_command(self, approval, extra=None):
        env = self.env.copy()
        if extra:
            env.update(extra)
        return subprocess.run(
            ["bash", str(self.script)],
            input=approval,
            cwd=self.base,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    def test_runs_preflight_then_dispatches_only_after_exact_sha_approval(self):
        state_bytes = json.dumps({"status": "frozen", "image_ref": IMAGE}, separators=(",", ":")) + "\n"
        prereg_sha = hashlib.sha256(state_bytes.encode()).hexdigest()
        result = self.run_command(f"RUN-T02:{prereg_sha}\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.sentinel.exists())
        self.assertIn("Exact preregistration approved", result.stdout)
        self.assertIn(prereg_sha, result.stdout)
        self.assertNotIn(self.expected_token, result.stdout + result.stderr)

    def test_wrong_approval_retains_state_and_never_dispatches(self):
        result = self.run_command("NO\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("approval did not match", result.stderr)
        self.assertTrue((self.state / "preregistration.json").is_file())
        self.assertFalse(self.sentinel.exists())

    def test_preflight_failure_never_dispatches(self):
        result = self.run_command("", {"PREFLIGHT_MODE": "fail"})
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.sentinel.exists())

    def test_missing_receipt_never_dispatches(self):
        result = self.run_command("RUN-T02:unused\n", {"PREFLIGHT_MODE": "missing-receipt"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("preflight-publication-receipt.json", result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_reported_digest_mismatch_never_dispatches(self):
        result = self.run_command("RUN-T02:unused\n", {"PREFLIGHT_MODE": "bad-digest"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match the protected file", result.stderr)
        self.assertFalse(self.sentinel.exists())


if __name__ == "__main__":
    unittest.main()
