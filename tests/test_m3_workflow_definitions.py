from __future__ import annotations

import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
EVALUATOR_DIR = ROOT / "experiments" / "e007" / "evaluator"
sys.path.insert(0, str(EVALUATOR_DIR))

from agent_stub import write_candidate
from boundary import EvaluatorBoundaryError
from evaluator_job import evaluate_candidate
from sandbox_probe import SandboxProbeError, parse_cpu_quota, parse_positive_limit, validate_sandbox_report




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



class M3WorkflowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")

    def _job_block(self, name: str) -> str:
        match = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [a-zA-Z0-9_-]+:\n|\Z)", self.workflow)
        self.assertIsNotNone(match, f"missing workflow job: {name}")
        return match.group(1)

    def test_ci_postgres_preflight_bootstraps_repo_root_before_reference_import(self):
        script = (ROOT / "scripts" / "m3_postgres_ci_preflight.py").read_text(encoding="utf-8")
        self.assertIn("ROOT = Path(__file__).resolve().parents[1]", script)
        self.assertIn("if str(ROOT) not in sys.path", script)
        root_bootstrap = script.index("sys.path.insert(0, str(ROOT))")
        reference_import = script.index("from experiments.e007.evaluator.postgres_reference import")
        self.assertLess(root_bootstrap, reference_import)

    def test_postgres_design_preserves_historical_preregistration_snapshot(self):
        historical_path = ROOT / "experiments" / "e007" / "m3-cohort-draft.json"
        historical_raw = historical_path.read_bytes()
        registry = json.loads((ROOT / "research" / "registry" / "preregistrations.json").read_text(encoding="utf-8"))
        records = [
            record for record in registry["records"]
            if record.get("path") == "experiments/e007/m3-cohort-draft.json"
        ]
        self.assertEqual(len(records), 1)
        blob_header = f"blob {len(historical_raw)}".encode("ascii") + bytes([0])
        self.assertEqual(hashlib.sha1(blob_header + historical_raw).hexdigest(), records[0]["git_blob_sha1"])

        postgres_draft = json.loads(
            (ROOT / "experiments" / "e007" / "m3-cohort-draft-postgres.json").read_text(encoding="utf-8")
        )
        self.assertEqual(postgres_draft["status"], "draft")
        self.assertFalse(postgres_draft["preregistered"])
        self.assertFalse(postgres_draft["execution_allowed"])
        self.assertTrue(postgres_draft["no_apply"])
        reference_store = postgres_draft["evaluator_isolation"]["reference_store"]
        self.assertEqual(reference_store["engine"], "postgresql")
        self.assertTrue(reference_store["provisioned"])
        self.assertEqual(reference_store["provisioning_mode"], "ephemeral_per_protected_job")
        self.assertEqual(reference_store["network_policy_id"], "m3-evaluator-internal-network-v1")
        self.assertEqual(reference_store["database_cidr"], "172.30.0.2/32")
        self.assertIsNone(reference_store["wireguard_secret_env"])
        self.assertFalse(reference_store["require_tls"])
        self.assertFalse(reference_store["qualification_eligible"])
        self.assertEqual(reference_store["expected_case_count"], 3)
        self.assertIn("@sha256:", reference_store["service_image"])
        qualification_dataset = postgres_draft["evaluator_isolation"]["qualification_dataset"]
        self.assertEqual(qualification_dataset["schema"], "m3_qualification")
        self.assertEqual(qualification_dataset["schema_revision"], "m3-qualification-postgres-v1")
        self.assertEqual(qualification_dataset["dataset_revision"], "m3-uci-online-retail-qualification-v1")
        self.assertTrue(qualification_dataset["qualification_eligible"])
        self.assertFalse(qualification_dataset["agent_network_access"])
        self.assertFalse(qualification_dataset["raw_customer_id_retained"])
        self.assertEqual(qualification_dataset["tenant_semantics"], "synthetic_customer_id_partitions_not_organizations")
        self.assertEqual(qualification_dataset["record_count"], 160)
        self.assertEqual(qualification_dataset["legacy_record_count"], 56)
        self.assertEqual(qualification_dataset["shared_sku_count"], 3)
        self.assertNotIn(
            "experiments/e007/m3-cohort-draft-postgres.json",
            [record.get("path") for record in registry["records"]],
        )

    def test_gateway_dispatch_run_name_exposes_injected_correlation_id(self):
        self.assertRegex(
            self.workflow.split("on:", 1)[0],
            r"(?m)^run-name:.*inputs\.gateway_request_id",
        )
        self.assertIn("|| github.run_id", self.workflow.split("on:", 1)[0])
        dispatch = self.workflow.split("  workflow_dispatch:", 1)[1]
        self.assertRegex(
            dispatch,
            r"(?ms)^    inputs:\n      gateway_request_id:\n        description:.*\n        required: false\n        type: string",
        )
        self.assertNotIn("gateway_request_id:", self.workflow.split("on:", 1)[0])

    def test_workflow_is_limited_to_main_push_or_manual_preflight_modes(self):
        trigger = self.workflow.split("jobs:", 1)[0]
        self.assertIn("workflow_dispatch:", trigger)
        self.assertIn("push:", trigger)
        self.assertIn("main", trigger)
        self.assertNotIn("pull_request:", trigger)
        self.assertNotIn("schedule:", trigger)
        guard = self._job_block("guard")
        self.assertIn("workflow_dispatch|push", guard)
        self.assertIn("refs/heads/main", guard)
        self.assertIn("topology-smoke|postgres-preflight|hidden-oracle-preflight|real-cohort", guard)

    def test_agent_job_has_no_oracle_or_evaluator_environment_access(self):
        agent_job = self._job_block("agent")
        self.assertNotIn("environment:", agent_job)
        self.assertNotIn("secrets.", agent_job)
        self.assertNotIn("oracle", agent_job.lower())
        self.assertNotIn("M3_POSTGRES_DSN", agent_job)
        self.assertNotIn("M3_POSTGRES_ADMIN_DSN", agent_job)
        self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", agent_job)
        self.assertNotIn("services:", agent_job)
        self.assertNotIn("reference-fixtures", agent_job)
        self.assertIn("candidate.json", agent_job)
        self.assertIn("trace.jsonl", agent_job)
        self.assertIn("experiments/e007/agent_smoke", agent_job)
        self.assertIn("dst=/agent,readonly", agent_job)
        self.assertNotIn("experiments/e007/evaluator,dst=/evaluator", agent_job)
        self.assertIn("python /agent/agent_stub.py", agent_job)

    def test_agent_smoke_mount_contains_no_evaluator_code_or_oracle_logic(self):
        agent_job = self._job_block("agent")
        agent_stub = (ROOT / "experiments" / "e007" / "agent_smoke" / "agent_stub.py").read_text(encoding="utf-8")
        for forbidden_import in ("evaluator_job", "boundary", "postgres_reference", "reference_fixtures"):
            self.assertNotIn(f"from {forbidden_import}", agent_stub)
            self.assertNotIn(f"import {forbidden_import}", agent_stub)
        agent_contract = (ROOT / "experiments" / "e007" / "agent_smoke" / "agent_contract.py").read_text(encoding="utf-8")
        evaluator_contract = (EVALUATOR_DIR / "agent_contract.py").read_text(encoding="utf-8")
        self.assertEqual(agent_contract, evaluator_contract)
        self.assertNotIn("dst=/evaluator,readonly", agent_job)
        self.assertNotIn("evaluator_job.py", agent_job)
        self.assertNotIn("postgres_reference.py", agent_job)

    def test_synthetic_evaluator_is_separate_but_has_no_oracle_environment_access(self):
        evaluator_job = self._job_block("evaluator")
        self.assertIn("needs: agent", evaluator_job)
        self.assertNotIn("environment:", evaluator_job)
        self.assertNotIn("secrets.", evaluator_job)
        self.assertIn("score.json", evaluator_job)
        self.assertNotIn("oracle.json", evaluator_job)

    def test_agent_is_networkless_and_evaluator_uses_only_internal_database_network(self):
        agent_job = self._job_block("agent")
        evaluator_job = self._job_block("evaluator")
        self.assertIn("--network none", agent_job)
        self.assertNotIn("--network none", evaluator_job)
        self.assertIn("M3_EVALUATOR_DOCKER_NETWORK", evaluator_job)
        self.assertIn("run_m3_evaluator_container.py", evaluator_job)
        runner = (ROOT / "scripts" / "run_m3_evaluator_container.py").read_text(encoding="utf-8")
        for required in ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges:true", "--pids-limit", "--memory", "--cpus", "--tmpfs"):
            self.assertIn(required, runner)
        self.assertIn("python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b", self.workflow)
        self.assertIn("verify_sandbox", (EVALUATOR_DIR / "sandbox_probe.py").read_text(encoding="utf-8"))

    def test_workflow_artifacts_are_allowlisted_and_short_lived(self):
        self.assertIn("m3-agent-output", self.workflow)
        self.assertIn("m3-evaluator-score", self.workflow)
        self.assertIn("retention-days: 1", self.workflow)
        self.assertNotIn("oracle.json", self.workflow)


    def test_owner_setup_records_synthetic_smoke_without_authorizing_real_cohorts(self):
        owner_setup = (EVALUATOR_DIR / "OWNER_SETUP.md").read_text(encoding="utf-8")
        self.assertIn("[x] Rerun after runtime probes were added", owner_setup)
        self.assertIn("run #46981151958", owner_setup)
        self.assertIn("score artifact `15659493637`", owner_setup)
        self.assertIn("no required reviewers", owner_setup)
        self.assertIn("Keep `execution_allowed=false`", owner_setup)

    def test_agent_has_no_database_credentials_and_evaluator_gets_only_ephemeral_postgres_password(self):
        agent_job = self._job_block("agent")
        evaluator_job = self._job_block("evaluator")
        for secret_name in ("M3_ORACLE_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "M3_POSTGRES_DSN", "M3_POSTGRES_ADMIN_DSN", "M3_EVALUATOR_WIREGUARD_CONFIG", "secrets."):
            self.assertNotIn(secret_name, agent_job)
            self.assertNotIn(secret_name, evaluator_job)
        self.assertNotIn("M3_POSTGRES_ADMIN_PASSWORD", agent_job)
        self.assertIn("M3_POSTGRES_ADMIN_PASSWORD", evaluator_job)
        self.assertIn("M3_POSTGRES_SERVICE_IMAGE", evaluator_job)
        self.assertIn("M3_EVALUATOR_DOCKER_NETWORK", evaluator_job)
        self.assertNotIn("environment:", agent_job)
        self.assertNotIn("environment:", evaluator_job)
        self.assertEqual(self.workflow.count("environment:"), 4)
        self.assertIn("environment: m3-evaluator", self._job_block("hidden-oracle-preflight"))

    def test_postgres_custody_preflight_is_manual_protected_and_preflight_only(self):
        job = self._job_block("postgres-custody-preflight")
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.mode == 'postgres-preflight'", job)
        self.assertIn("needs: guard", job)
        self.assertIn("environment: m3-evaluator", job)
        self.assertIn("services:", job)
        self.assertIn("image: amd64/postgres:16.16@sha256:", job)
        self.assertIn("M3_POSTGRES_ADMIN_PASSWORD:", job)
        self.assertNotIn("M3_POSTGRES_ADMIN_DSN:", job)
        self.assertIn("M3_POSTGRES_SERVICE_IMAGE:", job)
        self.assertNotIn("secrets.", job)
        self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", job)
        self.assertNotIn("wg-quick", job)
        self.assertIn("group: m3-evaluator-postgres", job)
        self.assertIn("cancel-in-progress: false", job)
        self.assertIn("m3_evaluator_internal_network_smoke.sh", job)
        self.assertNotIn("python scripts/setup_m3_ephemeral_postgres.py", job)
        self.assertNotIn("python scripts/m3_postgres_ci_preflight.py", job)
        self.assertNotIn("test_postgres_reference", job)
        self.assertNotIn("test_postgres_preflight_entrypoint", job)
        self.assertNotIn("needs: agent", job)
        self.assertNotIn("ollama", job.lower())
        self.assertNotIn("OPENAI_API_KEY", job)
        self.assertIn("No model trial or cohort was dispatched", job)
        agent_job = self._job_block("agent")
        self.assertNotIn("M3_POSTGRES_DSN", agent_job)
        self.assertNotIn("M3_POSTGRES_ADMIN_DSN", agent_job)
        self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", agent_job)
        self.assertNotIn("services:", agent_job)
        self.assertNotIn("secrets.", agent_job)


    def test_postgres_preflight_mode_is_a_manual_dispatch_choice(self):
        trigger = self.workflow.split("jobs:", 1)[0]
        self.assertIn("- postgres-preflight", trigger)
        self.assertIn("tier:", trigger)
        self.assertIn("- strong", trigger)
        self.assertIn("- medium", trigger)
        self.assertIn("- weak", trigger)

    def test_evaluator_docs_match_live_environment_and_smoke_status(self):
        readme = (EVALUATOR_DIR / "README.md").read_text(encoding="utf-8")
        owner_setup = (EVALUATOR_DIR / "OWNER_SETUP.md").read_text(encoding="utf-8")
        postgres_custody = (EVALUATOR_DIR / "POSTGRES_CUSTODY.md").read_text(encoding="utf-8")
        sandbox_contract = (EVALUATOR_DIR / "SANDBOX_CONTRACT.md").read_text(encoding="utf-8")
        for expected in (
            "run #46981151958",
            "m3-evaluator-internal-network-v1",
            "qualification_eligible=false",
            "Protected preflight and real-cohort execution",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, readme)
        self.assertNotIn("legacy real-cohort path still performs host-side DSN setup", readme)
        self.assertIn("Configure and verify the Environment branch restriction: exactly `main`, no required reviewers, and no admin bypass.", owner_setup)
        self.assertIn("can_admins_bypass=false", owner_setup)
        self.assertIn("no required reviewers", owner_setup)
        self.assertIn("PostgreSQL reference-data custody", owner_setup)
        self.assertIn("ephemeral PostgreSQL", owner_setup)
        self.assertNotIn("M3_POSTGRES_DSN", owner_setup)
        self.assertIn("Construct admin/evaluator DSNs inside the container", owner_setup)
        probe = (ROOT / "scripts" / "m3_evaluator_container_probe.py").read_text(encoding="utf-8")
        self.assertIn('os.environ["M3_POSTGRES_DSN"] = evaluator_dsn', probe)
        self.assertIn("run-lock schema v4", owner_setup)
        self.assertNotIn("owner-provisioned PostgreSQL", owner_setup)
        self.assertIn("public-score.schema.json", readme)
        self.assertIn("WireGuard", postgres_custody)
        self.assertIn("no Docker socket", sandbox_contract)



class M3InternalNetworkWorkflowTests(unittest.TestCase):
    def test_internal_network_probe_is_part_of_protected_postgres_preflight(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        self.assertIn("Run PostgreSQL custody preflight inside the isolated evaluator container", workflow)
        self.assertIn("m3-evaluator-container/attestation.json", workflow)

    def test_internal_network_probe_uses_pinned_image_and_no_egress_network(self):
        dockerfile = (ROOT / "experiments" / "e007" / "evaluator" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b", dockerfile)
        self.assertIn("COPY . /opt/m3-evaluator", dockerfile)
        script = (ROOT / "scripts" / "m3_evaluator_internal_network_smoke.sh").read_text(encoding="utf-8")
        self.assertIn('build_context="$RUNNER_TEMP/m3-evaluator-build-context"', script)
        self.assertIn('touch "$build_context/experiments/__init__.py"', script)
        self.assertIn('touch "$build_context/experiments/e007/__init__.py"', script)
        self.assertIn('touch "$build_context/tests/__init__.py"', script)
        self.assertIn('cp -R "$GITHUB_WORKSPACE/experiments/e007/evaluator"', script)
        self.assertIn('cp "$GITHUB_WORKSPACE/tests/test_m3_evaluator_workflow.py"', script)
        self.assertIn('cp -R "$GITHUB_WORKSPACE/.github/workflows"', script)
        manager = (ROOT / "scripts" / "manage_m3_evaluator_internal_network.py").read_text(encoding="utf-8")
        self.assertIn('"--internal"', manager)
        self.assertIn('"--subnet", NETWORK_SUBNET', manager)
        self.assertIn('NETWORK_SUBNET = "172.30.0.0/28"', manager)
        self.assertIn('POSTGRES_ADDRESS = "172.30.0.2/28"', manager)
        self.assertIn('"network", "connect"', manager)
        self.assertIn("prepare()", manager)
        script = (ROOT / "scripts" / "m3_evaluator_internal_network_smoke.sh").read_text(encoding="utf-8")
        self.assertIn("manage_m3_evaluator_internal_network.py", script)
        self.assertIn("prepare", script)
        self.assertIn('--network "$network"', script)
        self.assertIn("--cap-drop ALL", script)
        self.assertIn("--read-only", script)
        self.assertIn("M3_POSTGRES_ADMIN_PASSWORD", script)
        self.assertNotIn("M3_POSTGRES_CONTAINER_DSN", script)
        self.assertNotIn("M3_POSTGRES_DSN", script)

    def test_container_probe_reports_only_sanitized_non_authorizing_evidence(self):
        probe = (ROOT / "scripts" / "m3_evaluator_container_probe.py").read_text(encoding="utf-8")
        self.assertIn('"qualification_eligible": manifest["qualification_eligible"]', probe)
        fixture = json.loads((ROOT / "experiments" / "e007" / "reference-fixtures" / "m3-postgres-ci-v1.json").read_text(encoding="utf-8"))
        self.assertIs(fixture["qualification_eligible"], False)
        self.assertIn('"outbound_egress_blocked": True', probe)
        self.assertNotIn("print(dsn", probe)


    def test_internal_network_smoke_runs_on_pull_request_before_protected_dispatch(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator-container-ci.yml").read_text(encoding="utf-8")
        self.assertIn("pull_request:", workflow)
        self.assertIn("amd64/postgres:16.16@sha256:73e58c1416f6a41db12def341b6ae0b2da6f279e7a8474c866ea7f81c5634986", workflow)
        self.assertIn("scripts/m3_evaluator_internal_network_smoke.sh", workflow)
        self.assertIn("actions/upload-artifact@v4", workflow)
        self.assertIn('"qualification_eligible": False', workflow)
        self.assertNotIn("environment: m3-evaluator", workflow)
        self.assertNotIn("M3_MODEL_", workflow)

    def test_evaluator_dsn_is_created_only_inside_the_isolated_container(self):
        setup = (ROOT / "scripts" / "setup_m3_ephemeral_postgres.py").read_text(encoding="utf-8")
        probe = (ROOT / "scripts" / "m3_evaluator_container_probe.py").read_text(encoding="utf-8")
        broker = (ROOT / "scripts" / "run_m3_evaluator_container.py").read_text(encoding="utf-8")
        self.assertIn("def provision_reference_store", setup)
        self.assertIn("return evaluator_dsn, manifest", setup)
        self.assertIn('os.environ["M3_POSTGRES_DSN"] = evaluator_dsn', probe)
        self.assertIn("M3_POSTGRES_ADMIN_PASSWORD", probe)
        self.assertIn("host_must_not_receive_postgres_dsn", broker)
        self.assertNotIn('"--env", "M3_POSTGRES_DSN"', broker)
        smoke = (ROOT / "scripts" / "m3_evaluator_internal_network_smoke.sh").read_text(encoding="utf-8")
        self.assertNotIn("M3_POSTGRES_DSN", smoke)

    def test_legacy_host_setup_fails_closed_instead_of_exporting_a_dsn(self):
        setup = (ROOT / "scripts" / "setup_m3_ephemeral_postgres.py").read_text(encoding="utf-8")
        self.assertIn('M3_EVALUATOR_CONTAINER") != "true"', setup)
        self.assertIn("postgres_provisioning_must_run_inside_evaluator_container", setup)
        self.assertNotIn("GITHUB_ENV", setup)
        self.assertNotIn("write_github_env", setup)
        self.assertNotIn("mask_github_secret", setup)

    def test_public_output_scanner_rejects_secret_keys_and_requires_exact_score_names(self):
        broker = (ROOT / "scripts" / "run_m3_evaluator_container.py").read_text(encoding="utf-8")
        self.assertIn("expected_score_files", broker)
        self.assertIn("score-{contract['task_id']}-{contract['tier']}-{repetition:02d}.json", broker)
        self.assertIn('any(token in normalized_key for token in ("dsn", "password", "secret"))', broker)
        from scripts.run_m3_evaluator_container import BrokerError, _json_files

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            (output / "attestation.json").write_text(json.dumps({"safe": {"status": "verified"}}))
            self.assertIn("attestation.json", _json_files(output))
            (output / "attestation.json").write_text(json.dumps({"nested": {"db_password": "must-not-escape"}}))
            with self.assertRaises(BrokerError):
                _json_files(output)
            (output / "attestation.json").write_text(json.dumps({"reference_value": "hidden-answer"}))
            with self.assertRaises(BrokerError):
                _json_files(output)

    def test_private_reference_fixture_path_is_image_owned_not_host_mounted(self):
        probe = (ROOT / "scripts" / "m3_evaluator_container_probe.py").read_text(encoding="utf-8")
        broker = (ROOT / "scripts" / "run_m3_evaluator_container.py").read_text(encoding="utf-8")
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        self.assertIn("M3_REFERENCE_FIXTURE_PATH", probe)
        self.assertIn("expected_reference: dict[str, Any] | None = None", probe)
        self.assertIn("reference != expected_reference", probe)
        self.assertNotIn('"--env", "M3_REFERENCE_FIXTURE_PATH"', broker)
        self.assertNotIn("M3_REFERENCE_FIXTURE_PATH:", workflow)

    def test_agent_image_pull_uses_ephemeral_host_auth_and_agent_gets_no_token(self):
        agent_runner = (ROOT / "scripts" / "run_m3_agent_cell.py").read_text(encoding="utf-8")
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        real_agent = workflow.split("real-agent:", 1)[1].split("real-evaluator:", 1)[0]
        self.assertIn("packages: read", real_agent)
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", real_agent)
        self.assertIn('"docker", "login", "ghcr.io"', agent_runner)
        self.assertIn('"docker", "logout", "ghcr.io"', agent_runner)
        self.assertIn('TemporaryDirectory(prefix="m3-agent-docker-config-")', agent_runner)
        self.assertIn('"--pull=never"', agent_runner)
        self.assertIn('env={"PATH": os.environ.get("PATH", ""), "HOME": str(docker_home), "DOCKER_CONFIG": str(docker_home)}', agent_runner)
        self.assertNotIn('"--env", "GITHUB_TOKEN"', agent_runner)

    def test_private_ghcr_pull_uses_ephemeral_host_auth_not_container_environment(self):
        broker = (ROOT / "scripts" / "run_m3_evaluator_container.py").read_text(encoding="utf-8")
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        real_preflight = workflow.split("real-cohort-preflight:", 1)[1].split("real-agent:", 1)[0]
        real_evaluator = workflow.split("real-evaluator:", 1)[1]
        for source in (real_preflight, real_evaluator):
            self.assertIn("packages: read", source)
            self.assertIn("M3_EVALUATOR_REGISTRY_TOKEN: ${{ github.token }}", source)
            self.assertIn("M3_EVALUATOR_REGISTRY_USERNAME: ${{ github.actor }}", source)
        self.assertIn("TemporaryDirectory(prefix=\"m3-evaluator-docker-config-\")", broker)
        self.assertIn('"docker", "login", "ghcr.io"', broker)
        self.assertIn('"--password-stdin"', broker)
        self.assertIn('"docker", "logout", "ghcr.io"', broker)
        self.assertIn("runtime_env = docker_host_env.copy()", broker)
        self.assertIn("manager_env = docker_host_env.copy()", broker)
        self.assertNotIn('"--env", "M3_EVALUATOR_REGISTRY_TOKEN"', broker)
        self.assertNotIn('"--env", "M3_EVALUATOR_REGISTRY_USERNAME"', broker)

    def test_hidden_oracle_package_publish_uses_optional_environment_registry_write_token(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        hidden = workflow.split("hidden-oracle-preflight:", 1)[1].split("real-cohort-authorization:", 1)[0]
        self.assertRegex(hidden, r"\n      packages: write\n")
        self.assertEqual(workflow.count("packages: write"), 1)
        self.assertIn("M3_EVALUATOR_REGISTRY_TOKEN: ${{ secrets.M3_EVALUATOR_REGISTRY_TOKEN || github.token }}", hidden)
        self.assertIn("M3_EVALUATOR_REGISTRY_USERNAME: ${{ secrets.M3_EVALUATOR_REGISTRY_USERNAME || github.actor }}", hidden)
        self.assertIn("M3_EVALUATOR_REGISTRY_TOKEN_SOURCE:", hidden)
        self.assertIn("M3_EVALUATOR_REGISTRY_USERNAME_SOURCE:", hidden)
        self.assertIn("Validate dedicated GHCR credential pairing", hidden)
        self.assertIn('printf \'%s\' "$M3_EVALUATOR_REGISTRY_TOKEN" | docker login ghcr.io -u "$M3_EVALUATOR_REGISTRY_USERNAME" --password-stdin', hidden)
        self.assertNotIn("GITHUB_TOKEN: ${{ github.token }}", hidden)
        self.assertNotIn('printf \'%s\' "$GITHUB_TOKEN" | docker login', hidden)

    def test_hidden_preflight_publishes_only_public_evaluator_image_and_redacted_attestations(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        hidden = workflow.split("hidden-oracle-preflight:", 1)[1].split("real-cohort-authorization:", 1)[0]
        self.assertIn("agent-native-m3-evaluator-hidden-preflight-v2", hidden)
        self.assertNotIn("agent-native-m3-evaluator-evidence-hidden-preflight-v2", hidden)
        self.assertNotIn("private-evidence.enc", hidden)
        self.assertNotIn("gh api --method PATCH", hidden)
        self.assertIn("/users/mojtaba-arvin/packages/container/$package", hidden)
        self.assertIn('[[ "$package_visibility" != "public" ]]', hidden)
        self.assertIn("Change visibility to Public in package settings", hidden)
        self.assertIn('docker pull "$image_digest"', hidden)
        self.assertIn("anonymous_pull_verified", hidden)
        self.assertIn("private_fixture_exported", hidden)
        self.assertLess(hidden.index('docker push "$tag"'), hidden.index('docker pull "$image_digest"'))

    def test_real_evaluator_container_boundary_has_no_host_dsn_or_nested_docker(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        real_preflight = workflow.split("real-cohort-preflight:", 1)[1].split("real-agent:", 1)[0]
        real_evaluator = workflow.split("real-evaluator:", 1)[1]
        for job in (real_preflight, real_evaluator):
            self.assertIn("M3_POSTGRES_ADMIN_PASSWORD:", job)
            self.assertNotIn("M3_POSTGRES_ADMIN_DSN:", job)
            self.assertNotIn("M3_POSTGRES_DSN:", job)
            self.assertNotIn("python scripts/setup_m3_ephemeral_postgres.py", job)
            self.assertIn("run_m3_evaluator_container.py", job)
        self.assertIn("contract_b64:", workflow)
        self.assertIn("M3_VALIDATED_CONTRACT_B64:", real_preflight)
        self.assertIn("M3_VALIDATED_CONTRACT_B64:", real_evaluator)
        broker = (ROOT / "scripts" / "run_m3_evaluator_container.py").read_text(encoding="utf-8")
        entrypoint = (ROOT / "scripts" / "m3_evaluator_container_entrypoint.py").read_text(encoding="utf-8")
        self.assertIn("M3_POSTGRES_DSN", broker)
        self.assertIn("docker_socket_must_not_be_mounted", entrypoint)
        self.assertIn("M3_VALIDATED_CONTRACT_B64", entrypoint)
        self.assertNotIn("/var/run/docker.sock", broker)

    def test_protected_postgres_preflight_uploads_and_reads_back_sanitized_attestation(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        preflight = workflow.split("postgres-custody-preflight:", 1)[1].split("real-cohort-authorization:", 1)[0]
        self.assertIn("Upload sanitized custody attestation", preflight)
        self.assertIn("actions/upload-artifact@v4", preflight)
        self.assertIn("actions/download-artifact@v4", preflight)
        self.assertIn("m3-postgres-custody-preflight-${{ github.run_id }}", preflight)
        self.assertIn("retention-days: 7", preflight)
        self.assertIn("original_bytes != readback_bytes", preflight)
        self.assertIn("m3_custody_attestation_readback_mismatch", preflight)
        self.assertIn('"qualification_eligible": False', preflight)
        self.assertIn('"model_or_cohort_dispatched": False', preflight)


if __name__ == "__main__":
    unittest.main()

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
        self.assertIn("issues: read", job)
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
