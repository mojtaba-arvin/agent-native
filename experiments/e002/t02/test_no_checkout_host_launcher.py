#!/usr/bin/env python3
"""Static contract tests for the standalone T02 host launcher."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).parent
LAUNCHER = (ROOT / "run-t02-local-preflight.sh").read_text(encoding="utf-8")
WORKFLOW = (ROOT.parents[3] / ".github/workflows/t02-image.yml").read_text(encoding="utf-8")


class StandaloneLauncherTests(unittest.TestCase):
    def test_launcher_has_no_repository_checkout_dependency(self):
        self.assertIn('SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"', LAUNCHER)
        self.assertNotRegex(LAUNCHER, re.compile(r"\bgit\s+(?:clone|checkout|pull|worktree)\b"))
        self.assertNotIn("$PWD/experiments/", LAUNCHER)
        self.assertIn('"$SCRIPT_DIR/probe-t02-host.sh"', LAUNCHER)
        self.assertIn('"$SCRIPT_DIR/publish-preflight-evidence.py"', LAUNCHER)
        self.assertIn('${TMPDIR:-/tmp}/t02-host-preflight-', LAUNCHER)

    def test_release_contains_complete_checksum_verified_payload(self):
        step = WORKFLOW.split("Package standalone controlled-host launcher bundle", 1)[1]
        for name in (
            "run-t02-local-preflight.sh",
            "probe-t02-host.sh",
            "publish-preflight-evidence.py",
        ):
            self.assertIn(name, step)
        self.assertIn("sha256sum", step)
        self.assertIn("t02-host-launcher-$SOURCE_SHA", step)
        self.assertIn("gh release upload", step)
        self.assertIn("gh release create", step)


if __name__ == "__main__":
    unittest.main()
