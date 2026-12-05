"""Run the mocked-Docker contract test for the reusable GHCR launcher."""
from __future__ import annotations

import subprocess
from pathlib import Path
import unittest


class PhysicalAcceptanceLauncherTests(unittest.TestCase):
    def test_digest_pinned_ghcr_launcher_contract(self) -> None:
        script = Path(__file__).parent / "physical-acceptance" / "test-run-ghcr-acceptance.sh"
        result = subprocess.run(
            ["bash", str(script)],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("PASS: launcher authenticates via stdin", result.stdout)


if __name__ == "__main__":
    unittest.main()
