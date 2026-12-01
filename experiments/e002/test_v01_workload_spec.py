from __future__ import annotations

import json
import unittest
from pathlib import Path

SPEC_PATH = Path(__file__).with_name("v01-rust-go-control-plane.json")


class V01WorkloadSpecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))

    def test_scope_and_historical_authority_are_explicit(self):
        spec = self.spec
        self.assertEqual(spec["issue"], 483)
        self.assertEqual(spec["status"], "proposed")
        self.assertEqual(spec["candidates"], ["rust-tokio-hyper", "go-net-http"])
        self.assertEqual(spec["metadata"]["semantic_authority"], "this_spec")
        self.assertIn("docs/T02_SLO_AND_RUNTIME.md#3", spec["metadata"]["supersedes"])
        self.assertIn("experiments/e009/kernel.py", spec["metadata"]["historical_evidence"])
        self.assertTrue(spec["metadata"]["historical_sources_are_non_normative"])

    def test_registered_mix_and_deterministic_cycle_are_exact(self):
        self.assertEqual(self.spec["workload_mix_percent"], {
            "authorized_read": 60,
            "validate_plan": 20,
            "durable_job_admission": 10,
            "expected_denial": 10,
        })
        self.assertEqual(self.spec["deterministic_schedule"]["cycle_counts"], {
            "authorized_read": 6,
            "validate_plan": 2,
            "durable_job_admission": 1,
            "expected_denial": 1,
        })
        self.assertEqual(
            self.spec["deterministic_schedule"]["expected_denial_variants"],
            ["missing_capability", "tenant_mismatch"],
        )

    def test_protocol_owner_lifecycle_order_and_audit_gate_are_normative(self):
        decisions = self.spec["decisions"]
        self.assertEqual(decisions["request_stage_order"], [
            "bounded_parse", "principal_resolution", "authorization", "validation",
            "idempotency_reservation_if_required", "handler_execution_if_reservation_owner",
            "single_durable_audit", "response",
        ])
        self.assertEqual(
            self.spec["audit_record_schema"]["required_fields"]["admission_outcome"][-2:],
            ["replayed", "rejected_idempotency_conflict"],
        )
        self.assertIn(
            "INSERT idempotency reservation ON CONFLICT DO NOTHING",
            self.spec["idempotency_execution"]["reservation"]["statement_semantics"],
        )
        self.assertTrue(decisions["authorization_before_validation"])
        self.assertEqual(decisions["authorization_default"], "deny")
        self.assertTrue(decisions["authorization_failure_mode"] == "fail_closed")
        self.assertEqual(decisions["audit_record_count_per_request"], 1)
        self.assertTrue(decisions["audit_after_validation_and_handler_outcome"])
        self.assertTrue(decisions["audit_before_response"])
        self.assertTrue(decisions["successful_response_without_committed_audit_forbidden"])

    def test_request_state_and_outcome_contract_cover_failure_boundaries(self):
        schema = self.spec["request_state_schema"]
        for field in (
            "request_id", "principal_id", "route", "authz_decision",
            "validation_result", "admission_outcome", "execution_outcome",
            "audit_written_at",
        ):
            self.assertIn(field, schema)
        outcomes = self.spec["outcomes"]
        self.assertGreaterEqual(len(outcomes), 6)
        self.assertTrue(any(item.get("admission_outcome") == "rejected_validation" for item in outcomes))
        self.assertTrue(any(item.get("error_code") == "AUDIT_UNAVAILABLE" for item in outcomes))

    def test_seven_operations_and_no_scoring_or_candidate_selection(self):
        self.assertEqual(len(self.spec["operations"]), 7)
        self.assertFalse(self.spec["decisions"]["scoring"])
        self.assertFalse(self.spec["decisions"]["comparison"])
        self.assertFalse(self.spec["decisions"]["winner_selection"])


if __name__ == "__main__":
    unittest.main()
