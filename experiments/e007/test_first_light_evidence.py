from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

EVIDENCE = Path(__file__).parent / "results" / "first-light-2026-11-18"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


class FirstLightEvidenceTests(unittest.TestCase):
    def test_preserved_raw_files_match_source_sha256(self):
        for line in (EVIDENCE / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            expected, filename = line.split(maxsplit=1)
            actual = hashlib.sha256((EVIDENCE / filename.strip()).read_bytes()).hexdigest()
            self.assertEqual(actual, expected, filename)

    def test_failure_is_repeated_unknown_operation_not_prefill(self):
        run = json.loads((EVIDENCE / "run.json").read_text(encoding="utf-8"))
        provenance = json.loads((EVIDENCE / "provenance.json").read_text(encoding="utf-8"))
        trace = read_jsonl(EVIDENCE / "tool-trace.jsonl")
        self.assertEqual(run["failure"], "AgentRunError:repeated_invalid_tool_call")
        self.assertEqual(run["input_tokens"], 8735)
        self.assertEqual(run["output_tokens"], 159)
        self.assertEqual(run["tool_calls"], 3)
        self.assertEqual([event["response"]["diagnostics"][0]["code"] for event in trace[1:]], [
            "OPERATION_NOT_FOUND", "OPERATION_NOT_FOUND"
        ])
        self.assertEqual(trace[1]["request"], trace[2]["request"])
        self.assertFalse(provenance["classification"]["prefill_or_context_failure_demonstrated"])
        self.assertFalse(provenance["classification"]["compaction_enablement_justified"])

    def test_prompt_state_shows_compact_ledger_and_apply_disabled(self):
        states = read_jsonl(EVIDENCE / "prompt-states.jsonl")
        self.assertEqual(len(states), 3)
        self.assertEqual(states[0]["kind"], "initial_session_surface")
        self.assertEqual(states[1]["kind"], "gateway_state_ledger")
        self.assertEqual(states[2]["kind"], "gateway_state_ledger")
        tools = states[0]["state"]["session_surface"]["tools"]
        apply_tool = next(tool for tool in tools if tool["name"] == "service.apply")
        self.assertEqual(apply_tool["mode"], "disabled")

    def test_provider_usage_is_below_per_request_and_run_budgets(self):
        responses = read_jsonl(EVIDENCE / "provider-responses.jsonl")
        run = json.loads((EVIDENCE / "run.json").read_text(encoding="utf-8"))
        provenance = json.loads((EVIDENCE / "provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(len(responses), 3)
        self.assertEqual([item["prompt_eval_count"] for item in responses], [2690, 2993, 3052])
        self.assertEqual([item["eval_count"] for item in responses], [45, 57, 57])
        self.assertLess(run["input_tokens"], provenance["model"]["max_input_tokens"])
        self.assertLess(run["output_tokens"], provenance["model"]["max_output_tokens"])
        self.assertLess(run["output_tokens"], provenance["model"]["num_predict"])
        self.assertLess(run["duration_ms"] / 1000, provenance["model"]["max_wall_seconds"])
        self.assertEqual(provenance["prefill"]["context_limit"], provenance["model"]["context"])

    def test_no_proposal_validation_plan_or_apply_was_reached(self):
        trace = read_jsonl(EVIDENCE / "tool-trace.jsonl")
        tools = [event["request"]["tool"] for event in trace]
        self.assertEqual(tools, ["service.inspect", "service.inspect", "service.inspect"])
        self.assertNotIn("service.propose", tools)
        self.assertNotIn("service.validate", tools)
        self.assertNotIn("service.plan", tools)
        self.assertNotIn("service.apply", tools)


if __name__ == "__main__":
    unittest.main()
