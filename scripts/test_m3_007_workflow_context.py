from pathlib import Path
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "m3-007-alternative-models.yml"


class M3007WorkflowContextTests(unittest.TestCase):
    def test_job_level_paths_use_context_available_in_job_env(self):
        lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
        cohort_start = lines.index("  cohort:")
        env_start = lines.index("    env:", cohort_start)
        steps_start = lines.index("    steps:", env_start)
        job_env = "\n".join(lines[env_start:steps_start])
        self.assertIn("${{ github.workspace }}/.runner-temp/m3-007-models", job_env)
        self.assertIn("${{ github.workspace }}/.runner-temp/m3-007-details", job_env)
        self.assertIn("${{ github.workspace }}/.runner-temp/m3-007-output", job_env)
        self.assertNotIn("${{ runner.temp }}", job_env)

    def test_output_artifact_paths_match_job_output_directory(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertGreaterEqual(
            text.count("${{ github.workspace }}/.runner-temp/m3-007-output/"),
            3,
        )


if __name__ == "__main__":
    unittest.main()
