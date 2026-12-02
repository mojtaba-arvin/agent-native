from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "experiments/e002/t02/PREREGISTRATION_TEMPLATE.md"


class T02PreregistrationTemplateTests(unittest.TestCase):
    def setUp(self):
        self.text = TEMPLATE.read_text(encoding="utf-8")

    def test_template_cannot_be_mistaken_for_authorized_preregistration(self):
        self.assertIn("DRAFT TEMPLATE — NOT A PREREGISTRATION", self.text)
        self.assertIn("NOT EXECUTABLE", self.text)
        self.assertIn("NOT AUTHORIZATION TO RUN THE COHORT", self.text)
        self.assertIn("the cohort remains **not dispatched**", self.text)

    def test_registered_workload_and_capacity_values_are_explicit(self):
        for expected in (
            "`100 requests/second`",
            "`32`",
            "`250`",
            "`5,000`",
            "`10`",
            "`1 vCPU`",
            "`1 GiB`",
            "`100 ms`",
            "`25 cgroup CPU-seconds / 5,000 completed requests`",
            "`10,000 resamples`",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)

    def test_host_database_generator_and_raw_evidence_are_required(self):
        for expected in (
            "Controlled service host",
            "PostgreSQL dependency",
            "Load-generator calibration",
            "Host fingerprint artifact",
            "Configuration SHA-256",
            "Calibration artifact SHA-256",
            "per-request trace",
            "cgroup `cpu.stat`",
            "memory.events",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.text)

    def test_protocol_and_decision_records_are_not_redefined(self):
        self.assertIn("D-0015 / D-0016", self.text)
        self.assertIn("D-0015 and D-0016 are unchanged", self.text)
        self.assertIn("docs/T02_SLO_AND_RUNTIME.md", self.text)
        self.assertIn("No GitHub-hosted runner or shared host", self.text)


if __name__ == "__main__":
    unittest.main()
