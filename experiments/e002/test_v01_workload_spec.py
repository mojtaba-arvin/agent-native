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
            "idempotency_reservation_if_required",
            "handler_execution_if_reservation_owner",
            "single_durable_audit", "response",
        ])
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

    def test_idempotency_reservation_and_handler_share_one_atomic_transaction(self):
        contract = self.spec["idempotency_execution"]
        self.assertEqual(
            contract["required_for_operations"],
            ["items.create", "jobs.submit", "jobs.cancel"],
        )
        self.assertEqual(
            contract["key_scope"],
            ["authenticated_tenant_id", "operation_id", "idempotency_key"],
        )
        self.assertIn("ON CONFLICT DO NOTHING", contract["reservation"]["statement_semantics"])
        self.assertEqual(
            contract["reservation"]["unique_constraint"],
            ["authenticated_tenant_id", "operation_id", "idempotency_key"],
        )
        self.assertIn(
            "idempotency_reservation",
            contract["owner_path"]["atomic_commit"],
        )
        self.assertEqual(contract["owner_path"]["handler_invocations"], 1)
        self.assertIn(
            "transaction-bound",
            contract["owner_path"]["handler_effects"],
        )
        stages = [item["stage"] for item in self.spec["lifecycle"]]
        self.assertLess(stages.index("idempotency_reservation"), stages.index("handler_execution"))
        handler = next(item for item in self.spec["lifecycle"] if item["stage"] == "handler_execution")
        self.assertIn("reservation_owner == true", handler["condition"])

    def test_replay_and_digest_conflict_never_invoke_handler(self):
        contract = self.spec["idempotency_execution"]
        replay = contract["replay_path"]
        self.assertEqual(replay["handler_invocations"], 0)
        self.assertEqual(replay["business_mutations"], 0)
        self.assertIn("original_result", replay["same_digest"])
        self.assertIn("409_CONFLICT", replay["different_digest"])
        self.assertIn("without_handler_execution", replay["different_digest"])
        self.assertIn("replay", replay["audit"])
        outcomes = {item["case"]: item for item in self.spec["outcomes"]}
        self.assertEqual(outcomes["idempotency_replay"]["execution_outcome"], "not_executed")
        self.assertEqual(outcomes["idempotency_replay"]["handler_invocations"], 0)
        self.assertEqual(outcomes["idempotency_key_reused_with_different_request"]["http_status"], 409)
        self.assertEqual(
            outcomes["idempotency_key_reused_with_different_request"]["handler_invocations"],
            0,
        )
        self.assertIn("replayed", self.spec["request_state_schema"]["admission_outcome"])
        self.assertIn(
            "rejected_idempotency_conflict",
            self.spec["request_state_schema"]["admission_outcome"],
        )

    def test_stored_http_response_and_tenant_resource_guard_are_normative(self):
        contract = self.spec["idempotency_execution"]
        stored = contract["stored_http_response"]
        self.assertEqual(stored["table"], "e002_v01_idempotency_results")
        self.assertEqual(
            stored["primary_key"],
            ["tenant_id", "operation_id", "idempotency_key"],
        )
        self.assertIn("response_status", stored["stored_fields"])
        self.assertIn("response_body_json", stored["stored_fields"])
        tenant_cases = {item["case"]: item for item in self.spec["tenant_and_denial_cases"]}
        mismatch = tenant_cases["resource_owner_tenant_mismatch"]
        self.assertEqual(mismatch["authz_reason_code"], "TENANT_MISMATCH")
        self.assertEqual(mismatch["http_status"], 403)
        self.assertEqual(mismatch["execution_outcome"], "not_executed")
        tables = {item["name"]: item for item in self.spec["storage_tables"]}
        self.assertTrue(tables["e002_v01_idempotency_results"]["immutable"])
        self.assertTrue(tables["e002_v01_audit"]["append_only"])
        self.assertTrue(self.spec["production_wiring"]["fail_closed_if_required_environment_missing"])

    def test_idempotency_crash_recovery_and_cross_candidate_parity_are_explicit(self):
        contract = self.spec["idempotency_execution"]
        self.assertIn("rollback", contract["crash_recovery"]["before_commit"])
        self.assertIn("replays", contract["crash_recovery"]["after_commit_before_response"])
        self.assertIn("Rust and Go", contract["cross_candidate_requirement"])
        self.assertIn(
            "idempotency_reservation_precedes_handler_execution",
            self.spec["fault_contract"]["invariants"],
        )

    def test_seven_operations_and_no_scoring_or_candidate_selection(self):
        self.assertEqual(len(self.spec["operations"]), 7)
        self.assertFalse(self.spec["decisions"]["scoring"])
        self.assertFalse(self.spec["decisions"]["comparison"])
        self.assertFalse(self.spec["decisions"]["winner_selection"])


    def test_idempotency_reservation_sql_and_audit_outcomes_are_explicit(self):
        contract = self.spec["idempotency_execution"]
        self.assertIn(
            "INSERT idempotency reservation ON CONFLICT DO NOTHING",
            contract["reservation"]["statement_semantics"],
        )
        self.assertEqual(
            self.spec["audit_record_schema"]["required_fields"]["admission_outcome"][-2:],
            ["replayed", "rejected_idempotency_conflict"],
        )


if __name__ == "__main__":
    unittest.main()
