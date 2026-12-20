from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "issue-114-t10-runtime-decision.md"
MATRIX = ROOT / "experiments" / "e002" / "decision-matrix.md"
T10_REPORT = ROOT / "docs" / "T10_RUNTIME_DECISION.md"
T09_EVIDENCE = ROOT / "experiments" / "e002" / "T09-evidence.md"
REGISTRY = ROOT / "DECISIONS.json"
WORKFLOW_URL = "https://github.com/mojtaba-arvin/agent-native/actions/runs/44741277036"
ARTIFACT_URL = WORKFLOW_URL + "/artifacts/14630464028"
T02_WORKFLOW_URL = "https://github.com/mojtaba-arvin/agent-native/actions/runs/50596030377"
T02_ARTIFACT_URL = "https://github.com/mojtaba-arvin/agent-native/actions/runs/50596030377/artifacts/17353936055"
MARKDOWN_LINK = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def markdown_targets(path: Path) -> set[str]:
    return set(MARKDOWN_LINK.findall(path.read_text(encoding="utf-8")))


def assert_local_markdown_links_resolve(case: unittest.TestCase, source: Path) -> None:
    for target in markdown_targets(source):
        parsed = urlsplit(target)
        if parsed.scheme or target.startswith("#"):
            continue
        local_target = target.split("#", 1)[0]
        if not local_target:
            continue
        resolved = (source.parent / local_target).resolve()
        case.assertTrue(
            resolved.is_file(),
            f"broken local Markdown link in {source.relative_to(ROOT)}: {target}",
        )


class T10RuntimeDecisionEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = REPORT.read_text(encoding="utf-8")
        cls.matrix = MATRIX.read_text(encoding="utf-8")
        cls.t09 = T09_EVIDENCE.read_text(encoding="utf-8")
        cls.registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
        cls.decisions = {
            item.get("id"): item
            for item in cls.registry.get("decisions", [])
            if isinstance(item, dict)
        }
        cls.report_lower = cls.report.lower()
        cls.matrix_lower = cls.matrix.lower()

    def test_d0016_is_decided_but_its_runtime_outcome_is_no_selection(self):
        decision = self.decisions["D-0016"]
        self.assertEqual(decision["topic"], "runtime_selection")
        # "decided" means the deferral itself is the recorded decision;
        # it must not be confused with a selected implementation runtime.
        self.assertEqual(decision["status"], "decided")
        self.assertEqual(decision["task"], "T10 (#114)")
        self.assertEqual(decision["selection"]["outcome"], "no_selection")
        self.assertIsNone(decision["selection"]["runtime"])
        self.assertEqual(decision["selection"]["weighted_score"], "not_calculated")
        self.assertIn("NO RUNTIME SELECTED", self.report)
        self.assertIn("no t02 weighted score is calculated", self.report_lower)
        self.assertIn("no runtime is selected", self.matrix_lower)

    def test_d0015_candidate_boundary_and_registered_weights_are_unchanged(self):
        rule = self.decisions["D-0015"]
        self.assertEqual(
            rule["runtime_candidates"],
            ["Rust/Tokio + Hyper", "Go/net/http"],
        )
        self.assertEqual(
            rule["weighted_criteria"],
            {
                "p99_latency": 25,
                "completed_throughput": 20,
                "peak_service_cgroup_memory": 15,
                "cgroup_cpu_time": 10,
                "ecosystem_operability": 10,
                "failure_semantics": 10,
                "startup_time": 5,
                "deployable_artifact_size": 5,
            },
        )

    def test_t09_observations_remain_diagnostic_not_product_evidence(self):
        decision = self.decisions["D-0016"]
        source = decision["source_evidence"]
        self.assertIs(source["decision_grade"], False)
        self.assertEqual(source["workload"], "in-memory GET /work?ms=0")
        self.assertEqual(source["arrival_model"], "closed-loop")
        self.assertEqual(source["service_memory_limit_bytes"], 2 * 1024**3)
        self.assertIn("not measured", self.report_lower)
        self.assertIn("shared github-hosted", self.report_lower)
        self.assertIn("closed-loop", self.report_lower)
        self.assertIn("not a product SLO or decision-grade runtime selection", self.t09)

    def test_report_and_matrix_link_to_canonical_and_retained_evidence(self):
        report_targets = markdown_targets(REPORT)
        self.assertIn("../DECISIONS.json", report_targets)
        self.assertIn("T10_RUNTIME_DECISION.md", report_targets)
        self.assertIn("../experiments/e002/T09-evidence.md", report_targets)
        self.assertIn(WORKFLOW_URL, report_targets)
        self.assertIn(ARTIFACT_URL, report_targets)
        # The preregistered matrix is immutable; cross-references belong in the audit report.
        for source in (REPORT, MATRIX):
            assert_local_markdown_links_resolve(self, source)

    def test_t02_follow_up_evidence_is_recorded_without_changing_no_selection(self):
        decision = self.decisions["D-0016"]
        self.assertEqual(decision["selection"]["outcome"], "no_selection")
        self.assertEqual(decision["selection"]["weighted_score"], "not_calculated")
        self.assertIn(T02_WORKFLOW_URL, decision["evidence"])
        self.assertIn(T02_ARTIFACT_URL, decision["evidence"])
        follow_up = decision["follow_up_evidence"][-1]
        self.assertEqual(follow_up["workflow_run"], 50596030377)
        self.assertEqual(follow_up["measured_pairs"], 10)
        self.assertEqual(follow_up["measured_runs"], 20)
        self.assertEqual(follow_up["analysis_result"], "no_selection")
        self.assertEqual(
            follow_up["missing_inputs"],
            ["startup_ms", "failure_assertions_passed/total", "bootstrap_seed"],
        )
        self.assertIn(T02_WORKFLOW_URL, T10_REPORT.read_text(encoding="utf-8"))
        self.assertIn(T02_ARTIFACT_URL, T10_REPORT.read_text(encoding="utf-8"))
        self.assertEqual(follow_up["hard_gate_observations"]["Go/net/http"], "throughput_pass")
        self.assertEqual(follow_up["hard_gate_observations"]["Rust/Tokio + Hyper"], "throughput_fail")
        report = T10_REPORT.read_text(encoding="utf-8")
        self.assertIn("Rust failed the per-repetition gate in `pair-03` at **99.99948461065628 req/s**", report)
        self.assertIn("Go passed the throughput hard gate in all ten runs (minimum **100.0013228274985 req/s**)", report)

    def test_canonical_decision_and_t09_source_artifacts_are_present(self):
        self.assertTrue(T10_REPORT.is_file())
        self.assertTrue(T09_EVIDENCE.is_file())
        self.assertEqual(
            self.decisions["D-0016"]["source_evidence"]["source_sha"],
            "acfd8d0f775d46b4f0dea39ade423e445efc8fd5",
        )
        self.assertEqual(
            self.decisions["D-0016"]["source_evidence"]["workflow_run"],
            44741277036,
        )
        self.assertEqual(
            self.decisions["D-0016"]["source_evidence"]["artifact_id"],
            14630464028,
        )


if __name__ == "__main__":
    unittest.main()
