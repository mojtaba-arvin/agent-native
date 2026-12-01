"""Regression tests for the normative E-002 v0.1 job supervisor design."""

from pathlib import Path
import unittest


CONTRACT = (
    Path(__file__).resolve().parents[2]
    / "research"
    / "e002-rust-job-supervisor.md"
)


class RustJobSupervisorContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = CONTRACT.read_text(encoding="utf-8")

    def test_claims_are_leased_and_fenced(self):
        self.assertIn("FOR UPDATE SKIP LOCKED", self.text)
        self.assertIn("bounded lease", self.text)
        self.assertIn("monotonically increasing lease token", self.text)
        self.assertIn("fenced by event ID, worker identity, and lease token", self.text)

    def test_only_server_authored_allowlisted_operations_execute(self):
        self.assertIn("server-owned allowlisted operation", self.text)
        self.assertIn("Request payloads are data, not code or command lines", self.text)
        self.assertIn("no arbitrary shell, network, or plugin capability", self.text)

    def test_handle_registration_precedes_execution_and_stop_ack(self):
        self.assertIn("before the executor starts", self.text)
        self.assertIn("waits for the execution future to finish", self.text)
        self.assertIn("only then acknowledges the stop command", self.text)

    def test_stale_workers_and_restart_cannot_forge_terminal_state(self):
        self.assertIn("A stale worker cannot complete a job", self.text)
        self.assertIn("cancellation-requested jobs are never restarted as ordinary work", self.text)
        self.assertIn("never writes a cancelled/completed state without the corresponding terminal evidence", self.text)

    def test_postgres_test_plan_covers_reclaim_cancel_and_shutdown(self):
        for required in (
            "concurrent claims",
            "lease renewal",
            "lease expiry/reclaim with higher fencing tokens",
            "stale completion rejection",
            "cancellation before and during execution",
            "shutdown",
            "restart without false terminal acknowledgement",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.text)


if __name__ == "__main__":
    unittest.main()
