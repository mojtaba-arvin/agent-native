from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "experiments" / "e002" / "t02" / "README.md"


class T02GatewayEvidenceHandoffDocsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.readme = README.read_text(encoding="utf-8")

    def test_documents_both_run_attempt_bound_release_tags(self) -> None:
        self.assertIn("t02-ci-<run-id>-<attempt>-preflight", self.readme)
        self.assertIn("t02-ci-<run-id>-<attempt>-measured", self.readme)

    def test_documents_exact_release_binding_markers_and_fields(self) -> None:
        for value in (
            "gateway-evidence-release:v1",
            "t02-gateway-precreated:v1",
            "role",
            "tag_name",
            "source_sha",
            "workflow_path",
            "workflow_run_id",
            "workflow_run_attempt",
        ):
            with self.subTest(value=value):
                self.assertIn(value, self.readme)

    def test_documents_bounded_fail_closed_wait(self) -> None:
        self.assertIn("bounded 10-minute window", self.readme)
        self.assertIn("fails closed", self.readme)

    def test_documents_non_capacity_no_selection_boundary(self) -> None:
        for value in (
            "controlled_host=false",
            "capacity_evidence_authorized=false",
            "selection_authorized=false",
            "not a dedicated-host capacity benchmark",
        ):
            with self.subTest(value=value):
                self.assertIn(value, self.readme)


if __name__ == "__main__":
    unittest.main(verbosity=2)
