from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "experiments/e002/t02/CONTROLLED_HOST_ACCEPTANCE_PLAN.md"


class T02ControlledHostAcceptancePlanTests(unittest.TestCase):
    def setUp(self):
        self.text = PLAN.read_text(encoding="utf-8")

    def test_plan_is_preparation_only_and_blocks_early_dispatch(self):
        self.assertIn("PREPARATION ONLY", self.text)
        self.assertIn("NOT A FROZEN PREREGISTRATION", self.text)
        self.assertIn("NOT AUTHORIZATION TO DISPATCH THE COHORT", self.text)
        self.assertIn("Do not dispatch the ten-run cohort", self.text)
        self.assertIn("D-0016 remains **No Selection**", self.text)

    def test_plan_requires_controlled_host_and_separate_database_accounting(self):
        for expected in (
            "linux/amd64",
            "cgroup v2",
            "cpu.max=100000 100000",
            "memory.max=1073741824",
            "separately measured PostgreSQL instances",
            "outside the candidate service cgroup",
            "generator calibration",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)

    def test_plan_preserves_t02_workload_and_excludes_t16_substitutions(self):
        for expected in (
            "60% authorized reads",
            "20% validate/plan",
            "10% durable job admission",
            "10% expected denial",
            "100 completed requests/s",
            "Concurrency: 32",
            "250 requests per repetition",
            "5,000 requests per repetition",
            "10 per candidate",
            "T16",
            "constant-concurrency",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)

    def test_plan_keeps_unknown_external_facts_unclaimed(self):
        for expected in (
            "no controlled host or PostgreSQL instances have been provisioned or verified",
            "No paid cloud instance",
            "No T02 image digest",
            "No T02 cohort has been dispatched",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)


if __name__ == "__main__":
    unittest.main()
