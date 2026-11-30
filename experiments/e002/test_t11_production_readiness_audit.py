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

    def test_database_network_and_credential_gaps_remain_explicit(self):
        for term in ("row-level security", "least-privilege", "tls", "rotation"):
            with self.subTest(report_term=term):
                self.assertIn(term, self.report)
        for term in ("postgresql rls", "least-privilege", "tls", "rotation"):
            with self.subTest(research_term=term):
                self.assertIn(term, self.research)

    def test_recovery_delivery_capacity_and_independent_assurance_gaps_remain(self):
        for term in ("backup", "rpo/rto", "outbox", "capacity", "independent penetration test"):
            with self.subTest(report_term=term):
                self.assertIn(term, self.report)
        for term in ("backup", "rpo/rto", "outbox", "capacity", "independent deployment-specific security assessment"):
            with self.subTest(research_term=term):
                self.assertIn(term, self.research)


if __name__ == "__main__":
    unittest.main()
