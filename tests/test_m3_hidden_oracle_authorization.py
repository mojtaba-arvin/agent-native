from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from validate_m3_gateway_dispatch import (
    GatewayAuthorizationError,
    validate_gateway_dispatch,
    validate_gateway_dispatch_event,
)


def hidden_gateway_fixture():
    request_id = "agent-native-e007-hidden-preflight-20261230-test"
    request = {
        "schema_version": 1,
        "request_id": request_id,
        "operation": "workflow.dispatch",
        "target": {"repository": "mojtaba-arvin/agent-native"},
        "params": {
            "workflow": "m3-evaluator.yml",
            "ref": "main",
            "inputs": {
                "mode": "hidden-oracle-preflight",
                "execution_authorized": False,
            },
            "request_id_input": "gateway_request_id",
            "source_issue_number_input": "gateway_source_issue_number",
            "actor_id_input": "gateway_requester_id",
            "actor_login_input": "gateway_requester_login",
            "idempotency_key": request_id,
        },
    }
    issue = {
        "number": 19741,
        "state": "closed",
        "user": {"id": 6056661, "login": "mojtaba-arvin"},
        "body": "gateway-request:v1\n" + json.dumps(request),
    }
    result = {
        "protocol_version": 1,
        "capability_id": "GH-001",
        "operation": "workflow.dispatch",
        "repository": "mojtaba-arvin/agent-native",
        "request_id": request_id,
        "status": "dispatched",
        "data": {
            "correlation_source": "workflow_dispatch_response",
            "head_branch": "main",
            "head_sha": "a" * 40,
            "repository": "mojtaba-arvin/agent-native",
            "request_id": request_id,
            "run_id": "987654321",
            "status": "in_progress",
            "workflow_id": 423617021,
            "workflow_path": ".github/workflows/m3-evaluator.yml",
        },
        "mutation_evidence": [{
            "accepted": True,
            "outcome": "accepted",
            "method": "POST",
            "http_status": 200,
            "path": "/repos/mojtaba-arvin/agent-native/actions/workflows/m3-evaluator.yml/dispatches",
            "retry_safe": False,
            "readbacks": [{
                "method": "GET",
                "http_status": 200,
                "observation": "read",
                "path": "/repos/mojtaba-arvin/agent-native/actions/runs/987654321",
                "response_sha256": "b" * 64,
            }],
        }],
    }
    comments = [{
        "user": {"login": "github-actions[bot]"},
        "body": (
            "gateway-result:v1\n"
            f"Request: {request_id}\n"
            "Target repository: mojtaba-arvin/agent-native\n"
            "Gateway App: mojtaba-repository-automation[bot]\n"
            "Status: dispatched\n"
            "JSON result:\n" + json.dumps(result)
        ),
    }]
    target_issue = {
        "number": 564,
        "state": "open",
        "title": "test(models): establish protected PostgreSQL M3 evaluator and preregister cohort",
        "user": {"id": 6056661, "login": "mojtaba-arvin"},
        "labels": [{"name": "kind:research"}],
    }
    expected = {
        "request_id": request_id,
        "source_issue_number": 19741,
        "requester_id": 6056661,
        "requester_login": "mojtaba-arvin",
        "preregistration_id": None,
        "tier": None,
        "cell_id": None,
        "sequence_index": None,
        "workflow_run_id": "987654321",
        "workflow_run_attempt": 1,
        "mode": "hidden-oracle-preflight",
        "target_issue_number": "564",
        "target_issue": target_issue,
    }
    return issue, comments, expected



def gateway_workflow_event_fixture():
    event = {
        "ref": "refs/heads/main",
        "repository": {"full_name": "mojtaba-arvin/agent-native"},
        "sender": {"login": "mojtaba-repository-automation[bot]", "id": 365439602},
        "inputs": {
            "mode": "hidden-oracle-preflight",
            "execution_authorized": "false",
            "gateway_request_id": "agent-native-e007-hidden-preflight-20261228-03",
            "gateway_source_issue_number": "18231",
            "gateway_requester_id": "6056661",
            "gateway_requester_login": "mojtaba-arvin",
        },
    }
    kwargs = {
        "github_actor": "mojtaba-repository-automation[bot]",
        "github_event_name": "workflow_dispatch",
        "github_repository": "mojtaba-arvin/agent-native",
        "github_ref": "refs/heads/main",
        "github_workflow_ref": (
            "mojtaba-arvin/agent-native/.github/workflows/"
            "m3-evaluator.yml@refs/heads/main"
        ),
        "workflow_run_id": "52176885786",
        "workflow_run_attempt": "1",
        "request_id": "agent-native-e007-hidden-preflight-20261228-03",
        "source_issue_number": "18231",
        "requester_id": "6056661",
        "requester_login": "mojtaba-arvin",
        "mode": "hidden-oracle-preflight",
        "execution_authorized": "false",
        "target_issue_number": "564",
    }
    return event, kwargs



