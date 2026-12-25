import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read_json(path: str):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


class M3ExecutionCheckpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.checkpoint = (ROOT / "docs/M3_EXECUTION_CHECKPOINT.md").read_text(
            encoding="utf-8"
        )

    def test_checkpoint_matches_frozen_task_and_state_snapshot(self):
        tasks = {
            item["id"]: item
            for item in read_json("research/archive/project-control-2026-12-26/TASKS.json")["tasks"]
        }
        state = read_json("research/archive/project-control-2026-12-26/STATE.json")

        self.assertEqual(tasks["CP-010"]["status"], "in_progress")
        self.assertEqual(tasks["M3-003"]["status"], "complete")
        self.assertEqual(tasks["M3-007"]["status"], "pending")
        self.assertEqual(tasks["M3-008"]["status"], "in_progress")
        self.assertEqual(tasks["M3-001"]["status"], "blocked")
        self.assertEqual(tasks["M3-002"]["status"], "pending")
        self.assertEqual(state["active_task_ids"], ["M3-008"])

        self.assertIn("frozen", self.checkpoint.lower())
        self.assertIn("does not provide an authorized mutation path", self.checkpoint)
        self.assertIn("archived snapshots are not live task state", self.checkpoint)

    def test_v2_preregistration_remains_manual_only(self):
        records = read_json("research/registry/preregistrations.json")["records"]
        m3_records = [
            record
            for record in records
            if record.get("record_id", "").startswith("M3-007-ALTERNATE-CPU-")
        ]
        self.assertEqual(len(m3_records), 2)
        for record in m3_records:
            self.assertEqual(record["status"], "ready_for_manual_dispatch")
            self.assertEqual(record["run_ids"], [])
            self.assertTrue(record["no_apply"])

        self.assertIn("49720892295", self.checkpoint)
        self.assertIn("static-validation=success", self.checkpoint)
        self.assertIn("guard=success", self.checkpoint)
        self.assertIn("cohort=skipped", self.checkpoint)
        self.assertIn("has not been dispatched", self.checkpoint)

    def test_checkpoint_preserves_evidence_and_nonqualification_boundary(self):
        required = (
            "PR #309",
            "PR #181",
            "45792882422",
            "15102834012",
            "49319467714",
            "266b8f19003243c180af443e1dfc5ac77a65ad2f",
            "49720598640",
            "49720895561",
            "49720895974",
            "pause mechanism is retired",
            "M3-001",
            "M3-002",
            "M4-001",
            "M5-001",
            "No model is selected or qualified",
        )
        for item in required:
            with self.subTest(item=item):
                self.assertIn(item, self.checkpoint)


if __name__ == "__main__":
    unittest.main()
