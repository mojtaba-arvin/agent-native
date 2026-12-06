from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
GO = ROOT / "experiments" / "e002" / "go"
JOB_EXECUTION = GO / "job_execution.go"
PRODUCTION_HOOK = GO / "job_execution_testhooks.go"
CRASH_HOOK = GO / "job_execution_crash_testhooks.go"
CRASH_TEST = GO / "job_execution_crash_recovery_test.go"
WORKFLOW = ROOT / ".github" / "workflows" / "e002-go-gate6.yml"


class GoGate6CrashRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.job_execution = JOB_EXECUTION.read_text(encoding="utf-8")
        cls.production_hook = PRODUCTION_HOOK.read_text(encoding="utf-8")
        cls.crash_hook = CRASH_HOOK.read_text(encoding="utf-8")
        cls.crash_test = CRASH_TEST.read_text(encoding="utf-8")
        cls.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_process_pause_hook_is_only_active_in_tagged_test_build(self):
        self.assertIn("//go:build !e002test", self.production_hook)
        self.assertNotIn("os.Getenv", self.production_hook)
        self.assertIn("//go:build e002test", self.crash_hook)
        self.assertIn("E002_GO_CRASH_PAUSE_MARKER", self.crash_hook)
        self.assertIn("pauseGoSupervisorAfterPageForProcessCrashTest()", self.job_execution)
        page_call = self.job_execution.index("RunItemsRebuildPage")
        pause_call = self.job_execution.index("pauseGoSupervisorAfterPageForProcessCrashTest()")
        progress_call = self.job_execution.index("supervisor.observability.markProgress()")
        self.assertLess(page_call, pause_call)
        self.assertLess(pause_call, progress_call)

    def test_real_child_process_is_killed_after_a_committed_page(self):
        for marker in (
            "TestGoSupervisorProcessCrashHelper",
            "TestGoSupervisorProcessCrashRecovery",
            "exec.Command(os.Args[0]",
            "E002_GO_CRASH_PAUSE_MARKER=",
            "child.Process.Kill()",
            "page-committed",
            "page_committed_before_process_crash",
            "worker_process_killed",
            "crashed_worker_lease_expired",
            "lease_reclaimed_after_process_restart",
            "job_completed_after_process_restart",
            "idempotency_replay_after_process_restart",
        ):
            self.assertIn(marker, self.crash_test)

    def test_recovery_checks_generation_cursor_and_single_effects(self):
        for marker in (
            "generationBefore+1",
            "attemptsBefore+1",
            "processedAfter != 5_250",
            "projectionRows != 5_250",
            "jobs != 1",
            "outbox != 1",
            "delivered != 1",
            "rebuildRuns != 1",
            "workerResults != 1",
            "replayedJobID != jobID",
        ):
            self.assertIn(marker, self.crash_test)

    def test_workflow_pins_source_postgres_and_lifecycle_manifest(self):
        for marker in (
            "postgres:16.4",
            'go-version: "1.23.12"',
            "ref: ${{ env.SOURCE_SHA }}",
            "test_gate6_go_crash_recovery.py",
            "go test -tags e002test",
            "lifecycle_evidence.py manifest",
            '--source-sha "$SOURCE_SHA"',
            "--require-test go_supervisor_process_crash_recovery",
            "e002-go-gate6-${{ env.SOURCE_SHA }}",
            "retention-days: 90",
        ):
            self.assertIn(marker, self.workflow)


if __name__ == "__main__":
    unittest.main()
