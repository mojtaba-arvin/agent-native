from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "SUPERIORITY.md"
RESEARCH_PLAN = ROOT / "experiments" / "e007" / "superiority_evaluation_plan.md"


class SuperiorityEvaluationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding="utf-8")

    def test_product_identity_is_backend_framework_not_agent_orchestration(self):
        self.assertIn("independent, agent-first backend framework", self.text)
        self.assertIn("not an autonomous-agent orchestration framework", self.text)

    def test_temporal_and_langgraph_are_adjacent_capability_baselines(self):
        self.assertIn("Temporal", self.text)
        self.assertIn("LangGraph", self.text)
        self.assertIn("not direct substitutes", self.text)
        self.assertIn("non-comparable", self.text)

    def test_provider_neutral_adapter_contract_is_defined(self):
        self.assertIn("Baseline adapter contract", self.text)
        self.assertIn("prepare(task, environment, pinned_config)", self.text)
        self.assertIn("collect_trace(run_id)", self.text)
        self.assertIn("collect_resources(run_id)", self.text)
        self.assertIn("Temporal adapter design", self.text)
        self.assertIn("LangGraph adapter design", self.text)
        self.assertIn("fresh matched workload (#483)", self.text)

    def test_primary_metric_and_quality_guardrails_are_explicit(self):
        self.assertIn("total cost per accepted task", self.text)
        self.assertIn("unknown", self.text)
        self.assertIn("Non-compensable quality gates", self.text)
        self.assertIn("data integrity", self.text)

    def test_existing_evaluation_contracts_remain_authoritative(self):
        self.assertIn("[EVALUATION.md](EVALUATION.md)", self.text)
        self.assertIn("G0-G6", self.text)
        self.assertIn("Issue #2", self.text)
        self.assertIn("Issue #15", self.text)
        self.assertIn("T02", self.text)

    def test_research_plan_is_not_an_executed_benchmark(self):
        plan = RESEARCH_PLAN.read_text(encoding="utf-8")
        self.assertIn("research artifact, not an executed benchmark", plan)
        self.assertIn("Preregistration required before execution", plan)
        self.assertIn("no product superiority", plan)

    def test_no_unmeasured_superiority_claim_is_made(self):
        self.assertIn("This is a hypothesis, not a result", self.text)
        self.assertIn("does not claim", self.text)
        self.assertIn("If evidence is incomplete, report no conclusion", self.text)


if __name__ == "__main__":
    unittest.main()
