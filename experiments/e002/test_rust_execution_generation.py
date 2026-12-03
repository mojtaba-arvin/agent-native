import re
import unittest
from pathlib import Path


class RustExecutionGenerationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (Path(__file__).parent / "rust" / "src" / "storage.rs").read_text()

    def test_schema_persists_independent_generation_and_attempt_count(self):
        self.assertIn("execution_generation BIGINT NOT NULL DEFAULT 0", self.source)
        self.assertIn("attempt_count BIGINT NOT NULL DEFAULT 0", self.source)

    def test_claim_and_reclaim_advance_both_counters_atomically(self):
        self.assertIn(
            "execution_generation=execution_generation+1,attempt_count=attempt_count+1",
            self.source,
        )
        self.assertIn("RETURNING execution_generation", self.source)

    def test_renewal_and_terminal_commit_require_current_generation(self):
        self.assertGreaterEqual(self.source.count("j.execution_generation=$6"), 2)
        self.assertIn(
            "execution_generation=$4 AND state='running'",
            self.source,
        )

    def test_postgres_regression_covers_new_lease_with_stale_generation(self):
        self.assertRegex(
            self.source,
            r"renew_job_lease\\(\\s*&event_id,\\s*\\"tenant-a\\",\\s*\\"worker-b\\",\\s*reclaimed\\[0\\]\\.event\\.lease_token,\\s*first\\[0\\]\\.execution_generation",
        )
        self.assertIn("assert_eq!(attempts, 2)", self.source)
        self.assertIn("reclaimed[0].execution_generation > first[0].execution_generation", self.source)


if __name__ == "__main__":
    unittest.main()
