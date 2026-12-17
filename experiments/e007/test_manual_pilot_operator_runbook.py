from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNBOOK = (ROOT / "manual-pilot-operator-runbook.md").read_text(encoding="utf-8")
DISPATCH = json.loads((ROOT / "dispatch-v2.json").read_text(encoding="utf-8"))


class ManualPilotRunbookTests(unittest.TestCase):
    def test_completed_forensic_and_response_capture_prerequisites_are_linked(self):
        self.assertIn("Issue #426", RUNBOOK)
        self.assertIn("pull/434", RUNBOOK)
        self.assertIn("42338b7915ea5247d60e5ad7c2892cedb5ef719a", RUNBOOK)
        self.assertIn("Issue #437", RUNBOOK)
        self.assertIn("pull/450", RUNBOOK)
        self.assertIn("ab26d905f63fd9afd73db63bb2884b583c62638d", RUNBOOK)
        self.assertIn("strongly correlated with the failure, not causally proven", RUNBOOK)

    def test_dispatch_requires_canonical_manual_workflow_and_exact_branch(self):
        self.assertIn("workflow_dispatch", RUNBOOK)
        self.assertIn("model_suite=e007", RUNBOOK)
        self.assertIn("research/reboot-core", RUNBOOK)
        self.assertIn("does not itself dispatch a workflow", RUNBOOK)
        self.assertIn("retired push-proxy route", RUNBOOK)

    def test_gateway_dispatch_has_a_correlatable_reserved_input(self):
        workflow = (ROOT.parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("run-name: ${{ (github.event_name == 'workflow_dispatch' && inputs.gateway_request_id) || github.run_id }}${{ github.event_name == 'workflow_dispatch' && inputs.gateway_request_id && ' ' || '' }}${{ github.workflow }}", workflow)
        self.assertIn("exact standalone interpolation", RUNBOOK)
        self.assertIn("gateway_request_id:", workflow)
        self.assertIn("Reserved correlation input; populated by the authorized Gateway.", workflow)

    def test_e007_dispatch_requires_the_authorized_gateway_actor(self):
        workflow = (ROOT.parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn('GITHUB_ACTOR" == "mojtaba-repository-automation[bot]', workflow)
        self.assertIn("GATEWAY_REQUEST_ID", workflow)
        self.assertIn("gateway-dispatch-auth:", workflow)
        self.assertIn("needs.gateway-dispatch-auth.result == 'success'", workflow)
        self.assertIn("inputs.model_suite != 'none'", workflow)
        self.assertIn("manual UI dispatch", RUNBOOK)

    def test_gateway_dispatch_instructions_match_the_correlated_workflow_contract(self):
        for marker in (
            "GH-001",
            '"workflow": "ci.yml"',
            '"ref": "research/reboot-core"',
            '"model_suite": "e007"',
            '"request_id_input": "gateway_request_id"',
            "GH-002",
        ):
            self.assertIn(marker, RUNBOOK)

    def test_frozen_a_to_d_manifest_and_no_apply_are_unchanged(self):
        self.assertEqual(DISPATCH["status"], "ready_for_manual_dispatch")
        self.assertEqual(DISPATCH["model_id"], "qwen3:8b")
        self.assertEqual(DISPATCH["execution_order"], ["A", "D", "B", "C"])
        self.assertEqual(DISPATCH["randomization_seed"], 20261212)
        self.assertEqual(DISPATCH["agent_protocol_version"], "e009-next-actions-advisory-v1")
        self.assertEqual(DISPATCH["no_apply"], True)
        self.assertEqual(DISPATCH["model_settings"], {
            "arm": "upfront",
            "temperature": 0,
            "top_p": 1,
            "seed": 42,
            "num_ctx": 16384,
            "num_predict": 2048,
            "max_input_tokens": 120000,
            "max_output_tokens": 6000,
            "max_tool_calls": 20,
            "max_wall_seconds": 3000,
        })
        self.assertEqual(len(DISPATCH["cases"]), 4)


if __name__ == "__main__":
    unittest.main()