def real_cohort_gateway_event_fixture():
    event, kwargs = gateway_workflow_event_fixture()
    request_id = "agent-native-m3-cohort-20261228-01"
    event["inputs"].update({
        "mode": "real-cohort",
        "execution_authorized": "true",
        "gateway_request_id": request_id,
        "gateway_source_issue_number": "564",
        "preregistration_id": "m3-postgres-qualification-v1",
        "tier": "strong",
        "cell_id": "task-001:strong",
        "sequence_index": "0",
    })
    kwargs.update({
        "request_id": request_id,
        "source_issue_number": "564",
        "mode": "real-cohort",
        "execution_authorized": "true",
        "target_issue_number": "564",
        "preregistration_id": "m3-postgres-qualification-v1",
        "tier": "strong",
        "cell_id": "task-001:strong",
        "sequence_index": "0",
    })
    return event, kwargs


class HiddenOracleGatewayAuthorizationTests(unittest.TestCase):
    def test_owner_gateway_dispatch_authorizes_only_non_executing_hidden_preflight(self):
        issue, comments, expected = hidden_gateway_fixture()
        result = validate_gateway_dispatch(issue, comments, **expected)
        self.assertTrue(result["authorized"])
        self.assertFalse(result["execution_allowed"])
        self.assertFalse(result["model_or_cohort_dispatched"])
        self.assertTrue(result["no_apply"])
        self.assertEqual(result["target_issue_number"], 564)
        request = json.loads(issue["body"].split("\n", 1)[1])
        self.assertNotIn("target_issue_number", request["params"]["inputs"])
        self.assertEqual(result["target_workflow_run_id"], "987654321")

    def test_accepts_legacy_direct_gateway_app_comment(self):
        issue, comments, expected = hidden_gateway_fixture()
        comments[0]["user"]["login"] = "mojtaba-repository-automation[bot]"
        comments[0]["body"] = comments[0]["body"].replace(
            "Gateway App: mojtaba-repository-automation[bot]\n", ""
        )
        result = validate_gateway_dispatch(issue, comments, **expected)
        self.assertTrue(result["authorized"])

    def test_rejects_untrusted_result_comment_author(self):
        issue, comments, expected = hidden_gateway_fixture()
        comments[0]["user"]["login"] = "untrusted-bot[bot]"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_dispatch_result_not_confirmed"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_workflow_bot_without_declared_gateway_app(self):
        issue, comments, expected = hidden_gateway_fixture()
        comments[0]["body"] = comments[0]["body"].replace(
            "Gateway App: mojtaba-repository-automation[bot]\n", ""
        )
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_dispatch_result_not_confirmed"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_gateway_run_id_mismatch(self):
        issue, comments, expected = hidden_gateway_fixture()
        expected["workflow_run_id"] = "987654322"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_target_run_id_mismatch"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_unaccepted_gateway_mutation(self):
        issue, comments, expected = hidden_gateway_fixture()
        body = comments[0]["body"]
        result = json.loads(body.split("JSON result:\n", 1)[1])
        result["mutation_evidence"][0]["accepted"] = False
        comments[0]["body"] = body.split("JSON result:", 1)[0] + "JSON result:\n" + json.dumps(result)
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_dispatch_result_not_confirmed"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_gateway_readback_without_a_confirmed_run(self):
        issue, comments, expected = hidden_gateway_fixture()
        body = comments[0]["body"]
        result = json.loads(body.split("JSON result:\n", 1)[1])
        result["mutation_evidence"][0]["readbacks"][0]["http_status"] = 404
        comments[0]["body"] = body.split("JSON result:", 1)[0] + "JSON result:\n" + json.dumps(result)
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_dispatch_result_not_confirmed"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_execution_authorization_true(self):
        issue, comments, expected = hidden_gateway_fixture()
        request = json.loads(issue["body"].split("\n", 1)[1])
        request["params"]["inputs"]["execution_authorized"] = True
        issue["body"] = "gateway-request:v1\n" + json.dumps(request)
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_hidden_oracle_scope_mismatch"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_model_tier_input(self):
        issue, comments, expected = hidden_gateway_fixture()
        request = json.loads(issue["body"].split("\n", 1)[1])
        request["params"]["inputs"]["tier"] = "strong"
        issue["body"] = "gateway-request:v1\n" + json.dumps(request)
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_hidden_oracle_model_scope_forbidden"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_model_or_preregistration_inputs(self):
        issue, comments, expected = hidden_gateway_fixture()
        request = json.loads(issue["body"].split("\n", 1)[1])
        request["params"]["inputs"]["model_id"] = "must-not-be-present"
        issue["body"] = "gateway-request:v1\n" + json.dumps(request)
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_hidden_oracle_model_scope_forbidden"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_target_issue_not_owned_by_requester(self):
        issue, comments, expected = hidden_gateway_fixture()
        expected["target_issue"]["user"]["id"] = 7
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_target_issue_identity_invalid"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_closed_or_unlabelled_target_issue(self):
        issue, comments, expected = hidden_gateway_fixture()
        expected["target_issue"]["state"] = "closed"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_target_issue_identity_invalid"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_workflow_rerun(self):
        issue, comments, expected = hidden_gateway_fixture()
        expected["workflow_run_attempt"] = 2
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_workflow_rerun_rejected"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_target_issue_number_mismatch(self):
        issue, comments, expected = hidden_gateway_fixture()
        expected["target_issue_number"] = "1193"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_hidden_oracle_scope_mismatch"):
            validate_gateway_dispatch(issue, comments, **expected)


    def test_authorizes_same_run_gateway_app_dispatch_without_cross_repo_reads(self):
        event, kwargs = gateway_workflow_event_fixture()
        result = validate_gateway_dispatch_event(event, **kwargs)
        self.assertTrue(result["authorized"])
        self.assertFalse(result["execution_allowed"])
        self.assertFalse(result["model_or_cohort_dispatched"])
        self.assertTrue(result["no_apply"])
        self.assertEqual(result["target_workflow_run_id"], "52176885786")
        self.assertEqual(result["publisher"], "mojtaba-repository-automation[bot]")

    def test_rejects_non_gateway_workflow_actor(self):
        event, kwargs = gateway_workflow_event_fixture()
        kwargs["github_actor"] = "mojtaba-arvin"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_actor_untrusted"):
            validate_gateway_dispatch_event(event, **kwargs)

    def test_rejects_event_sender_mismatch(self):
        event, kwargs = gateway_workflow_event_fixture()
        event["sender"]["id"] = 6056661
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_event_sender_untrusted"):
            validate_gateway_dispatch_event(event, **kwargs)

    def test_rejects_non_workflow_dispatch_event(self):
        event, kwargs = gateway_workflow_event_fixture()
        kwargs["github_event_name"] = "push"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_event_name_invalid"):
            validate_gateway_dispatch_event(event, **kwargs)

    def test_rejects_wrong_repository_ref_or_workflow(self):
        for key, value, code in (
            ("github_repository", "other/repo", "gateway_target_repository_mismatch"),
            ("github_ref", "refs/heads/feature", "gateway_target_ref_mismatch"),
            ("github_workflow_ref", "mojtaba-arvin/agent-native/.github/workflows/other.yml@refs/heads/main", "gateway_target_workflow_mismatch"),
        ):
            event, kwargs = gateway_workflow_event_fixture()
            kwargs[key] = value
            with self.subTest(key=key):
                with self.assertRaisesRegex(GatewayAuthorizationError, code):
                    validate_gateway_dispatch_event(event, **kwargs)

    def test_rejects_mismatched_correlation_inputs(self):
        event, kwargs = gateway_workflow_event_fixture()
        event["inputs"]["gateway_request_id"] = "other-request"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_request_id_mismatch"):
            validate_gateway_dispatch_event(event, **kwargs)

    def test_rejects_untrusted_requester_and_execution_authorization(self):
        event, kwargs = gateway_workflow_event_fixture()
        kwargs["requester_id"] = "123"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_requester_untrusted"):
            validate_gateway_dispatch_event(event, **kwargs)
        event, kwargs = gateway_workflow_event_fixture()
        kwargs["execution_authorized"] = "true"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_execution_authorization_mismatch"):
            validate_gateway_dispatch_event(event, **kwargs)

    def test_rejects_reruns_and_cohort_fields_on_hidden_preflight(self):
        event, kwargs = gateway_workflow_event_fixture()
        kwargs["workflow_run_attempt"] = "2"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_workflow_rerun_rejected"):
            validate_gateway_dispatch_event(event, **kwargs)
        event, kwargs = gateway_workflow_event_fixture()
        kwargs["tier"] = "strong"
        with self.assertRaisesRegex(GatewayAuthorizationError, "hidden_oracle_must_not_include_cohort_cell"):
            validate_gateway_dispatch_event(event, **kwargs)



    def test_real_cohort_requires_exact_gateway_scope_and_explicit_authorization(self):
        event, kwargs = real_cohort_gateway_event_fixture()
        result = validate_gateway_dispatch_event(event, **kwargs)
        self.assertTrue(result["authorized"])
        self.assertTrue(result["execution_allowed"])
        self.assertEqual(result["preregistration_id"], "m3-postgres-qualification-v1")
        self.assertEqual(result["tier"], "strong")
        self.assertEqual(result["cell_id"], "task-001:strong")
        self.assertEqual(result["sequence_index"], 0)

    def test_real_cohort_rejects_missing_authorization_and_scope_mismatch(self):
        event, kwargs = real_cohort_gateway_event_fixture()
        kwargs["execution_authorized"] = "false"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_execution_authorization_mismatch"):
            validate_gateway_dispatch_event(event, **kwargs)
        event, kwargs = real_cohort_gateway_event_fixture()
        kwargs["tier"] = "unregistered"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_execution_scope_invalid"):
            validate_gateway_dispatch_event(event, **kwargs)



if __name__ == "__main__":
    unittest.main()
