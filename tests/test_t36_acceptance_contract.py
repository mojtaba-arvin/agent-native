from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


class T36AcceptanceContractTests(unittest.TestCase):
    def test_t36_host_assertion_matches_deferred_identity_factory_wiring(self):
        serve = (ROOT / "experiments/e009/serve.py").read_text(encoding="utf-8")
        acceptance = (ROOT / "acceptance/T36.sh").read_text(encoding="utf-8")

        self.assertIn("identities = {token: authenticate_demo_operator}", serve)
        self.assertIn("identity = MemoryIdentityProvider(identities)", serve)
        self.assertIn(
            'if "identities = {token: authenticate_demo_operator}" not in serve:',
            acceptance,
        )
        self.assertIn(
            'if "identity = MemoryIdentityProvider(identities)" not in serve:',
            acceptance,
        )
        self.assertNotIn(
            "identity = MemoryIdentityProvider({token: authenticate_demo_operator})",
            acceptance,
        )

    def test_t36_acceptance_script_executes_successfully(self):
        result = subprocess.run(
            ["bash", str(ROOT / "acceptance/T36.sh")],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("T36 acceptance:", result.stdout)


if __name__ == "__main__":
    unittest.main()
