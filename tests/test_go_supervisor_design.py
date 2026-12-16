from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class GoSupervisorDesignTests(unittest.TestCase):
    def test_design_covers_shared_lifecycle_contract(self):
        design = (ROOT / "research/e002-go-job-supervisor.md").read_text(
            encoding="utf-8"
        )
        for required in (
            "FOR UPDATE SKIP LOCKED",
            "monotonically increasing fencing token",
            "server-authored operation",
            "generation-bound",
            "only after the executor confirms termination",
            "Crash/restart",
            "No exactly-once external side-effect guarantee",
            "Research issue: #565",
        ):
            with self.subTest(required=required):
                self.assertIn(required, design)


if __name__ == "__main__":
    unittest.main()
