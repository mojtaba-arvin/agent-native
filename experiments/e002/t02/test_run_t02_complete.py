#!/usr/bin/env python3
"""Hermetic tests for automatic single-command T02 host execution."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

IMAGE = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:" + "a" * 64
SOURCE_SHA = "b" * 40
WRAPPER_SOURCE = Path(__file__).with_name("run-t02-complete.sh")


class T02CompleteCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.home.mkdir(mode=0o700)
        self.bundle = self.base / "bundle"
        self.bundle.mkdir(mode=0o700)
        self.fakebin = self.base / "bin"
        self.fakebin.mkdir(mode=0o700)
        fake_curl = self.fakebin / "curl"
        image_lock_doc = {
            "source_sha": SOURCE_SHA,
            "image_ref": IMAGE,
            "platform": "linux/amd64",
            "provenance": "GitHub artifact attestation",
            "sbom_sha256": "0" * 63 + "1",
        }
        image_lock_bytes = json.dumps(image_lock_doc, separators=(",", ":")).encode() + b"\n"
        self.expected_lock_sha = hashlib.sha256(image_lock_bytes).hexdigest()
        release_list = json.dumps([{
            "tag_name": f"t02-image-{SOURCE_SHA}",
            "target_commitish": SOURCE_SHA,
            "draft": False,
            "prerelease": False,
            "published_at": "2026-12-26T00:00:00Z",
        }], separators=(",", ":"))
        release_meta = json.dumps({
            "tag_name": f"t02-image-{SOURCE_SHA}",
            "target_commitish": SOURCE_SHA,
            "draft": False,
            "prerelease": False,
            "body": f"Image lock SHA-256: {self.expected_lock_sha}.",
            "assets": [
                {"name": "t02-image-lock.json"},
                {"name": "t02-image-lock.json.sha256"},
                {"name": "t02-sbom.spdx.json"},
            ],
        }, separators=(",", ":"))
        fake_curl.write_text(f"""#!/usr/bin/env bash
case "$*" in
  *"/releases?per_page=100"*)
    cat <<'JSON'
{release_list}
JSON
    ;;
  *"/releases/tags/t02-image-"*)
    cat <<'JSON'
{release_meta}
JSON
    ;;
  *"/releases/tags/t02-cohort-claim-"*)
    printf '404'
    ;;
  *)
    exit 22
    ;;
esac
""", encoding="utf-8")
        fake_curl.chmod(0o755)
        self.script = self.bundle / "run-t02-complete.sh"
        self.script.write_text(WRAPPER_SOURCE.read_text(encoding="utf-8"), encoding="utf-8")
        self.script.chmod(0o755)
        self.state = self.home / ".local/state/agent-native/t02/20261215T120000Z-012345abcdef"
        self.sentinel = self.base / "measured-started"
        self.preflight_sentinel = self.base / "preflight-started"
        self.expected_token = "test-token-that-must-not-be-printed"
        self.preflight = self.bundle / "run-t02-local-preflight.sh"
        self.measured = self.bundle / "run-t02-measured.sh"
        self.preflight.write_text(
            r"""#!/usr/bin/env bash
set -euo pipefail
state="$HOME/.local/state/agent-native/t02/20261215T120000Z-012345abcdef"
printf started > "$PREFLIGHT_SENTINEL"
mkdir -m 700 -p "$state"
printf '{"status":"frozen","image_ref":"%s","source_sha":"%s"}\n' "$EXPECTED_IMAGE_REF" "$EXPECTED_SOURCE_SHA" > "$state/preregistration.json"
chmod 600 "$state/preregistration.json"
sha="$(sha256sum "$state/preregistration.json" | awk '{print $1}')"
printf '%s  preregistration.json\n' "$sha" > "$state/preregistration.sha256"
chmod 600 "$state/preregistration.sha256"
python3 - "$state/image-lock.json" "$EXPECTED_SOURCE_SHA" "$EXPECTED_IMAGE_REF" <<'PY'
import json,sys
doc={"source_sha":sys.argv[2],"image_ref":sys.argv[3],"platform":"linux/amd64","provenance":"GitHub artifact attestation","sbom_sha256":"0"*63+"1"}
with open(sys.argv[1],"w",encoding="utf-8") as stream:
    json.dump(doc,stream,separators=(",",":"))
    stream.write("\n")
