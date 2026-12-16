"""Structural integrity checks for the E-012 external-framework research contract."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class E012RegistryTests(unittest.TestCase):
    def test_candidate_ids_are_unique_and_cover_multiple_ecosystems(self):
        data = json.loads((ROOT / "candidates.json").read_text())
        candidates = data["initial_tranche"] + data["secondary"]
        ids = [item["id"] for item in candidates]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len({item["ecosystem"] for item in data["initial_tranche"]}), 3)
        self.assertTrue(all(item["framework"] for item in candidates))

    def test_every_candidate_is_benchmark_only(self):
        data = json.loads((ROOT / "candidates.json").read_text())
        self.assertEqual(data["implementation_dependency_policy"], "external_benchmarks_only")
        self.assertTrue(any("No framework is an Agent Native implementation dependency." == rule for rule in data["rules"]))

    def test_source_registry_has_official_source_for_each_candidate(self):
        candidates = json.loads((ROOT / "candidates.json").read_text())
        sources = json.loads((ROOT / "sources.json").read_text())["sources"]
        covered = {item["candidate"] for item in sources if item["url"].startswith("https://")}
        expected = {item["id"] for item in candidates["initial_tranche"] + candidates["secondary"]}
        self.assertEqual(expected, covered)

    def test_protocol_preserves_hard_gates_and_evidence_boundaries(self):
        protocol = (ROOT / "protocol.md").read_text()
        for phrase in (
            "hidden acceptance assertions",
            "tenant isolation",
            "idempotent",
            "Infrastructure-invalid",
            "No ranking from source feature counts",
            "no_selection",
            "10 valid randomized repetitions",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, protocol)

    def test_matrix_has_counter_evidence_for_non_full_stack_candidates(self):
        matrix = (ROOT / "feature-matrix.md").read_text()
        for phrase in ("FastAPI", "Go", "Rails", "NestJS", "Counter-evidence", "not a durable queue"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, matrix)

    def test_no_claim_of_completed_framework_experiments(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("not yet recorded", readme)
        self.assertIn("not yet run", readme)
        self.assertIn("Do not mark Issue #3 complete", readme)

    def test_issue_acceptance_requires_real_cross_ecosystem_and_agent_evidence(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("Black-box conformance runs across >=3 ecosystems", readme)
        self.assertIn("Agent traces, token/tool-call/cost measurements", readme)
        self.assertIn("Not yet run", readme)


if __name__ == "__main__":
    unittest.main()
