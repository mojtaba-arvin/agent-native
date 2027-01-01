from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
RUN_ID = "#52267978922"
IMAGE_DIGEST = (
    "sha256:0b946409cd1d5ee6e3f238873b74169bcd511dce712422bfab998f85c1a50aeb"
)


class PublicPreflightDocumentationTests(unittest.TestCase):
    def read(self, relative_path: str) -> str:
        return (ROOT / relative_path).read_text(encoding="utf-8")

    def test_owner_setup_records_public_image_and_nonqualification_boundary(self):
        text = self.read("experiments/e007/evaluator/OWNER_SETUP.md")
        self.assertIn(RUN_ID, text)
        self.assertIn(IMAGE_DIGEST, text)
        self.assertIn("qualification_eligible=false", text)
        self.assertIn("execution_allowed=false", text)
        self.assertIn("model_or_cohort_dispatched=false", text)
        self.assertIn("no_apply=true", text)
        self.assertNotIn("one-time visibility setting must be changed", text)

    def test_m3_preflight_keeps_synthetic_evidence_nonqualifying(self):
        text = self.read("research/M3_PREFLIGHT.md")
        self.assertIn(RUN_ID, text)
        self.assertIn("qualification_eligible=false", text)
        self.assertIn("status=draft", text)
        self.assertIn("preregistered=false", text)
        self.assertIn("execution_allowed=false", text)

    def test_dispatch_contract_records_anonymous_pull_and_private_custody(self):
        text = self.read("experiments/e007/hidden-oracle-dispatch-contract.md")
        self.assertIn(RUN_ID, text)
        self.assertIn(IMAGE_DIGEST, text)
        self.assertIn("anonymously pulled", text)
        self.assertIn("private tmpfs", text)
        self.assertIn("model_or_cohort_dispatched=false", text)
        self.assertNotIn("preflight is pending the current PR", text)

    def test_readme_distinguishes_preflight_from_real_agent_cohort(self):
        text = self.read("experiments/e007/README.md")
        self.assertIn("## Current status — 1 January 2027", text)
        self.assertIn("## Historical status — 12 December 2026", text)
        self.assertIn(RUN_ID, text)
        self.assertIn("no agent task or model was executed by this preflight", text)
        self.assertIn("M3 qualification remains separately gated", text)

    def test_postgres_reference_contract_does_not_overclaim_sandbox_or_cohort_acceptance(self):
        text = self.read("experiments/e007/ORACLE_ISOLATION.md")
        self.assertIn(RUN_ID, text)
        self.assertIn("not a completed E-007 agent cohort", text)
        self.assertIn("not a sandbox", text)
        self.assertIn("PostgreSQL is the authoritative private reference-data store", text)
        self.assertIn("No Oracle Database, separate Oracle service", text)
        self.assertIn("no database route or credential", text)
        self.assertIn("M3 qualification dataset", text)


if __name__ == "__main__":
    unittest.main()
