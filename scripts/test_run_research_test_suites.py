from __future__ import annotations

import unittest

from run_research_test_suites import classify_changed_paths


class ResearchTestDiscoveryTests(unittest.TestCase):
    def test_python_only_changes_select_python_unittest_root(self):
        roots, native = classify_changed_paths([
            "experiments/e002/test_issue58_conformance_audit.py",
        ])
        self.assertEqual(roots, ["experiments/e002"])
        self.assertEqual(native, [])

    def test_go_only_changes_are_left_to_native_ci(self):
        roots, native = classify_changed_paths([
            "experiments/e002/go/storage/conformance_test.go",
        ])
        self.assertEqual(roots, [])
        self.assertEqual(native, ["experiments/e002/go/storage/conformance_test.go"])

    def test_rust_inline_test_source_is_left_to_native_ci(self):
        roots, native = classify_changed_paths([
            "experiments/e002/rust/src/storage.rs",
        ])
        self.assertEqual(roots, [])
        self.assertEqual(native, ["experiments/e002/rust/src/storage.rs"])

    def test_mixed_python_and_native_changes_run_only_python_roots(self):
        roots, native = classify_changed_paths([
            "experiments/e002/test_issue58_conformance_audit.py",
            "experiments/e002/go/storage/conformance_test.go",
            "experiments/e002/rust/src/storage.rs",
        ])
        self.assertEqual(roots, ["experiments/e002"])
        self.assertEqual(len(native), 2)

    def test_documentation_only_changes_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "No changed"):
            classify_changed_paths(["research/issue-58-conformance-audit.md"])


if __name__ == "__main__":
    unittest.main()
