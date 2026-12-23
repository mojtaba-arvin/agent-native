from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PackageInstallSmokeDiscoveryTests(unittest.TestCase):
    def test_package_smoke_uses_repository_root_as_unittest_top_level(self):
        source = (ROOT / "scripts" / "package_install_smoke.py").read_text(encoding="utf-8")
        self.assertIn('"discover"', source)
        self.assertIn('"-s", str(ROOT / "tests"), "-t", str(ROOT)', source)
        self.assertIn('"-p", "test_*.py"', source)

    def test_script_and_test_roots_are_packages_for_collision_free_discovery(self):
        self.assertTrue((ROOT / "scripts" / "__init__.py").is_file())
        self.assertTrue((ROOT / "scripts" / "test_t02_preregistration_template_script.py").is_file())
        self.assertFalse((ROOT / "scripts" / "test_t02_preregistration_template.py").exists())
        self.assertTrue((ROOT / "tests" / "__init__.py").is_file())

    def test_research_runner_uses_repository_root_as_unittest_top_level(self):
        source = (ROOT / "scripts" / "run_research_test_suites.py").read_text(encoding="utf-8")
        self.assertIn('top_level_dir = repository_root if (start_dir / "__init__.py").is_file() else start_dir', source)
        self.assertIn("sys.path.insert(0, str(start_dir))", source)
        self.assertIn('top_level_dir=str(top_level_dir)', source)


if __name__ == "__main__":
    unittest.main()
