from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRAFT_PATH = ROOT / "experiments" / "e007" / "m3-cohort-draft-postgres.json"


class M3DraftSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.draft = json.loads(DRAFT_PATH.read_text(encoding="utf-8"))

    def test_draft_is_explicitly_non_executable_and_unregistered(self):
        self.assertEqual(self.draft["status"], "draft")
        self.assertFalse(self.draft["preregistered"])
        self.assertFalse(self.draft["execution_allowed"])
        self.assertTrue(self.draft["no_apply"])
        self.assertEqual(self.draft["schema_version"], 1)
        preregistrations = json.loads(
            (ROOT / "research" / "registry" / "preregistrations.json").read_text(encoding="utf-8")
        )
        prereg_text = json.dumps(preregistrations)
        self.assertNotIn(self.draft["cohort_id"], prereg_text)

    def test_three_public_task_prompts_exist_and_are_unique(self):
        tasks = self.draft["tasks"]
        ids = [task["task_id"] for task in tasks]
        self.assertEqual(len(ids), 3)
        self.assertEqual(len(set(ids)), 3)
        for task in tasks:
            path = ROOT / task["public_task"]
            self.assertTrue(path.is_file(), task["public_task"])
            self.assertIn("**Status:** draft", path.read_text(encoding="utf-8"))
            self.assertIn("PostgreSQL-backed evaluator-only reference store", task["reference_data"])

    def test_postgres_reference_store_is_ephemeral_and_isolated(self):
        isolation = self.draft["evaluator_isolation"]
        store = isolation["reference_store"]
        self.assertEqual(store["engine"], "postgresql")
        self.assertTrue(store["provisioned"])
        self.assertEqual(store["provisioning_mode"], "ephemeral_per_protected_job")
        self.assertEqual(store["schema"], "m3_reference")
        self.assertEqual(store["manifest_table"], "dataset_manifest")
        self.assertEqual(store["reference_table"], "reference_cases")
        self.assertEqual(store["schema_revision"], "m3-reference-schema-v1")
        self.assertEqual(store["dataset_revision"], "m3-reference-ci-v1")
        self.assertEqual(store["dataset_sha256"], "74dda13afd8f133ab067add4cb0f2cebc98207d10c08d540e99a889303828d80")
        self.assertEqual(store["expected_case_count"], 3)
        self.assertFalse(store["qualification_eligible"])
        self.assertIn("@sha256:", store["service_image"])
        self.assertEqual(store["connection_secret_name"], "M3_POSTGRES_DSN")
        self.assertFalse(store["agent_network_access"])
        self.assertEqual(store["evaluator_role"], "m3_evaluator")
        self.assertEqual(store["network_mode"], "bridge")
        self.assertEqual(store["agent_network_mode"], "none")
        self.assertEqual(store["network_policy_id"], "m3-evaluator-internal-network-v1")
        self.assertEqual(store["network_interface"], "eth0")
        self.assertIsNone(store["wireguard_secret_env"])
        self.assertEqual(store["database_cidr"], "172.30.0.2/32")
        self.assertFalse(store["require_tls"])
        self.assertFalse(any("WireGuard" in item for item in isolation["owner_setup_required"]))
        self.assertTrue(isolation["implemented"])
        self.assertTrue(isolation["required"])
        self.assertTrue(isolation["agent_reference_data_separation_required"])

    def test_provider_cost_and_runner_gates_remain_unset(self):
        self.assertEqual(self.draft["model_tiers"], {"strong": None, "medium": None, "weak": None})
        self.assertIsNone(self.draft["model_provider"])
        self.assertIsNone(self.draft["immutable_model_versions"])
        self.assertIsNone(self.draft["repetitions_per_cell"])
        self.assertIsNone(self.draft["randomized_order"])
        self.assertIsNone(self.draft["per_run_cost_ceiling_usd"])
        self.assertIsNone(self.draft["cohort_cost_ceiling_usd"])
        self.assertIsNone(self.draft["runner"]["kind"])
        self.assertIsNone(self.draft["runner"]["image_digest"])

    def test_evaluator_scaffold_contains_no_reference_fixture(self):
        evaluator_dir = ROOT / "experiments" / "e007" / "evaluator"
        names = {path.name for path in evaluator_dir.iterdir() if path.is_file()}
        self.assertTrue({"__init__.py", "README.md", "OWNER_SETUP.md", "boundary.py", "test_boundary.py"}.issubset(names))
        self.assertNotIn("oracle.json", names)
        self.assertNotIn("reference-data.json", names)

    def test_no_provider_secrets_are_embedded_in_the_draft(self):
        serialized = json.dumps(self.draft).lower()
        for secret_field in ("api_key", "access_token", "secret_key", "password", "postgres_url", "database_url"):
            self.assertNotIn(secret_field, serialized)


if __name__ == "__main__":
    unittest.main()
