from __future__ import annotations

import sys
import unittest
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from v01_conformance import assert_black_box_conformant, assert_conformant, black_box_violations, violations
from v01_workload import generate_schedule, load_spec, plan_request

SPEC_FIXTURE = {
    "spec_version": "1.1.0",
    "operations": [{
        "id": "plan_operation",
        "method": "POST",
        "path": "/control/validate-plan",
        "inputs": [{"name": "operation_name"}, {"name": "base_revision"}],
    }],
    "workload_mix_percent": {
        "authorized_read": 60,
        "validate_plan": 20,
        "durable_job_admission": 10,
        "expected_denial": 10,
    },
    "deterministic_schedule": {
        "cycle_counts": {
            "authorized_read": 6,
            "validate_plan": 2,
            "durable_job_admission": 1,
            "expected_denial": 1,
        },
        "expected_denial_variants": ["missing_capability", "tenant_mismatch"],
    },
}


class V01WorkloadTests(unittest.TestCase):
    def test_default_spec_path_loads_the_merged_machine_contract(self):
        self.assertEqual(load_spec()["spec_id"], "agent-native.v0.1.rust-go.control-plane")
        self.assertEqual(len(generate_schedule(10, seed="merged-spec")), 10)

    def test_registered_5000_request_mix_and_denial_balance(self):
        schedule = generate_schedule(5000, seed="acceptance-seed", spec=SPEC_FIXTURE)
        self.assertEqual(Counter(item["request_class"] for item in schedule), {
            "authorized_read": 3000,
            "validate_plan": 1000,
            "durable_job_admission": 500,
            "expected_denial": 500,
        })
        denials = [item["denial_variant"] for item in schedule if item["request_class"] == "expected_denial"]
        self.assertEqual(denials.count("missing_capability"), 250)
        self.assertEqual(denials.count("tenant_mismatch"), 250)

    def test_plan_schedule_emits_exact_registered_request_fields(self):
        schedule = generate_schedule(10, seed="plan-contract", spec=SPEC_FIXTURE)
        plans = [item for item in schedule if item["request_class"] == "validate_plan"]
        self.assertEqual(len(plans), 2)
        for item in plans:
            self.assertEqual(item["method"], "POST")
            self.assertEqual(item["path"], "/control/validate-plan")
            self.assertEqual(set(item["body"]), {"operation_name", "base_revision"})
            self.assertEqual(item["body"]["operation_name"], "items.create")
            self.assertEqual(item["body"]["base_revision"], "1.1.0")

    def test_plan_request_accepts_an_explicit_source_revision(self):
        plan = plan_request(load_spec(), base_revision="abc123")
        self.assertEqual(plan["method"], "POST")
        self.assertEqual(plan["path"], "/control/validate-plan")
        self.assertEqual(plan["body"], {
            "operation_name": "items.create",
            "base_revision": "abc123",
        })

    def test_schedule_is_stable_for_same_seed_and_changes_for_other_seed(self):
        self.assertEqual(
            generate_schedule(100, seed="seed-a", spec=SPEC_FIXTURE),
            generate_schedule(100, seed="seed-a", spec=SPEC_FIXTURE),
        )
        self.assertNotEqual(
            generate_schedule(100, seed="seed-a", spec=SPEC_FIXTURE),
            generate_schedule(100, seed="seed-b", spec=SPEC_FIXTURE),
        )

    def test_schedule_rejects_non_cycle_request_count_and_empty_seed(self):
        with self.assertRaisesRegex(ValueError, "multiple_of_ten"):
            generate_schedule(11, seed="seed", spec=SPEC_FIXTURE)
        with self.assertRaisesRegex(ValueError, "non_empty_string"):
            generate_schedule(10, seed=" ", spec=SPEC_FIXTURE)


