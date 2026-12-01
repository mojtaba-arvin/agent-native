from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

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
