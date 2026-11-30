"""Regression coverage for the T11 production-readiness research artifact."""

from pathlib import Path
import unittest


AUDIT = (
    Path(__file__).resolve().parents[1]
    / "T11_PRODUCTION_CORE_READINESS_AUDIT.md"
)


class T11ProductionReadinessAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = AUDIT.read_text(encoding="utf-8")
        cls.lower = cls.report.lower()

    def test_links_completed_implementation_to_exact_historical_evidence(self):
        for evidence in (
            "PR #162",
            "909541f249c87778c3616a0a3c4ef5f81ef63eda",
            "0c63e073813b1356d643bb75510525b5e3bf80d2",
        ):
            with self.subTest(evidence=evidence):
                self.assertIn(evidence, self.report)

    def test_all_production_qualification_blockers_remain_explicit(self):
        for evidence in (
            "no PostgreSQL RLS policy",
            "least-privilege",
            "TLS",
            "secret rotation",
            "backup/restore",
            "failover",
            "outbox",
            "single-process",
            "not a distributed scheduler",
            "disclaims a stable capacity/slo guarantee",
            "SLO",
            "independent penetration test",
        ):
            with self.subTest(evidence=evidence):
                self.assertIn(evidence.lower(), self.lower)

    def test_report_does_not_claim_production_qualification_or_certification(self):
        for statement in (
            "production readiness is **not established**",
            "production readiness:** not demonstrated",
            "no production deployment or operational acceptance is claimed",
            "static review is not certification",
        ):
            with self.subTest(statement=statement):
                self.assertIn(statement.lower(), self.lower)


if __name__ == "__main__":
    unittest.main()
