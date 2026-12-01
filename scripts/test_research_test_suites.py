from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from run_research_test_suites import classify_changed_paths, run


class ResearchTestSuiteIsolationTests(unittest.TestCase):
    def test_prototype_module_cannot_shadow_installable_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "src" / "agent_native"
            prototype = root / "experiments" / "e001" / "prototype"
            package.mkdir(parents=True)
            prototype.mkdir(parents=True)

            (package / "__init__.py").write_text(
                'ORIGIN = "installable-package"\n',
                encoding="utf-8",
            )
            (prototype / "agent_native.py").write_text(
                'ORIGIN = "prototype-module"\n',
                encoding="utf-8",
            )
            test_file = prototype / "test_import_root.py"
            test_file.write_text(
                "import agent_native\n"
                "from pathlib import Path\n"
                "assert agent_native.ORIGIN == 'installable-package'\n"
                "assert Path(agent_native.__file__).resolve().is_relative_to("
                "Path(__file__).resolve().parents[3] / 'src')\n",
                encoding="utf-8",
            )

            context = root / "context.json"
            context.write_text(
                json.dumps({"changed_paths": [
                    "experiments/e001/prototype/test_import_root.py"
                ]}),
                encoding="utf-8",
            )

            self.assertEqual(run(context, root), 0)

    def test_package_is_installed_in_venv_used_by_isolated_test_processes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "pyproject.toml").write_text(
                "[build-system]\nrequires = ['setuptools>=68']\n"
                "build-backend = 'setuptools.build_meta'\n",
                encoding="utf-8",
            )
            (root / "src" / "agent_native").mkdir(parents=True)
            (root / "tests").mkdir()
            context = root / "context.json"
            context.write_text(
                json.dumps({"changed_paths": ["tests/test_package.py"]}),
                encoding="utf-8",
            )

            completed = subprocess.CompletedProcess(args=[], returncode=0)
            with (
                patch("run_research_test_suites.tempfile.TemporaryDirectory") as temporary_directory,
                patch("run_research_test_suites.venv.EnvBuilder") as environment_builder,
                patch("run_research_test_suites.subprocess.run", return_value=completed) as mocked,
            ):
                temporary_directory.return_value.__enter__.return_value = "/tmp/agent-native-test-venv"
                self.assertEqual(run(context, root), 0)

            environment_builder.assert_called_once_with(
                with_pip=True,
                system_site_packages=True,
            )
            install_command = mocked.call_args_list[0].args[0]
            self.assertEqual(install_command[1:4], ["-m", "pip", "install"])
            self.assertIn("--no-deps", install_command)
            self.assertIn("-e", install_command)
            test_command = mocked.call_args_list[1].args[0]
            self.assertEqual(test_command[0], "/tmp/agent-native-test-venv/bin/python")
            self.assertEqual(len(mocked.call_args_list), 2)

    def test_changed_python_test_roots_are_deduplicated(self):
        roots, native = classify_changed_paths([
            "experiments/e001/prototype/test_parser.py",
            "experiments/e001/prototype/test_runtime.py",
            "experiments/e002/rust/src/storage.rs",
        ])
        self.assertEqual(roots, ["experiments/e001/prototype"])
        self.assertEqual(native, ["experiments/e002/rust/src/storage.rs"])


if __name__ == "__main__":
    unittest.main()
