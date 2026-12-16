from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "scripts"))

from run_research_test_suites import classify_changed_paths


class Issue453NativeTestDiscoveryTests(unittest.TestCase):
    def test_go_test_and_rust_inline_test_paths_are_native_not_python_roots(self):
        roots, native = classify_changed_paths([
            "experiments/e002/go/storage/conformance_test.go",
            "experiments/e002/rust/src/storage.rs",
        ])
        self.assertEqual(roots, [])
        self.assertEqual(
            native,
            [
                "experiments/e002/go/storage/conformance_test.go",
                "experiments/e002/rust/src/storage.rs",
            ],
        )

    def test_mixed_python_and_native_paths_run_python_and_defer_native(self):
        roots, native = classify_changed_paths([
            "experiments/e002/test_issue453_acceptance_discovery.py",
            "experiments/e002/go/storage/conformance_test.go",
        ])
        self.assertEqual(roots, ["experiments/e002"])
        self.assertEqual(native, ["experiments/e002/go/storage/conformance_test.go"])


if __name__ == "__main__":
    unittest.main()
