from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
EVALUATOR_DIR = ROOT / "experiments" / "e007" / "evaluator"
sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(EVALUATOR_DIR))

from postgres_preflight_entrypoint import PreflightError
from run_m3_agent_cell import AgentTrialError, build_docker_command
from validate_m3_gateway_dispatch import GatewayAuthorizationError, validate_gateway_dispatch
from validate_m3_real_cohort_contract import validate_completed_cells, validate_contract


def gateway_fixture():
    request_id = "m3-real-cell-20261223-001"
    preregistration_id = "M3-POSTGRES-PREREG-001"
    cell_id = "task-01:strong"
    request = {
        "schema_version": 1,
        "request_id": request_id,
        "operation": "workflow.dispatch",
        "target": {"repository": "mojtaba-arvin/agent-native"},
        "params": {
            "workflow": "m3-evaluator.yml",
            "ref": "main",
            "inputs": {
                "mode": "real-cohort",
                "tier": "strong",
                "cell_id": cell_id,
                "sequence_index": 0,
                "preregistration_id": preregistration_id,
                "execution_authorized": True,
            },
            "request_id_input": "gateway_request_id",
            "source_issue_number_input": "gateway_source_issue_number",
            "actor_id_input": "gateway_requester_id",
            "actor_login_input": "gateway_requester_login",
            "idempotency_key": request_id,
        },
    }
    issue = {
        "number": 123,
        "state": "closed",
        "user": {"id": 6056661, "login": "mojtaba-arvin"},
        "body": "gateway-request:v1\n" + json.dumps(request),
    }
    evidence = [{
        "accepted": True,
        "outcome": "accepted",
        "method": "POST",
        "http_status": 204,
        "path": "/repos/mojtaba-arvin/agent-native/actions/workflows/m3-evaluator.yml/dispatches",
        "readbacks": [{
            "method": "GET",
            "http_status": 200,
            "observation": "found",
            "path": "/repos/mojtaba-arvin/agent-native/actions/runs/987654321",
        }],
    }]
    comments = [{
        "user": {"login": "mojtaba-repository-automation[bot]"},
        "body": (
            "gateway-result:v1\n"
            f"Request: {request_id}\n"
            "Target repository: mojtaba-arvin/agent-native\n"
            "Status: ok\n"
            "Mutation evidence: " + json.dumps(evidence)
        ),
    }]
    expected = {
        "request_id": request_id,
        "source_issue_number": 123,
        "requester_id": 6056661,
        "requester_login": "mojtaba-arvin",
        "preregistration_id": preregistration_id,
        "tier": "strong",
        "cell_id": cell_id,
        "sequence_index": 0,
        "workflow_run_id": "987654321",
        "workflow_run_attempt": 1,
    }
    return issue, comments, expected


class GatewayDispatchAuthorizationTests(unittest.TestCase):
    def test_owner_successfully_applied_exact_gateway_request_authorizes_cell(self):
        issue, comments, expected = gateway_fixture()
        result = validate_gateway_dispatch(issue, comments, **expected)
        self.assertTrue(result["authorized"])
        self.assertEqual(result["source_issue_number"], 123)
        self.assertEqual(result["cell_id"], "task-01:strong")
        self.assertEqual(result["sequence_index"], 0)
        self.assertEqual(result["target_workflow_run_id"], "987654321")

    def test_rejects_non_owner_issue_author(self):
        issue, comments, expected = gateway_fixture()
        issue["user"]["id"] = 7
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_owner_identity_invalid"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_wrong_target_workflow(self):
        issue, comments, expected = gateway_fixture()
        request = json.loads(issue["body"].split("\n", 1)[1])
        request["params"]["workflow"] = "agent-task.yml"
        issue["body"] = "gateway-request:v1\n" + json.dumps(request)
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_workflow_target_invalid"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_request_without_explicit_execution_authorization(self):
        issue, comments, expected = gateway_fixture()
        request = json.loads(issue["body"].split("\n", 1)[1])
        request["params"]["inputs"]["execution_authorized"] = False
        issue["body"] = "gateway-request:v1\n" + json.dumps(request)
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_execution_scope_mismatch"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_gateway_dispatch_without_success_result_comment(self):
        issue, _, expected = gateway_fixture()
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_dispatch_result_not_confirmed"):
            validate_gateway_dispatch(issue, [], **expected)

    def test_rejects_mismatched_cell_or_sequence(self):
        issue, comments, expected = gateway_fixture()
        expected["sequence_index"] = 1
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_execution_scope_mismatch"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_replayed_workflow_attempt(self):
        issue, comments, expected = gateway_fixture()
        expected["workflow_run_attempt"] = 2
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_workflow_rerun_rejected"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_gateway_result_bound_to_another_target_run(self):
        issue, comments, expected = gateway_fixture()
        expected["workflow_run_id"] = "987654322"
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_target_run_id_mismatch"):
            validate_gateway_dispatch(issue, comments, **expected)

    def test_rejects_unconfirmed_target_workflow_readback(self):
        issue, comments, expected = gateway_fixture()
        evidence = [{
            "accepted": True,
            "outcome": "accepted",
            "method": "POST",
            "http_status": 204,
            "path": "/repos/mojtaba-arvin/agent-native/actions/workflows/m3-evaluator.yml/dispatches",
            "readbacks": [{
                "method": "GET",
                "http_status": 404,
                "observation": "not_found",
                "path": "/repos/mojtaba-arvin/agent-native/actions/runs/987654321",
            }],
        }]
        comments[0]["body"] = (
            "gateway-result:v1\\nRequest: m3-real-cell-20261223-001\\n"
            "Target repository: mojtaba-arvin/agent-native\\nStatus: ok\\n"
            "Mutation evidence: " + json.dumps(evidence)
        )
        with self.assertRaisesRegex(GatewayAuthorizationError, "gateway_dispatch_result_not_confirmed"):
            validate_gateway_dispatch(issue, comments, **expected)


