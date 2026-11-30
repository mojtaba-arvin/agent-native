"""Regression checks for the separately auditable T10 decision record.

These tests protect the D-0016 outcome and evidence boundaries. They do not
rerun benchmarks, alter preregistration, or infer a runtime winner.
"""
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "DECISIONS.json"
AUDIT = ROOT / "docs/issue-114-t10-runtime-decision.md"
CANONICAL_REPORT = ROOT / "docs/T10_RUNTIME_DECISION.md"
T02_RULE = ROOT / "docs/T02_SLO_AND_RUNTIME.md"
T09_EVIDENCE = ROOT / "experiments/e002/T09-evidence.md"
MATRIX = ROOT / "experiments/e002/decision-matrix.md"


class T10DecisionAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
        cls.decisions = {
            item["id"]: item
            for item in cls.registry["decisions"]
            if isinstance(item, dict) and "id" in item
        }
        cls.rule = cls.decisions["D-0015"]
        cls.decision = cls.decisions["D-0016"]
        cls.audit = AUDIT.read_text(encoding="utf-8")
        cls.canonical = CANONICAL_REPORT.read_text(encoding="utf-8")
        cls.t02 = T02_RULE.read_text(encoding="utf-8")
        cls.t09 = T09_EVIDENCE.read_text(encoding="utf-8")
        cls.matrix = MATRIX.read_text(encoding="utf-8")

    def test_required_evidence_files_exist(self):
        for path in (REGISTRY, AUDIT, CANONICAL_REPORT, T02_RULE, T09_EVIDENCE, MATRIX):
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertTrue(path.is_file())

    def test_d0016_remains_explicit_no_selection(self):
        decision = self.decision
        self.assertEqual(decision["topic"], "runtime_selection")
        self.assertEqual(decision["status"], "decided")
        self.assertEqual(decision["task"], "T10 (#114)")
        selection = decision["selection"]
        self.assertEqual(selection["outcome"], "no_selection")
        self.assertIsNone(selection["runtime"])
        self.assertEqual(selection["weighted_score"], "not_calculated")
        self.assertTrue(selection["reason"])

    def test_d0015_rust_go_rule_is_unchanged_and_traceable(self):
        self.assertEqual(
            self.rule["runtime_candidates"],
            ["Rust/Tokio + Hyper", "Go/net/http"],
        )
        self.assertEqual(self.rule["selection_rule"]["current_runtime_selection"], "none")
        self.assertEqual(self.rule["capacity_envelope"]["service_vcpu"], 1)
        self.assertEqual(self.rule["capacity_envelope"]["service_memory_bytes"], 1073741824)
        self.assertEqual(self.rule["capacity_envelope"]["completed_requests_per_second"], 100)
        self.assertEqual(self.rule["capacity_envelope"]["repetitions_per_candidate"], 10)
        self.assertIn("Rust/Tokio + Hyper", self.t02)
        self.assertIn("Go/net/http", self.t02)
        self.assertIn("95% bootstrap confidence interval", self.t02)

    def test_t09_provenance_and_diagnostic_boundary_are_preserved(self):
        source = self.decision["source_evidence"]
        self.assertEqual(source["source_sha"], "acfd8d0f775d46b4f0dea39ade423e445efc8fd5")
        self.assertEqual(source["workflow_run"], 44741277036)
        self.assertEqual(source["artifact_id"], 14630464028)
        self.assertIs(source["decision_grade"], False)
        for marker in (
            "GET /work?ms=0",
            "closed-loop",
            "2 GiB",
            "not a product SLO or decision-grade runtime selection",
            "no runtime is selected",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.t09)

    def test_audit_links_canonical_decision_and_retained_t09_artifact(self):
        for marker in (
            "../DECISIONS.json",
            "T10_RUNTIME_DECISION.md",
            "../experiments/e002/T09-evidence.md",
            "44741277036",
            "14630464028",
            "D-0016",
            "D-0015",
            "NO RUNTIME SELECTED",
            "not measured",
            "no weighted score",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker.lower(), self.audit.lower())

    def test_matrix_cross_reference_points_to_canonical_audit_and_t09_source(self):
        self.assertIn("../../docs/T10_RUNTIME_DECISION.md", self.matrix)
        self.assertIn("../../docs/issue-114-t10-runtime-decision.md", self.matrix)
        self.assertIn("44741277036", self.matrix)
        self.assertIn("14630464028", self.matrix)
        self.assertNotIn("results/2026-11-20-t09-runtime-decision.md", self.matrix)

    def test_no_runtime_winner_or_product_performance_claim_is_introduced(self):
        for text, label in ((self.audit, "audit"), (self.canonical, "canonical report")):
            lowered = text.lower()
            with self.subTest(document=label):
                self.assertIn("no runtime selected", lowered)
                self.assertIn("no weighted score", lowered)
                self.assertIn("not measured", lowered)
                self.assertNotRegex(
                    lowered,
                    r"(?:selected runtime|runtime winner)\s*[:=]\s*(?:go|rust)",
                )
                self.assertNotIn("decision-grade product benchmark", lowered)

    def test_audit_does_not_rewrite_the_canonical_decision_or_raw_observations(self):
        self.assertIn("does not change", self.audit.lower())
        self.assertIn("raw traces remain diagnostic", self.audit.lower())
        self.assertIn("no new benchmark was run", self.audit.lower())
        self.assertIn("preregistered", self.audit.lower())


if __name__ == "__main__":
    unittest.main()
