from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]


class T26AcceptanceContractTests(unittest.TestCase):
    """CI regression ensuring the trusted T26 acceptance contract executes."""

    def test_t26_acceptance_script_passes(self):
        result = subprocess.run(
            ["bash", "acceptance/T26.sh"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            msg=f"T26 acceptance failed.\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
