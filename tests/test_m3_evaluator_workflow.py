from __future__ import annotations

import ast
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


class SandboxProbeUnitTests(unittest.TestCase):
    def _valid_report(self):
        return {
            "effective_uid": 1001,
            "root_read_only": True,
            "tmp_noexec": True,
            "no_new_privileges": True,
            "effective_capabilities_hex": "0",
            "outbound_network_blocked": True,
            "memory_limit_bytes": 2 * 1024**3,
            "cpu_quota_cores": 1.0,
            "pids_limit": 64,
            "output_mount_writable": True,
        }

    def test_parses_cgroup_limits(self):
        self.assertEqual(parse_positive_limit("2147483648", "memory.max"), 2147483648)
        self.assertEqual(parse_cpu_quota("50000 100000"), 0.5)

    def test_rejects_unbounded_or_malformed_cgroup_limits(self):
        with self.assertRaises(SandboxProbeError):
            parse_positive_limit("max", "pids.max")
        with self.assertRaises(SandboxProbeError):
            parse_cpu_quota("max 100000")

    def test_validates_runtime_sandbox_attestation_fail_closed(self):
        report = self._valid_report()
        validate_sandbox_report(report)
        report["outbound_network_blocked"] = False
        with self.assertRaises(SandboxProbeError):
            validate_sandbox_report(report)

    def test_rejects_boolean_cgroup_limits(self):
        report = self._valid_report()
        report["memory_limit_bytes"] = True
        with self.assertRaises(SandboxProbeError):
            validate_sandbox_report(report)


    def test_rejects_root_and_nonzero_effective_capabilities(self):
        for field, value in (("effective_uid", 0), ("effective_capabilities_hex", "1")):
            report = self._valid_report()
            report[field] = value
            with self.subTest(field=field), self.assertRaises(SandboxProbeError):
                validate_sandbox_report(report)

    def test_rejects_each_missing_runtime_restriction(self):
        for field in (
            "root_read_only",
            "tmp_noexec",
            "no_new_privileges",
            "outbound_network_blocked",
            "output_mount_writable",
        ):
            report = self._valid_report()
            report[field] = False
            with self.subTest(field=field), self.assertRaises(SandboxProbeError):
                validate_sandbox_report(report)

    def test_rejects_resource_limits_outside_smoke_contract(self):
        invalid_reports = (
            {"memory_limit_bytes": 2 * 1024**3 + 1},
            {"memory_limit_bytes": 0},
            {"cpu_quota_cores": 1.02},
            {"cpu_quota_cores": True},
            {"pids_limit": 65},
            {"pids_limit": 0},
        )
        for changes in invalid_reports:
            report = self._valid_report()
            report.update(changes)
            with self.subTest(changes=changes), self.assertRaises(SandboxProbeError):
                validate_sandbox_report(report)

    def test_rejects_malformed_capability_masks(self):
        for value in ("", "not-hex", "-1"):
            report = self._valid_report()
            report["effective_capabilities_hex"] = value
            with self.subTest(value=value), self.assertRaises(SandboxProbeError):
                validate_sandbox_report(report)

    def test_evaluator_score_contains_both_sandbox_attestations(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "agent-output"
            output = root / "evaluator-output" / "score.json"
            report = self._valid_report()
            candidate_path, _ = write_candidate(workspace, report)
            score = evaluate_candidate(workspace, candidate_path, output, sandbox_report=report)
            self.assertEqual(score["agent_sandbox"], report)
            self.assertEqual(score["evaluator_sandbox"], report)
            self.assertNotIn("oracle_path", score)


class M3EvaluatorTopologyTests(unittest.TestCase):
    def test_deterministic_agent_stub_emits_no_apply_candidate_and_trace(self):
        with tempfile.TemporaryDirectory() as temp:
            candidate_path, trace_path = write_candidate(temp)
            candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
            trace = json.loads(trace_path.read_text(encoding="utf-8"))
            self.assertTrue(candidate["no_apply"])
            self.assertFalse(candidate["apply_invoked"])
            hashes = {candidate["phases"][phase]["candidate_sha256"] for phase in ("proposal", "validation", "plan")}
            self.assertEqual(len(hashes), 1)
            self.assertEqual(trace["candidate_sha256"], next(iter(hashes)))

    def test_evaluator_uses_private_synthetic_oracle_and_emits_only_public_score(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "agent-output"
            output = root / "evaluator-output" / "score.json"
            candidate_path, _ = write_candidate(workspace)
            score = evaluate_candidate(workspace, candidate_path, output)
            persisted = json.loads(output.read_text(encoding="utf-8"))
            self.assertTrue(score["passed"])
            self.assertEqual(score, persisted)
            self.assertFalse(score["oracle_path_disclosed"])
            self.assertFalse(score["oracle_contents_disclosed"])
            self.assertNotIn("oracle_path", score)
            self.assertNotIn("oracle", score)

    def test_evaluator_rejects_candidate_payload_changed_after_hashing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "agent-output"
            candidate_path, _ = write_candidate(workspace)
            candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
            candidate["candidate"]["value"]["quantity"] = 999
            candidate_path.write_text(json.dumps(candidate), encoding="utf-8")
            with self.assertRaises(EvaluatorBoundaryError):
                evaluate_candidate(workspace, candidate_path, root / "score.json")

    def test_evaluator_rejects_symlink_candidate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "agent-output"
            candidate_path, _ = write_candidate(workspace)
            symlink = workspace / "candidate-link.json"
            symlink.symlink_to(candidate_path)
            with self.assertRaises(EvaluatorBoundaryError):
                evaluate_candidate(workspace, symlink, root / "score.json")

    def test_evaluator_rejects_apply_invocation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "agent-output"
            candidate_path, _ = write_candidate(workspace)
            candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
            candidate["apply_invoked"] = True
            candidate_path.write_text(json.dumps(candidate), encoding="utf-8")
            with self.assertRaises(EvaluatorBoundaryError):
                evaluate_candidate(workspace, candidate_path, root / "score.json")

class PrivateReferenceFixtureTests(unittest.TestCase):
    def test_fixture_and_manifest_paths_are_selected_inside_evaluator_container(self):
        setup = (ROOT / "scripts" / "setup_m3_ephemeral_postgres.py").read_text(encoding="utf-8")
        probe = (ROOT / "scripts" / "m3_evaluator_container_probe.py").read_text(encoding="utf-8")
        broker = (ROOT / "scripts" / "run_m3_evaluator_container.py").read_text(encoding="utf-8")
        self.assertIn("fixture_path: Path | None = None", setup)
        self.assertIn("manifest_path: Path | None = None", setup)
        self.assertIn("M3_REFERENCE_FIXTURE_PATH", setup)
        self.assertIn("M3_REFERENCE_MANIFEST_PATH", setup)
        self.assertIn("M3_REFERENCE_FIXTURE_PATH", probe)
        self.assertNotIn('"--env", "M3_REFERENCE_FIXTURE_PATH"', broker)
        self.assertNotIn('"--env", "M3_REFERENCE_MANIFEST_PATH"', broker)

class PublicOutputScannerTests(unittest.TestCase):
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


class HiddenOracleWorkflowContractTests(unittest.TestCase):
    def test_protected_dispatch_is_main_only_owner_gated_and_non_executing(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        self.assertIn("hidden-oracle-preflight", workflow)
        self.assertIn('test "$REF_NAME" = "refs/heads/main"', workflow)
        self.assertIn('test "$EVENT_NAME" = "workflow_dispatch"', workflow)
        self.assertIn('test "$EXECUTION_AUTHORIZED" = "false"', workflow)
        self.assertIn('test "$GATEWAY_REQUESTER_ID" = "6056661"', workflow)
        self.assertIn('test "$GATEWAY_REQUESTER_LOGIN" = "mojtaba-arvin"', workflow)
        self.assertIn('test "$TARGET_ISSUE_NUMBER" = "564"', workflow)
        self.assertIn('TARGET_ISSUE_NUMBER: "564"', workflow)
        validator = (ROOT / "scripts" / "validate_m3_gateway_dispatch.py").read_text(encoding="utf-8")
        self.assertNotIn('str(inputs.get("target_issue_number"))', validator)
        self.assertIn("hidden-oracle-authorization:", workflow)
        self.assertIn("hidden-oracle-preflight:", workflow)
        self.assertIn("qualification_eligible", workflow)
        self.assertIn("model_or_cohort_dispatched", workflow)
        self.assertIn("no_apply", workflow)

    def test_evaluator_probe_exposes_only_bounded_failure_codes(self):
        probe = (ROOT / "scripts" / "m3_evaluator_container_probe.py").read_text(encoding="utf-8")
        self.assertIn('re.fullmatch(r"[a-z0-9_.:-]{1,160}", message)', probe)
        self.assertIn('"m3_container_unhandled_error"', probe)
        self.assertIn('"error_type": type(error).__name__', probe)

    def test_model_tier_is_optional_with_a_strong_default(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        tier_block = workflow.split("      tier:", 1)[1].split("      cell_id:", 1)[0]
        self.assertIn("required: false", tier_block)
        self.assertIn("default: strong", tier_block)

    def test_dispatch_input_count_respects_github_limit(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        section = workflow.split("  workflow_dispatch:\n", 1)[1].split("\npermissions:", 1)[0]
        inputs = re.findall(r"^      ([a-z][a-z0-9_]*):\s*$", section, flags=re.MULTILINE)
        self.assertLessEqual(len(inputs), 10, inputs)
        self.assertEqual(len(inputs), len(set(inputs)))

    def test_public_image_and_redacted_attestations_never_export_hidden_material(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        for marker in (
            "packages: write",
            "docker logout ghcr.io",
            'docker pull "$image_digest"',
            "anonymous_pull_verified",
            "public_image_package",
            "validate_m3_hidden_oracle_public.py",
            "private_fixture_exported",
            "private_seed_exported",
            "raw_trace_exported",
            "retention-days: 90",
        ):
            self.assertIn(marker, workflow)
        self.assertNotIn("agent-native-m3-evaluator-evidence-hidden-preflight-v2", workflow)
        self.assertNotIn("private-evidence.enc", workflow)
        dockerfile = (ROOT / "experiments" / "e007" / "evaluator" / "Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn(".private-evidence.key", dockerfile)
        self.assertNotIn("M3_PRIVATE_EVIDENCE_KEY_PATH", dockerfile)

    def test_pull_request_ci_exercises_hidden_oracle_without_exporting_private_evidence(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator-container-ci.yml").read_text(encoding="utf-8")
        self.assertIn("hidden-oracle-preflight", workflow)
        self.assertNotIn("verify-private-evidence", workflow)
        self.assertNotIn("private-evidence.enc", workflow)
        self.assertIn("M3_POSTGRES_SERVICE_CONTAINER: ${{ job.services.postgres.id }}", workflow)
        self.assertIn("private_fixture_exported", workflow)
        self.assertIn("model_or_cohort_dispatched", workflow)
        self.assertNotIn("workflow_dispatch:", workflow)


class PostgresCustodyWorkflowContractTests(unittest.TestCase):
    def _extract_expected_mapping(self, source: str, marker: str) -> dict:
        marker_start = source.index(marker) + len(marker)
        start = source.index("{", marker_start)
        depth = 0
        for index in range(start, len(source)):
            if source[index] == "{":
                depth += 1
            elif source[index] == "}":
                depth -= 1
                if depth == 0:
                    return ast.literal_eval(source[start : index + 1])
        self.fail(f"unterminated expected mapping after {marker!r}")

    def test_postgres_workflow_and_container_smoke_share_exact_attestation_schema(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-evaluator.yml").read_text(encoding="utf-8")
        smoke = (ROOT / "scripts" / "m3_evaluator_internal_network_smoke.sh").read_text(encoding="utf-8")
        workflow_expected = self._extract_expected_mapping(workflow, "if evidence != ")
        readback_expected = self._extract_expected_mapping(workflow, "          expected = ")
        smoke_expected = self._extract_expected_mapping(smoke, "expected = ")
        self.assertEqual(workflow_expected, smoke_expected)
        self.assertEqual(readback_expected, smoke_expected)
