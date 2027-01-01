import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DRAFT_PATH = ROOT / "experiments" / "e007" / "m3-cohort-draft-postgres.json"
PREFLIGHT_DOC_PATH = ROOT / "research" / "M3_QUALIFICATION_DATASET_PREFLIGHT.md"
CUSTODY_DOC_PATH = ROOT / "research" / "M3_POSTGRES_CUSTODY_ATTESTATION.md"


class M3QualificationPreflightRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.draft = json.loads(DRAFT_PATH.read_text(encoding="utf-8"))
        cls.dataset = cls.draft["evaluator_isolation"]["qualification_dataset"]
        cls.preflight = cls.dataset["protected_preflight"]

    def test_protected_readback_matches_pinned_qualification_dataset(self):
        preflight = self.preflight
        dataset = self.dataset

        self.assertTrue(dataset["qualification_eligible"])
        self.assertTrue(preflight["qualification_dataset_loaded"])
        self.assertTrue(preflight["qualification_dataset_eligible"])
        self.assertEqual(preflight["qualification_dataset_revision"], dataset["dataset_revision"])
        self.assertEqual(preflight["qualification_dataset_sha256"], dataset["dataset_sha256"])
        self.assertEqual(preflight["qualification_schema_revision"], dataset["schema_revision"])
        self.assertTrue(preflight["qualification_store_digest_verified"])
        self.assertTrue(preflight["qualification_store_read_only"])
        self.assertEqual(preflight["qualification_tenant_count"], dataset["tenant_count"])
        self.assertEqual(preflight["qualification_record_count"], dataset["record_count"])
        self.assertEqual(preflight["qualification_legacy_record_count"], dataset["legacy_record_count"])
        self.assertEqual(preflight["qualification_shared_sku_count"], dataset["shared_sku_count"])
        self.assertRegex(preflight["qualification_store_content_sha256"], r"^[0-9a-f]{64}$")
        self.assertRegex(preflight["artifact_sha256"], r"^[0-9a-f]{64}$")

    def test_preflight_does_not_authorize_or_claim_a_cohort(self):
        preflight = self.preflight

        self.assertEqual(self.draft["status"], "draft")
        self.assertFalse(self.draft["preregistered"])
        self.assertFalse(self.draft["execution_allowed"])
        self.assertTrue(self.draft["no_apply"])
        self.assertTrue(preflight["outbound_egress_blocked"])
        self.assertFalse(preflight["private_fixture_exported"])
        self.assertFalse(preflight["private_seed_exported"])
        self.assertFalse(preflight["raw_trace_exported"])
        self.assertFalse(preflight["model_or_cohort_dispatched"])
        self.assertFalse(preflight["execution_allowed"])
        self.assertTrue(preflight["no_apply"])
        self.assertFalse(preflight["cohort_qualification_eligible"])

    def test_model_runner_and_trial_design_remain_unfrozen(self):
        self.assertEqual(self.draft["model_tiers"], {
            "strong": None,
            "medium": None,
            "weak": None,
        })
        self.assertIsNone(self.draft["model_provider"])
        self.assertIsNone(self.draft["immutable_model_versions"])
        self.assertIsNone(self.draft["repetitions_per_cell"])
        self.assertIsNone(self.draft["randomized_order"])
        self.assertIsNone(self.draft["sampling_parameters"])
        self.assertIsNone(self.draft["token_tool_wall_time_budgets"])
        self.assertIsNone(self.draft["per_run_cost_ceiling_usd"])
        self.assertIsNone(self.draft["cohort_cost_ceiling_usd"])
        self.assertIsNone(self.draft["runner"]["image_digest"])
        self.assertIsNone(self.draft["runner"]["hardware"])
        self.assertTrue(all(value is None for value in self.draft["run_lock_sha256_by_tier"].values()))
        self.assertIsNone(self.draft["randomization_seed"])

    def test_public_docs_distinguish_qualification_data_from_synthetic_fixture(self):
        preflight_doc = PREFLIGHT_DOC_PATH.read_text(encoding="utf-8")
        custody_doc = CUSTODY_DOC_PATH.read_text(encoding="utf-8")
        self.assertIn("53162315677", preflight_doc)
        self.assertIn("qualification_dataset_eligible", preflight_doc)
        self.assertIn("model_or_cohort_dispatched=false", preflight_doc)
        self.assertIn("M3_QUALIFICATION_DATASET_PREFLIGHT.md", custody_doc)
        self.assertIn("legacy synthetic", custody_doc)


if __name__ == "__main__":
    unittest.main()
