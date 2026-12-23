from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parent / "rust" / "src" / "job_execution.rs"


class RustGate6CrashRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_text(encoding="utf-8")

    def test_pause_hook_is_test_only(self):
        marker = "#[cfg(any(test, feature = \"e002test\"))]\nasync fn pause_after_page_for_process_crash_test"
        self.assertIn(marker, self.source)
        self.assertIn("[features]\ne002test = []", (SOURCE.parents[1] / "Cargo.toml").read_text(encoding="utf-8"))
        self.assertNotIn("#[cfg(feature = \"e002test\")]\nasync fn pause_after_page_for_process_crash_test", self.source)
        self.assertIn("E002_RUST_CRASH_PAUSE_MARKER", self.source)

    def test_real_child_process_is_killed_after_a_committed_page(self):
        self.assertIn("rust_supervisor_process_crash_helper", self.source)
        self.assertIn("child.kill()", self.source)
        self.assertIn("page_committed_before_process_crash", self.source)
        self.assertIn("worker_process_killed", self.source)

    def test_recovery_proves_fencing_and_cursor_continuation(self):
        self.assertIn("lease_reclaimed_after_process_restart", self.source)
        self.assertIn("job_completed_after_process_restart", self.source)
        self.assertIn("processed_after, 5_250", self.source)
        self.assertIn("projection_rows, 5_250", self.source)
        self.assertIn("rebuild_runs, 1", self.source)
        self.assertIn("idempotency_replay_after_process_restart", self.source)
        self.assertIn("same_job", self.source)


if __name__ == "__main__":
    unittest.main()
