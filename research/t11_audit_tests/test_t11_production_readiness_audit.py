from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "T11_PRODUCTION_CORE_READINESS_AUDIT.md"
RESEARCH = ROOT / "research" / "t11-production-readiness-audit.md"


class T11ProductionReadinessAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = REPORT.read_text(encoding="utf-8").lower()
        cls.research = RESEARCH.read_text(encoding="utf-8").lower()

    def test_implementation_completion_is_not_production_readiness(self):
        self.assertIn("production readiness is **not established**", self.report)
        self.assertIn("do not describe the resulting service as production-ready", self.report)
        self.assertIn("readiness is not established", self.research)
        self.assertIn("no production execution", self.research)
        self.assertIn("no production execution, deployment, operational acceptance, or security certification is claimed", self.research)

    def test_historical_implementation_provenance_is_exact_and_source_backed(self):
        for evidence in (
            "pull/160",
            "pull/161",
            "pull/162",
            "0488a72e4c7503195ff42e95685b5b1f92c90502",
            "d6d9dce57bbb5911599a0b19368f6e91e6aa1e65",
            "909541f249c87778c3616a0a3c4ef5f81ef63eda",
            "0c63e073813b1356d643bb75510525b5e3bf80d2",
            "src/agent_native/postgres.py",
            "tests/test_production_core_postgres.py",
            "acceptance/t11.sh",
            "deploy/t18/readme.md",
        ):
            with self.subTest(evidence=evidence):
                self.assertIn(evidence, self.research)

    def test_database_network_and_credential_gaps_remain_explicit(self):
        for term in ("row-level security", "least-privilege", "tls", "rotation"):
            with self.subTest(report_term=term):
                self.assertIn(term, self.report)
        for term in ("postgresql rls", "least-privilege", "tls", "rotation"):
            with self.subTest(research_term=term):
                self.assertIn(term, self.research)

    def test_lifecycle_and_high_availability_gaps_remain_explicit(self):
        for term in ("connection pooling", "dependency-aware readiness", "failover", "ha", "restore drills"):
            with self.subTest(research_term=term):
                self.assertIn(term, self.research)
        for term in ("dependency-aware readiness", "connection pooling", "failover", "multi-node operation"):
            with self.subTest(report_term=term):
                self.assertIn(term, self.report)

    def test_recovery_delivery_capacity_and_independent_assurance_gaps_remain(self):
        for term in ("backup", "rpo/rto", "outbox", "capacity", "independent penetration test"):
            with self.subTest(report_term=term):
                self.assertIn(term, self.report)
        for term in ("backup", "rpo/rto", "outbox", "capacity", "independent deployment-specific security assessment"):
            with self.subTest(research_term=term):
                self.assertIn(term, self.research)


if __name__ == "__main__":
    unittest.main()