class V01ConformanceTests(unittest.TestCase):
    def valid_observation(self):
        state = {
            "request_id": "req-1",
            "principal_id": "principal-1",
            "tenant_id": "tenant-1",
            "route": "POST /control/validate-plan",
            "authz_decision": "allow",
            "validation_result": "fail",
            "admission_outcome": "rejected_validation",
            "execution_outcome": "not_executed",
            "audit_written_at": "2026-11-30T00:00:00Z",
        }
        record = {**state, "committed": True}
        return {
            "state": state,
            "stage_events": [
                "bounded_parse", "principal_resolution", "authorization",
                "validation", "single_durable_audit", "response",
            ],
            "audit_records": [record],
            "audit_commit_acknowledged": True,
            "response_sent": True,
        }

    def test_valid_authorized_validation_failure_is_conformant(self):
        assert_conformant(self.valid_observation())

    def test_denial_must_skip_validation(self):
        observation = self.valid_observation()
        observation["state"]["authz_decision"] = "deny"
        observation["state"]["validation_result"] = "fail"
        self.assertIn("validation_must_be_skipped_without_authorization_allow", violations(observation))

    def test_duplicate_or_uncommitted_audit_is_rejected(self):
        observation = self.valid_observation()
        observation["audit_records"].append(dict(observation["audit_records"][0]))
        self.assertIn("exactly_one_final_audit_record_required", violations(observation))
        observation = self.valid_observation()
        observation["audit_records"][0]["committed"] = False
        self.assertIn("audit_record_not_durably_committed", violations(observation))

    def test_response_before_audit_is_rejected(self):
        observation = self.valid_observation()
        observation["stage_events"] = ["bounded_parse", "response", "single_durable_audit"]
        self.assertIn("response_must_follow_final_audit", violations(observation))

    def test_validation_failure_cannot_execute_handler(self):
        observation = self.valid_observation()
        observation["state"]["execution_outcome"] = "completed"
        self.assertIn("handler_must_not_execute_after_validation_failure", violations(observation))

    def test_idempotency_owner_runs_only_after_reservation(self):
        observation = self.valid_observation()
        observation["state"]["validation_result"] = "pass"
        observation["state"]["admission_outcome"] = "admitted"
        observation["state"]["execution_outcome"] = "completed"
        observation["stage_events"] = [
            "bounded_parse", "principal_resolution", "authorization", "validation",
            "idempotency_reservation_if_required",
            "handler_execution_if_reservation_owner",
            "single_durable_audit", "response",
        ]
        observation["audit_records"] = [{
            **observation["state"], "committed": True,
        }]
        observation["idempotency_required"] = True
        observation["idempotency_outcome"] = "owner"
        self.assertEqual(violations(observation), [])

    def test_idempotency_replay_skips_handler_but_commits_its_own_audit(self):
        observation = self.valid_observation()
        observation["state"]["validation_result"] = "pass"
        observation["state"]["admission_outcome"] = "replayed"
        observation["state"]["execution_outcome"] = "not_executed"
        observation["stage_events"] = [
            "bounded_parse", "principal_resolution", "authorization", "validation",
            "idempotency_reservation_if_required", "single_durable_audit", "response",
        ]
        observation["audit_records"] = [{
            **observation["state"], "committed": True,
        }]
        observation["idempotency_required"] = True
        observation["idempotency_outcome"] = "replayed"
        self.assertEqual(violations(observation), [])

    def test_idempotency_replay_cannot_execute_handler(self):
        observation = self.valid_observation()
        observation["state"]["admission_outcome"] = "replayed"
        observation["state"]["execution_outcome"] = "not_executed"
        observation["stage_events"] = [
            "bounded_parse", "principal_resolution", "authorization", "validation",
            "idempotency_reservation_if_required",
            "handler_execution_if_reservation_owner",
            "single_durable_audit", "response",
        ]
        observation["audit_records"] = [{
            **observation["state"], "committed": True,
        }]
        observation["idempotency_required"] = True
        observation["idempotency_outcome"] = "replayed"
        self.assertIn("replay_or_conflict_must_not_execute_handler", violations(observation))

    def test_audit_failure_is_valid_without_durable_record_when_process_does_not_respond(self):
        observation = self.valid_observation()
        observation["state"]["validation_result"] = "pass"
        observation["state"]["admission_outcome"] = "admitted"
        observation["state"]["execution_outcome"] = "failed"
        observation["state"]["audit_written_at"] = None
        observation["stage_events"] = [
            "bounded_parse", "principal_resolution", "authorization", "validation",
            "handler_execution", "single_durable_audit",
        ]
        observation["audit_records"] = []
        observation["audit_commit_acknowledged"] = False
        observation["response_sent"] = False
        self.assertEqual(violations(observation), [])

    def test_audit_failure_may_return_only_500_audit_unavailable(self):
        observation = self.valid_observation()
        observation["state"]["validation_result"] = "pass"
        observation["state"]["admission_outcome"] = "admitted"
        observation["state"]["execution_outcome"] = "failed"
        observation["state"]["audit_written_at"] = None
        observation["stage_events"] = [
            "bounded_parse", "principal_resolution", "authorization", "validation",
            "handler_execution", "single_durable_audit",
        ]
        observation["audit_records"] = []
        observation["audit_commit_acknowledged"] = False
        observation["response_sent"] = True
        observation["http_status"] = 500
        observation["response_error_code"] = "AUDIT_UNAVAILABLE"
        self.assertEqual(violations(observation), [])

    def test_audit_failure_cannot_send_success_response(self):
        observation = self.valid_observation()
        observation["state"]["validation_result"] = "pass"
        observation["state"]["admission_outcome"] = "admitted"
        observation["state"]["execution_outcome"] = "failed"
        observation["state"]["audit_written_at"] = None
        observation["audit_records"] = []
        observation["audit_commit_acknowledged"] = False
        observation["http_status"] = 200
        observation["response_error_code"] = None
        self.assertIn("audit_failure_must_return_only_500_audit_unavailable", violations(observation))

    def test_idempotent_audit_failure_does_not_infer_uncommitted_reservation_outcome(self):
        observation = self.valid_observation()
        observation["state"]["validation_result"] = "pass"
        observation["state"]["admission_outcome"] = "admitted"
        observation["state"]["execution_outcome"] = "failed"
        observation["state"]["audit_written_at"] = None
        observation["stage_events"] = [
            "bounded_parse", "principal_resolution", "authorization", "validation",
            "idempotency_reservation_if_required", "single_durable_audit",
        ]
        observation["audit_records"] = []
        observation["audit_commit_acknowledged"] = False
        observation["response_sent"] = True
        observation["http_status"] = 500
        observation["response_error_code"] = "AUDIT_UNAVAILABLE"
        observation["idempotency_required"] = True
        self.assertEqual(violations(observation), [])

