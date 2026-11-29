from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from analyze_post_proposal_failures import analyze_artifact


def write_artifact(path: Path, *, result: dict, run: dict, trace: list[dict], log: str) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("run/result.json", json.dumps(result))
        archive.writestr("run/run.json", json.dumps(run))
        archive.writestr("run/tool-trace.jsonl", "".join(json.dumps(row) + "\n" for row in trace))
        archive.writestr("run/provider-responses.jsonl", json.dumps({"done": True}) + "\n")
        archive.writestr("run/ollama-serve.log", log)


class PostProposalAnalysisTests(unittest.TestCase):
    def test_accepted_proposal_without_validation_is_not_task_acceptance(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "artifact.zip"
            trace = [{
                "sequence": 1,
                "request": {"tool": "service.propose", "arguments": {"ir": {}}},
                "response": {"ok": True, "diagnostics": [], "result": {"change_set_id": "a" * 64}},
            }]
            write_artifact(path, result={
                "eval_run_id": "run-1800",
                "budget": {"actual": {"wall_seconds": 1800.116}, "limits": {"max_total_wall_seconds": 1800}},
                "failure_classes": {"provider_transport_failure": 1},
                "source": {"revision": "c" * 40},
            }, run={"run_id": "run-1"}, trace=trace, log=(
                "slot operator(): task.n_tokens = 7734\n"
                "prompt processing, n_tokens = 1024, progress = 0.23, t = 50.97 s / 20.09 tokens per second\n"
                "prompt processing, n_tokens = 4096, progress = 0.63, t = 240.39 s / 17.04 tokens per second\n"
                "[GIN] | 500 | POST /api/chat\n"
            ))
            report = analyze_artifact(path)
        self.assertEqual(report["classification"], "proposal_accepted_then_wall_deadline")
        self.assertEqual(report["accepted_proposal_change_set_ids"], ["a" * 64])
        self.assertEqual(report["validation_calls"], 0)
        self.assertEqual(report["plan_calls"], 0)
        self.assertEqual(report["apply_calls"], 0)
        self.assertEqual(report["ollama_log"]["prompt_token_targets"], [7734])
        self.assertEqual(report["ollama_log"]["max_generated_tokens_observed"], None)

    def test_repeated_empty_inspect_is_not_misclassified_as_timeout(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "artifact.zip"
            trace = [
                {"sequence": 1, "request": {"tool": "service.inspect", "arguments": {}},
                 "response": {"ok": False, "diagnostics": [{"code": "ARGUMENTS_REQUIRED"}], "result": None}},
                {"sequence": 2, "request": {"tool": "service.inspect", "arguments": {}},
                 "response": {"ok": False, "diagnostics": [{"code": "ARGUMENTS_REQUIRED"}], "result": None}},
            ]
            write_artifact(path, result={
                "eval_run_id": "run-3000",
                "budget": {"actual": {"wall_seconds": 267.785}, "limits": {"max_total_wall_seconds": 3000}},
                "failure_classes": {"repeated_invalid_tool_call": 1},
                "source": {"revision": "d" * 40},
            }, run={"run_id": "run-2"}, trace=trace, log="")
            report = analyze_artifact(path)
        self.assertEqual(report["classification"], "repeated_invalid_tool_call")
        self.assertEqual(report["actual_budget"]["wall_seconds"], 267.785)
        self.assertEqual(report["validation_calls"], 0)

    def test_generation_cap_and_http_500_are_reported_as_observations_not_oom(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "artifact.zip"
            trace = [{
                "sequence": 1,
                "request": {"tool": "service.propose", "arguments": {}},
                "response": {"ok": False, "diagnostics": [{"code": "ARGUMENTS_REQUIRED"}], "result": None},
            }]
            write_artifact(path, result={
                "eval_run_id": "run-diag",
                "budget": {"actual": {"wall_seconds": 1828.776}, "limits": {"max_total_wall_seconds": 3000}},
                "failure_classes": {"provider_http_500": 1},
                "source": {"revision": "e" * 40},
            }, run={"run_id": "run-3"}, trace=trace, log=(
                "slot print_timing: n_gen = 2048\n[GIN] | 500 | POST /api/chat\n"
            ))
            report = analyze_artifact(path)
        self.assertEqual(report["classification"], "provider_http_500_at_2048_generation_boundary")
        self.assertEqual(report["ollama_log"]["max_generated_tokens_observed"], 2048)
        self.assertFalse(report["ollama_log"]["oom_marker_present"])


if __name__ == "__main__":
    unittest.main()
