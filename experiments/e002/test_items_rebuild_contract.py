import json
from pathlib import Path
import unittest

CONTRACT = Path(__file__).with_name("items-rebuild-contract.json")


class ItemsRebuildContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(CONTRACT.read_text(encoding="utf-8"))

    def test_only_server_authored_operation_is_executable(self):
        self.assertEqual(self.spec["operation"], "items.rebuild")
        self.assertEqual(self.spec["security"]["allowlist"], ["items.rebuild"])
        self.assertTrue(self.spec["security"]["payload_is_data"])
        self.assertFalse(self.spec["security"]["arbitrary_shell"])
        self.assertFalse(self.spec["security"]["network"])
        self.assertFalse(self.spec["security"]["plugins"])

    def test_admission_is_empty_object_and_tenant_is_trusted(self):
        admission = self.spec["admission"]
        self.assertEqual(admission["request_body"], {
            "type": "object", "properties": {}, "additionalProperties": False
        })
        self.assertIn("authenticated principal", admission["tenant_source"])
        self.assertIn("durable job row", admission["job_identity_source"])

    def test_work_is_bounded_and_page_progress_is_atomic(self):
        self.assertEqual(self.spec["effect"]["page_size_max"], 100)
        self.assertEqual(self.spec["effect"]["ordering"], ["item_id ASC"])
        self.assertIn("projection upserts", self.spec["batch"]["atomic_fields"])
        self.assertIn("run cursor", self.spec["batch"]["atomic_fields"])
        self.assertEqual(self.spec["batch"]["transaction"], "one bounded PostgreSQL transaction per page")

    def test_replay_and_crash_resume_share_job_revision_and_cursor(self):
        idem = self.spec["idempotency"]
        self.assertIn("same run revision", idem["retry_semantics"])
        self.assertIn("cursor", idem["crash_before_page_commit"])
        self.assertIn("resumes", idem["crash_after_page_commit"])
        self.assertEqual(idem["external_side_effects"], "none; this contract does not claim exactly-once behavior for external systems")

    def test_concurrent_rebuild_cannot_publish_an_older_revision_over_newer(self):
        revision = self.spec["revision"]
        self.assertIn("newer", revision["publication"])
        self.assertIn("cannot roll back", revision["concurrent_rebuilds"])

    def test_cancellation_requires_exact_generation_termination(self):
        cancellation = self.spec["cancellation"]
        self.assertIn("before each page", cancellation["checkpoints"][0])
        self.assertIn("before publication", cancellation["checkpoints"][1])
        self.assertIn("exact-generation", cancellation["durable_state"])

    def test_result_is_stable_and_atomically_persisted(self):
        result = self.spec["result"]
        self.assertEqual(result["success_fields"]["operation"], "items.rebuild")
        self.assertIn("published", result["success_fields"])
        self.assertIn("processed_items", result["success_fields"])
        self.assertIn("committed atomically", result["storage"])

    def test_both_runtimes_share_the_same_required_scenarios(self):
        scenarios = set(self.spec["fixtures"]["scenarios"])
        self.assertGreaterEqual(len(scenarios), 12)
        self.assertIn("multiple_pages_and_resume", scenarios)
        self.assertIn("newer_revision_publishes_first", scenarios)
        self.assertIn("stale_execution_generation", scenarios)
        self.assertIn("tenant_isolation", scenarios)


if __name__ == "__main__":
    unittest.main()
