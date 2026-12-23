from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PackageInstallSmokeDiscoveryTests(unittest.TestCase):
    def test_package_smoke_uses_repository_root_as_unittest_top_level(self):
        source = (ROOT / "scripts" / "package_install_smoke.py").read_text(encoding="utf-8")
        self.assertIn('"discover"', source)
        self.assertIn('"-s", str(ROOT / "tests"), "-t", str(ROOT)', source)
        self.assertIn('"-p", "test_*.py"', source)


if __name__ == "__main__":
    unittest.main()
