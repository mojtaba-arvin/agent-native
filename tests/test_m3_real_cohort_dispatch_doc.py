from __future__ import annotations

import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
DISPATCH_CONTRACT = ROOT / "experiments" / "e007" / "evaluator" / "REAL_COHORT_DISPATCH.md"
POSTGRES_DRAFT = ROOT / "experiments" / "e007" / "m3-cohort-draft-postgres.json"


class M3RealCohortDispatchDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.document = DISPATCH_CONTRACT.read_text(encoding="utf-8")
        cls.draft = json.loads(POSTGRES_DRAFT.read_text(encoding="utf-8"))

    def test_documents_job_local_postgres_without_owner_provisioning(self) -> None:
        self.assertIn("provisioned ephemerally", self.document)
        self.assertIn("isolated Docker internal network", self.document)
        self.assertIn("No owner-provisioned database, DSN secret, WireGuard peer", self.document)
        self.assertIn("protected `m3-evaluator` Environment", self.document)

    def test_separates_synthetic_reference_fixture_from_qualification_dataset(self) -> None:
        self.assertIn("`m3_reference` fixture", self.document)
        self.assertIn("`m3_qualification` dataset", self.document)
        self.assertIn("remains non-qualifying and separate", self.document)
        self.assertIn("must never be substituted", self.document)

    def test_records_verified_dataset_readback_without_claiming_cohort_execution(self) -> None:
        self.assertIn("run [#53162315677]", self.document)
        self.assertIn("artifact [#18411181612]", self.document)
        self.assertIn("PR [#1342]", self.document)
        self.assertIn("not a model/cohort result", self.document)

    def test_real_cohort_draft_remains_fail_closed(self) -> None:
        self.assertEqual(self.draft["status"], "draft")
        self.assertFalse(self.draft["preregistered"])
        self.assertFalse(self.draft["execution_allowed"])
        self.assertTrue(self.draft["no_apply"])
        for gate in (
            "three immutable per-tier run locks",
            "frozen randomized cell order",
            "zero-paid-spend resource/cost budgets",
            "`execution_authorized: true`",
        ):
            self.assertIn(gate, self.document)


if __name__ == "__main__":
    unittest.main()
