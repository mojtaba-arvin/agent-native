from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
ROADMAP = (ROOT / "research" / "M3_PREFLIGHT.md").read_text(encoding="utf-8")


class M3PreflightRoadmapTests(unittest.TestCase):
    def test_wireguard_adapter_merge_and_run_lock_contract_are_recorded(self):
        for expected in (
            "PR [#1001]",
            "3ae6069109221fb04f0f062a1a2e943fc457bd37",
            "run-lock schema v3",
            "M3_EVALUATOR_WIREGUARD_CONFIG",
            "M3_EVALUATOR_DATABASE_CIDR",
            "public-score.schema.json",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, ROADMAP)

    def test_owner_provisioning_and_real_scoring_remain_explicit(self):
        for expected in (
            "Owner-provision the private PostgreSQL service/dataset",
            "provision a reachable WireGuard gateway",
            "digest-pinned evaluator image",
            "real agent candidate artifact",
            "Keep cohort dispatch disabled",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, ROADMAP)

    def test_no_database_model_cohort_or_paid_workload_is_claimed(self):
        self.assertIn("No database or credentials have been provisioned/accessed", ROADMAP)
        self.assertIn("no model cohort has been dispatched", ROADMAP)
        self.assertIn("no paid workload has been started", ROADMAP)


if __name__ == "__main__":
    unittest.main()