if __name__ == "__main__":
    unittest.main()



class V01BlackBoxConformanceTests(unittest.TestCase):
    def observation(self):
        request_id = str(uuid.uuid4())
        trace_id = str(uuid.uuid4())
        record = {
            "request_id": request_id,
            "principal_id": "gate5-reader",
            "tenant_id": "tenant-a",
            "route": "/items/{item_id}",
            "method": "GET",
            "authz_decision": "allow",
            "authz_reason_code": "ALLOW",
            "validation_result": "skipped",
            "validation_error_code": None,
            "admission_outcome": "admitted",
            "execution_outcome": "not_executed",
            "execution_error_code": None,
            "http_status": 200,
            "audit_written_at": "2026-12-03T00:00:00Z",
            "committed": True,
        }
        return {
            "request_id": request_id,
            "trace_id": trace_id,
            "http_status": 200,
            "response_sent": True,
            "response_request_id": request_id,
            "trace_id_echoed": True,
            "audit_commit_acknowledged": True,
            "audit_records": [record],
            "expected_principal_id": "gate5-reader",
            "expected_tenant_id": "tenant-a",
            "expected_method": "GET",
        }

    def test_committed_audit_is_observed_before_response_acceptance(self):
        assert_black_box_conformant(self.observation())

    def test_success_without_committed_audit_is_rejected(self):
        observation = self.observation()
        observation["audit_commit_acknowledged"] = False
        observation["audit_records"] = []
        self.assertIn("missing_audit_may_only_return_audit_unavailable_500", black_box_violations(observation))

    def test_audit_unavailable_failure_has_no_persisted_audit(self):
        observation = self.observation()
        observation["http_status"] = 500
        observation["response_error_code"] = "AUDIT_UNAVAILABLE"
        observation["audit_commit_acknowledged"] = False
        observation["audit_records"] = []
        assert_black_box_conformant(observation)

    def test_duplicate_audit_records_are_rejected(self):
        observation = self.observation()
        observation["audit_records"] = observation["audit_records"] * 2
        self.assertIn("exactly_one_committed_audit_record_required", black_box_violations(observation))

    def test_response_request_and_trace_identifiers_must_match(self):
        observation = self.observation()
        observation["response_request_id"] = str(uuid.uuid4())
        observation["trace_id_echoed"] = False
        errors = black_box_violations(observation)
        self.assertIn("response_request_id_mismatch", errors)
        self.assertIn("trace_id_not_echoed", errors)
