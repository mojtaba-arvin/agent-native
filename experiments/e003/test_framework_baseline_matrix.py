import re
import unittest
from pathlib import Path


MATRIX = Path(__file__).with_name("framework-baseline-matrix.md")


class FrameworkBaselineMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = MATRIX.read_text(encoding="utf-8")

    def test_three_distinct_candidate_ecosystems_are_explicit(self):
        self.assertIn("Django 6.0", self.text)
        self.assertIn("FastAPI", self.text)
        self.assertIn("Go `net/http`", self.text)
        self.assertIn("standard-library baseline rather than a third-party framework", self.text)

    def test_experimental_status_is_not_overstated(self):
        for candidate in ("Django 6.0", "FastAPI", "Go `net/http`"):
            row = next(
                line for line in self.text.splitlines()
                if line.startswith("| " + candidate + " |")
            )
            self.assertIn("Not implemented", row)
            self.assertIn("Not run", row)
            self.assertIn("Not measured", row)
        self.assertIn("does **not** show which ecosystem an agent can use more successfully or cheaply", self.text)

    def test_matched_task_covers_the_same_backend_contract(self):
        for required in (
            "POST `/items`",
            "GET `/items/{id}`",
            "PostgreSQL",
            "versioned schema migration",
            "catalog.write",
            "catalog.read",
            "durable background operation",
            "worker-restart tests",
        ):
            self.assertIn(required, self.text)

    def test_fairness_controls_and_failure_accounting_are_defined(self):
        for required in (
            "dependency lockfiles",
            "PostgreSQL image digest",
            "randomize candidate order",
            "raw agent/tool traces",
            "infrastructure failures",
            "Preserve all failed attempts",
            "missing telemetry into zero",
        ):
            self.assertIn(required, self.text)

    def test_primary_sources_are_linked_for_all_candidates(self):
        urls = re.findall(r"https://[^)]+", self.text)
        self.assertGreaterEqual(len(urls), 10)
        self.assertTrue(any("docs.djangoproject.com/en/6.0" in url for url in urls))
        self.assertTrue(any("fastapi.tiangolo.com" in url for url in urls))
        self.assertTrue(any("pkg.go.dev/net/http" in url for url in urls))
        self.assertTrue(any("go.dev/doc/database" in url for url in urls))


if __name__ == "__main__":
    unittest.main()
