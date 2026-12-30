from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "experiments" / "e007" / "reference-fixtures" / "m3-qualification-source.json"
REVIEW_PATH = ROOT / "research" / "M3_QUALIFICATION_DATASET_REVIEW.md"


class M3QualificationDatasetReviewTests(unittest.TestCase):
    def test_review_matches_pinned_source_manifest(self):
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        review = REVIEW_PATH.read_text(encoding="utf-8")

        self.assertEqual(manifest["source_dataset_id"], "uci-352")
        self.assertEqual(manifest["license"], "CC BY 4.0")
        self.assertEqual(manifest["doi"], "10.24432/C5BW33")
        self.assertIn(manifest["source_archive_sha256"], review)
        self.assertIn(manifest["expected_workbook_sha256"], review)
        self.assertIn(manifest["expected_dataset_sha256"], review)
        self.assertIn(manifest["dataset_revision"], review)
        self.assertIn("m3-qualification-postgres-v1", review)
        self.assertEqual(manifest["max_tenants"] * manifest["records_per_tenant"], 160)
        self.assertEqual(manifest["min_shared_skus"], 3)
        self.assertIn("CustomerID", manifest["tenant_mapping"])
        self.assertIn("raw CustomerID values are discarded", manifest["tenant_mapping"])
        self.assertIn("InvoiceNo", manifest["excluded_source_columns"])
        self.assertIn("InvoiceDate", manifest["excluded_source_columns"])

    def test_review_states_synthetic_tenant_scope_and_non_authorization(self):
        review = REVIEW_PATH.read_text(encoding="utf-8")
        self.assertIn("synthetic benchmark partitions", review)
        self.assertIn("not actual organizational tenants", review)
        self.assertIn("does not qualify", review)
        self.assertIn("demand forecasting", review)
        self.assertIn("preregistered=false", review)
        self.assertIn("execution_allowed=false", review)
        self.assertIn("no_apply=true", review)


if __name__ == "__main__":
    unittest.main()
