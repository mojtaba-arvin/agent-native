from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
TEST_KEY = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"


class E002BenchmarkWorkflowTests(unittest.TestCase):
    def test_explicit_matrix_uses_deterministic_ci_only_identity_key(self):
        benchmark = WORKFLOW.split("  benchmark:", 1)[1].split(
            "  performance-confirmation:", 1
        )[0]
        matrix_step = benchmark.split(
            "- name: Run randomized ten-repetition performance matrix", 1
        )[1].split("- uses: actions/upload-artifact@v4", 1)[0]

        self.assertIn("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX:", matrix_step)
        self.assertIn(TEST_KEY, matrix_step)
        self.assertNotIn("${{ secrets.", matrix_step)
        self.assertEqual(WORKFLOW.count(TEST_KEY), 1)
        self.assertIn("image: postgres:16.4", benchmark)
        self.assertIn("POSTGRES_DB: agent_native", benchmark)
        self.assertIn(
            "AGENT_NATIVE_E002_POSTGRES_DSN: postgresql://postgres:postgres@localhost:5432/agent_native",
            benchmark,
        )

    def test_capacity_confirmation_remains_a_separate_explicit_lane(self):
        benchmark = WORKFLOW.split("  benchmark:", 1)[1].split(
            "  performance-confirmation:", 1
        )[0]
        confirmation = WORKFLOW.split("  performance-confirmation:", 1)[1].split(
            "  lockfiles:", 1
        )[0]

        self.assertIn("inputs.run_benchmark_matrix", benchmark)
        self.assertIn("inputs.run_e009_performance_confirmation", confirmation)
        self.assertIn("default: false", WORKFLOW.split("run_e009_performance_confirmation:", 1)[1].split("model_suite:", 1)[0])


if __name__ == "__main__":
    unittest.main()