class FrozenCohortContractTests(unittest.TestCase):
    def test_next_cell_requires_every_prior_run_id_to_be_recorded(self):
        order = [f"task-{index:02d}:{tier}" for index, tier in enumerate(
            ["strong", "medium", "weak", "strong", "medium", "weak", "strong", "medium", "weak"]
        )]
        with self.assertRaisesRegex(PreflightError, "m3_prior_cell_run_ids_incomplete"):
            validate_completed_cells(
                {"run_ids": []},
                order,
                "M3-POSTGRES-PREREG-001",
                1,
                fetch_run=lambda run_id: {},
            )

    def test_prior_cell_must_be_a_successful_first_attempt_of_this_workflow(self):
        preregistration_id = "M3-POSTGRES-PREREG-001"
        order = ["task-01:strong", "task-02:medium", "task-03:weak"]
        run = {
            "id": 987654321,
            "path": ".github/workflows/m3-evaluator.yml",
            "head_branch": "main",
            "event": "workflow_dispatch",
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
            "display_title": (
                f"M3 evaluator / real-cohort / prereg={preregistration_id} / "
                "cell=task-01:strong / seq=0 / request=m3-request-001"
            ),
        }
        validate_completed_cells(
            {"run_ids": [987654321]},
            order,
            preregistration_id,
            1,
            fetch_run=lambda run_id: run,
        )
        failed = dict(run, conclusion="failure")
        with self.assertRaisesRegex(PreflightError, "m3_prior_cell_run_not_successful"):
            validate_completed_cells(
                {"run_ids": [987654321]},
                order,
                preregistration_id,
                1,
                fetch_run=lambda run_id: failed,
            )

    def test_prior_run_ids_must_be_unique(self):
        order = ["task-01:strong", "task-02:medium"]
        with self.assertRaisesRegex(PreflightError, "m3_prior_cell_run_ids_invalid"):
            validate_completed_cells(
                {"run_ids": [987654321, 987654321]},
                order,
                "M3-POSTGRES-PREREG-001",
                2,
                fetch_run=lambda run_id: {},
            )

    def test_prior_cell_run_ids_out_of_order_are_rejected(self):
        order = ["task-01:strong", "task-02:medium", "task-03:weak"]
        wrong_first_cell = {
            "id": 987654321,
            "path": ".github/workflows/m3-evaluator.yml",
            "head_branch": "main",
            "event": "workflow_dispatch",
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
            "display_title": (
                "M3 evaluator / real-cohort / prereg=M3-POSTGRES-PREREG-001 / "
                "cell=task-02:medium / seq=1 / request=m3-request-002"
            ),
        }
        with self.assertRaisesRegex(PreflightError, "m3_prior_cell_run_not_successful"):
            validate_completed_cells(
                {"run_ids": [987654321]},
                order,
                "M3-POSTGRES-PREREG-001",
                1,
                fetch_run=lambda run_id: wrong_first_cell,
            )

    def test_missing_canonical_preregistration_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(PreflightError, "m3_cohort_preregistration_missing"):
                validate_contract(
                    Path(temporary),
                    preregistration_id="M3-POSTGRES-PREREG-001",
                    tier="strong",
                    cell_id="task-01:strong",
                    sequence_index=0,
                )

    def test_draft_postgres_manifest_cannot_authorize_execution(self):
        draft = json.loads(
            (ROOT / "experiments/e007/m3-cohort-draft-postgres.json").read_text(encoding="utf-8")
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "experiments/e007/m3-cohort-preregistration.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(draft), encoding="utf-8")
            with self.assertRaisesRegex(PreflightError, "m3_cohort_not_preregistered"):
                validate_contract(
                    root,
                    preregistration_id="M3-POSTGRES-PREREG-001",
                    tier="strong",
                    cell_id="task-01:strong",
                    sequence_index=0,
                )

    def test_execution_allowed_false_never_authorizes_a_frozen_manifest(self):
        draft = json.loads(
            (ROOT / "experiments/e007/m3-cohort-draft-postgres.json").read_text(encoding="utf-8")
        )
        draft.update({"status": "frozen", "preregistered": True, "execution_allowed": False, "no_apply": True})
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "experiments/e007/m3-cohort-preregistration.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(draft), encoding="utf-8")
            with self.assertRaisesRegex(PreflightError, "m3_execution_not_authorized"):
                validate_contract(
                    root,
                    preregistration_id="M3-POSTGRES-PREREG-001",
                    tier="strong",
                    cell_id="task-01:strong",
                    sequence_index=0,
                )


class AgentContainerIsolationTests(unittest.TestCase):
    def _command(self):
        return build_docker_command(
            image="ghcr.io/example/m3-agent@sha256:" + "a" * 64,
            cohort_path=Path("/tmp/cohort.json"),
            run_lock_path=Path("/tmp/run-lock.json"),
            task_path=Path("/tmp/task.json"),
            output_path=Path("/tmp/output"),
            limits={"cpus": 1, "memory": "2g", "pids": 64, "wall_seconds": 300},
            preregistration_id="M3-POSTGRES-PREREG-001",
            tier="strong",
            cell_id="task-01:strong",
            sequence_index=0,
            repetition=1,
        )

    def test_agent_container_is_networkless_nonroot_readonly_and_resource_limited(self):
        command = self._command()
        self.assertIn("--network", command)
        self.assertEqual(command[command.index("--network") + 1], "none")
        for flag in (
            "--read-only",
            "--user=65532:65532",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--cpus=1",
            "--memory=2g",
            "--pids-limit=64",
        ):
            self.assertIn(flag, command)
        joined = " ".join(command)
        self.assertNotIn("M3_POSTGRES_DSN", joined)
        self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", joined)
        self.assertIn("M3_COST_CEILING_USD=0", joined)

    def test_agent_container_only_receives_public_inputs_and_output_mount(self):
        command = self._command()
        mounts = [command[index + 1] for index, value in enumerate(command[:-1]) if value == "--mount"]
        self.assertEqual(len(mounts), 4)
        self.assertTrue(all("readonly" in mount for mount in mounts[:3]))
        self.assertNotIn("readonly", mounts[3])

    def test_agent_image_must_be_digest_pinned_and_limits_exact(self):
        with self.assertRaisesRegex(AgentTrialError, "agent_image_not_digest_pinned"):
            build_docker_command(
                image="ghcr.io/example/m3-agent:latest",
                cohort_path=Path("/tmp/cohort.json"),
                run_lock_path=Path("/tmp/run-lock.json"),
                task_path=Path("/tmp/task.json"),
                output_path=Path("/tmp/output"),
                limits={"cpus": 1, "memory": "2g", "pids": 64, "wall_seconds": 300},
                preregistration_id="M3-POSTGRES-PREREG-001",
                tier="strong",
                cell_id="task-01:strong",
                sequence_index=0,
                repetition=1,
            )


class RealCohortWorkflowBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = (ROOT / ".github/workflows/m3-evaluator.yml").read_text(encoding="utf-8")

    def _job(self, name: str) -> str:
        import re
        match = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [a-zA-Z0-9_-]+:\n|\Z)", self.workflow)
        self.assertIsNotNone(match, f"missing workflow job {name}")
        return match.group(1)

    def test_real_cohort_is_opt_in_and_default_remains_synthetic(self):
        dispatch = self.workflow.split("  workflow_dispatch:", 1)[1].split("\npermissions:", 1)[0]
        self.assertIn("- real-cohort", dispatch)
        self.assertIn("default: topology-smoke", dispatch)
        self.assertIn("default: false", dispatch)
        self.assertIn("execution_authorized:", dispatch)
        self.assertIn("gateway_source_issue_number:", dispatch)
        self.assertIn("gateway_requester_id:", dispatch)
        self.assertIn("gateway_requester_login:", dispatch)

    def test_gateway_authorization_job_is_public_metadata_only(self):
        job = self._job("real-cohort-authorization")
        self.assertNotIn("environment:", job)
        self.assertNotIn("secrets.", job)
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", job)
        self.assertIn("validate_m3_gateway_dispatch.py", job)
        self.assertIn("validate_m3_real_cohort_contract.py", job)
        self.assertIn("authorized=true", job)
        self.assertIn("contract_b64:", job)
        self.assertIn("base64 -w0", job)

    def test_preflight_is_protected_and_must_explicitly_authorize(self):
        job = self._job("real-cohort-preflight")
        self.assertIn("environment: m3-evaluator", job)
        self.assertIn("run_m3_evaluator_container.py", job)
        self.assertIn("--mode preflight", job)
        self.assertIn("execution_allowed", job)
        self.assertIn("services:", job)
        self.assertIn("M3_POSTGRES_ADMIN_PASSWORD:", job)
        self.assertIn("M3_VALIDATED_CONTRACT_B64:", job)
        self.assertIn("M3_POSTGRES_SERVICE_IMAGE:", job)
        self.assertNotIn("M3_POSTGRES_ADMIN_DSN:", job)
        self.assertNotIn("M3_POSTGRES_DSN:", job)
        self.assertNotIn("python scripts/setup_m3_ephemeral_postgres.py", job)
        self.assertNotIn("postgres_preflight_entrypoint.py --tier", job)
        self.assertNotIn("secrets.", job)
        self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", job)

    def test_agent_generation_is_outside_environment_and_gated_by_preflight(self):
        job = self._job("real-agent")
        self.assertNotIn("environment:", job)
        self.assertNotIn("secrets.", job)
        self.assertNotIn("M3_POSTGRES_DSN", job)
        self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", job)
        self.assertIn("needs.real-cohort-preflight.outputs.execution_allowed == 'true'", job)
        self.assertIn("run_m3_agent_cell.py", job)
        self.assertIn("m3-real-agent-cell", job)

    def test_evaluator_alone_uses_protected_environment_and_only_publishes_scores(self):
        job = self._job("real-evaluator")
        self.assertIn("environment: m3-evaluator", job)
        self.assertIn("needs.real-agent.result == 'success'", job)
        self.assertIn("run_m3_evaluator_container.py", job)
        self.assertIn("--mode score", job)
        self.assertNotIn("run_m3_evaluator_cell.py", job)
        self.assertIn("m3-real-public-scores", job)
        self.assertNotIn("private-evaluator-logs", job.split("Upload only validated public score summaries", 1)[1])
        self.assertIn("services:", job)
        self.assertIn("M3_POSTGRES_ADMIN_PASSWORD:", job)
        self.assertIn("M3_VALIDATED_CONTRACT_B64:", job)
        self.assertNotIn("M3_POSTGRES_ADMIN_DSN:", job)
        self.assertNotIn("M3_POSTGRES_DSN:", job)
        self.assertNotIn("python scripts/setup_m3_ephemeral_postgres.py", job)
        self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", job)
        self.assertNotIn("wg-quick", job)

    def test_current_draft_and_missing_preregistration_keep_real_cohort_inert(self):
        draft = json.loads(
            (ROOT / "experiments/e007/m3-cohort-draft-postgres.json").read_text(encoding="utf-8")
        )
        self.assertEqual(draft["status"], "draft")
        self.assertFalse(draft["preregistered"])
        self.assertFalse(draft["execution_allowed"])
        self.assertFalse((ROOT / "experiments/e007/m3-cohort-preregistration.json").exists())
        self.assertFalse((ROOT / "experiments/e007/evaluator/run-locks/strong.json").exists())


if __name__ == "__main__":
    unittest.main()
