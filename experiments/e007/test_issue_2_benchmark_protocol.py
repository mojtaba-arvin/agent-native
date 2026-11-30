from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "research" / "issue-2-backend-agent-benchmark.md"


class BackendAgentBenchmarkProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = REPORT.read_text(encoding="utf-8")

    def test_external_benchmarks_are_methodological_references_only(self):
        for name in ("ABC-Bench", "BackendForge", "GitTaskBench"):
            with self.subTest(benchmark=name):
                self.assertIn(name, self.report)
        self.assertIn("Do not vendor their task text", self.report)
        self.assertIn("benchmark harnesses are comparison subjects", self.report)

    def test_oracle_and_agent_workspaces_remain_separate(self):
        self.assertIn("Acceptance oracles are separately provisioned", self.report)
        self.assertIn("hidden tests", self.report.lower())
        self.assertIn("Never run candidate code in the evaluator", self.report)
        self.assertIn("No evaluator mounts, secrets, oracle paths", self.report)

    def test_missing_telemetry_and_unpriced_cost_are_not_zero(self):
        self.assertIn("unknown/incomplete", self.report)
        self.assertIn("unpriced", self.report)
        self.assertIn("undefined rather than infinity or zero", self.report)

    def test_protocol_does_not_claim_cohort_or_production_acceptance(self):
        self.assertIn("no benchmark cohort has been dispatched", self.report)
        self.assertIn("synthetic topology smoke is not sufficient", self.report)
        self.assertIn("Do not dispatch a productivity/model cohort", self.report)


if __name__ == "__main__":
    unittest.main()