PY
printf '{"source_sha":"%s"}\n' "$EXPECTED_SOURCE_SHA" > "$state/image-source.json"
chmod 600 "$state/image-lock.json" "$state/image-source.json"
if [[ "${PREFLIGHT_MODE:-success}" != "missing-receipt" ]]; then
  printf '{"schema_version":1,"task":"T02-preflight","status":"verified","preregistration_sha256":"%s","source_sha":"%s","image_ref":"%s"}\n' "$sha" "$EXPECTED_SOURCE_SHA" "$EXPECTED_IMAGE_REF" > "$state/preflight-publication-receipt.json"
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
            "PATH": f"{self.fakebin}:{os.environ['PATH']}",
            "EXPECTED_SOURCE_SHA": SOURCE_SHA,
            "T02_EXPECTED_SOURCE_SHA": SOURCE_SHA,
            "GH_TOKEN": self.expected_token,
            "EXPECTED_TOKEN": self.expected_token,
            "EXPECTED_IMAGE_REF": IMAGE,
            "EXPECTED_STATE": str(self.state),
            "MEASURED_SENTINEL": str(self.sentinel),
            "PREFLIGHT_SENTINEL": str(self.preflight_sentinel),
        })

    def tearDown(self):
        self.temp.cleanup()

    def run_command(self, extra=None):
        env = self.env.copy()
        if extra:
            env.update(extra)
        return subprocess.run(
            ["bash", str(self.script)],
            cwd=self.base,
            env=env,
            input="",
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    def _create_existing_state(
        self,
        run_id: str = "20261218T105702Z-545ca2d4ab23",
        source_sha: str = SOURCE_SHA,
    ) -> tuple[Path, str]:
        state = self.home / ".local/state/agent-native/t02" / run_id
        state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        state.parent.chmod(0o700)
        state.mkdir(mode=0o700)
        prereg = json.dumps({"status": "frozen", "image_ref": IMAGE, "source_sha": source_sha}, separators=(",", ":")) + "\n"
        (state / "preregistration.json").write_text(prereg, encoding="utf-8")
        (state / "preregistration.json").chmod(0o600)
        digest = hashlib.sha256(prereg.encode()).hexdigest()
        (state / "preregistration.sha256").write_text(f"{digest}  preregistration.json\n", encoding="ascii")
        (state / "preregistration.sha256").chmod(0o600)
        (state / "preflight-publication-receipt.json").write_text(
            json.dumps({"status": "verified", "preregistration_sha256": digest, "source_sha": source_sha, "image_ref": IMAGE}) + "\n",
            encoding="utf-8",
        )
        (state / "preflight-publication-receipt.json").chmod(0o600)
        return state, digest

    def test_legacy_host_network_state_is_not_reused_and_fresh_preflight_runs(self):
        legacy_state, _ = self._create_existing_state()
        result = self.run_command({"EXPECTED_STATE": str(self.state)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("No compatible protected bridge-network T02 state exists", result.stdout)
        self.assertTrue(self.preflight_sentinel.exists())
        self.assertTrue(self.sentinel.exists())
        self.assertTrue((legacy_state / "preregistration.json").is_file())

    def test_multiple_legacy_states_are_ignored_without_selecting_the_newest(self):
        older, _ = self._create_existing_state()
        newer, _ = self._create_existing_state("20261218T110000Z-abcdef012345")
        result = self.run_command({"EXPECTED_STATE": str(self.state)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("No compatible protected bridge-network T02 state exists", result.stdout)
        self.assertTrue(self.preflight_sentinel.exists())
        self.assertTrue(self.sentinel.exists())
        self.assertTrue((older / "preregistration.json").is_file())
        self.assertTrue((newer / "preregistration.json").is_file())

    def test_consumed_preregistration_is_not_reused_and_fresh_preflight_runs(self):
        consumed_state, _ = self._create_existing_state()
        claim_dir = consumed_state / "cohort-claim"
        claim_dir.mkdir(mode=0o700)
        (claim_dir / "claim.json").write_text(
            json.dumps({"schema_version": 1, "status": "failed"}) + "\n",
            encoding="utf-8",
        )
        (claim_dir / "claim.json").chmod(0o600)
        result = self.run_command()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("No compatible protected bridge-network T02 state exists", result.stdout)
        self.assertTrue(self.preflight_sentinel.exists())
        self.assertTrue(self.sentinel.exists())
        self.assertTrue((claim_dir / "claim.json").is_file())

    def test_stale_source_state_is_not_reused_and_fresh_preflight_runs(self):
        stale_state, _ = self._create_existing_state(source_sha="d" * 40)
        result = self.run_command()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("No compatible protected bridge-network T02 state exists", result.stdout)
        self.assertTrue(self.preflight_sentinel.exists())
        self.assertTrue(self.sentinel.exists())
        self.assertTrue((stale_state / "preregistration.json").is_file())

    def test_explicit_consumed_state_fails_closed(self):
        consumed_state, _ = self._create_existing_state()
        claim_dir = consumed_state / "cohort-claim"
        claim_dir.mkdir(mode=0o700)
        (claim_dir / "claim.json").write_text('{"schema_version":1,"status":"failed"}\n', encoding="utf-8")
        (claim_dir / "claim.json").chmod(0o600)
        result = self.run_command({"T02_RUNTIME_STATE_DIR": str(consumed_state)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already been consumed", result.stdout + result.stderr)
        self.assertFalse(self.preflight_sentinel.exists())
        self.assertFalse(self.sentinel.exists())

    def test_no_second_approval_prompt_or_interactive_terminal_is_required(self):
        result = self.run_command()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("RUN-T02:", result.stdout)
        self.assertNotIn("Approval:", result.stdout)
        self.assertTrue(self.sentinel.exists())

    def test_preflight_failure_never_dispatches(self):
        result = self.run_command({"PREFLIGHT_MODE": "fail"})
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.sentinel.exists())

    def test_missing_receipt_never_dispatches(self):
        result = self.run_command({"PREFLIGHT_MODE": "missing-receipt"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("preflight-publication-receipt.json", result.stdout + result.stderr)
        self.assertFalse(self.sentinel.exists())

    def test_reported_digest_mismatch_never_dispatches(self):
        result = self.run_command({"PREFLIGHT_MODE": "bad-digest"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match the protected file", result.stdout + result.stderr)
        self.assertFalse(self.sentinel.exists())


if __name__ == "__main__":
    unittest.main()
