from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from runner import run_generator, runner_exit_code


class RunnerCIRehearsalTests(unittest.TestCase):
    def test_ci_rehearsal_preserves_nonzero_generator_result(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "generator"
            output.mkdir()
            (output / "summary.json").write_text(
                json.dumps({"counters": {"offered": 10, "completed": 9, "rejected": 1}}),
                encoding="utf-8",
            )
            completed = subprocess.CompletedProcess(
                args=["openloop"], returncode=1, stdout="unexpected_status:429:expected:200"
            )
            with patch("runner.subprocess.run", return_value=completed):
                summary = run_generator(
                    Path("/bin/openloop"),
                    Path("/tmp/schedule.json"),
                    Path("/tmp/fixtures.json"),
                    "http://127.0.0.1:8080",
                    output,
                    100,
                    32,
                    allow_nonzero=True,
                )

        self.assertEqual(summary["generator_exit_code"], 1)
        self.assertEqual(summary["generator_log_tail"], "unexpected_status:429:expected:200")
        self.assertEqual(summary["counters"]["rejected"], 1)

    def test_non_ci_run_still_fails_fast_on_nonzero_generator(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "generator"
            output.mkdir()
            (output / "summary.json").write_text(
                json.dumps({"counters": {"rejected": 1}}), encoding="utf-8"
            )
            completed = subprocess.CompletedProcess(
                args=["openloop"], returncode=1, stdout="generator failed"
            )
            with patch("runner.subprocess.run", return_value=completed):
                with self.assertRaisesRegex(RuntimeError, "open_loop_generator_failed"):
                    run_generator(
                        Path("/bin/openloop"),
                        Path("/tmp/schedule.json"),
                        Path("/tmp/fixtures.json"),
                        "http://127.0.0.1:8080",
                        output,
                        100,
                        32,
                        allow_nonzero=False,
                    )

    def test_ci_rehearsal_requires_a_structural_summary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "generator"
            completed = subprocess.CompletedProcess(
                args=["openloop"], returncode=1, stdout="summary missing"
            )
            with patch("runner.subprocess.run", return_value=completed):
                with self.assertRaisesRegex(RuntimeError, "open_loop_generator_summary_missing"):
                    run_generator(
                        Path("/bin/openloop"),
                        Path("/tmp/schedule.json"),
                        Path("/tmp/fixtures.json"),
                        "http://127.0.0.1:8080",
                        output,
                        100,
                        32,
                        allow_nonzero=True,
                    )

    def test_ci_rehearsal_returns_to_harness_without_erasing_failure(self) -> None:
        failures = ["open_loop_generator_failed:1", "unexpected_status:429"]
        self.assertEqual(runner_exit_code(failures, ci_rehearsal=True), 0)
        self.assertEqual(failures, ["open_loop_generator_failed:1", "unexpected_status:429"])
        self.assertEqual(runner_exit_code(failures, ci_rehearsal=False), 1)
        self.assertEqual(runner_exit_code([], ci_rehearsal=False), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
