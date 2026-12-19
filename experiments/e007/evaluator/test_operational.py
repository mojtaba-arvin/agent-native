from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from evaluator.adapter import AdapterError, SandboxLimits, build_evaluator_command, classify_trial_failure, run_evaluator, validate_run_lock
    from evaluator.repeated_trials import TrialError, aggregate_trials
    from evaluator.telemetry import TelemetryError, normalize_ollama, normalize_openai_compatible, normalize_usage, preserve_raw_trace
except ModuleNotFoundError:
    from adapter import AdapterError, SandboxLimits, build_evaluator_command, classify_trial_failure, run_evaluator, validate_run_lock
    from repeated_trials import TrialError, aggregate_trials
    from telemetry import TelemetryError, normalize_ollama, normalize_openai_compatible, normalize_usage, preserve_raw_trace



class TelemetryTests(unittest.TestCase):
    def test_missing_fields_remain_unknown_not_zero(self):
        usage = normalize_usage({})
        self.assertIsNone(usage.input_tokens)
        self.assertIsNone(usage.output_tokens)
        self.assertIsNone(usage.cost_usd)
        self.assertIsNone(usage.tool_calls)
        self.assertIsNone(usage.retries)
        self.assertIsNone(usage.interventions)
        self.assertIsNone(usage.as_dict()["total_tokens"])

    def test_openai_compatible_usage_is_normalized(self):
        usage = normalize_openai_compatible({"usage": {"prompt_tokens": 12, "completion_tokens": 7}})
        self.assertEqual((usage.input_tokens, usage.output_tokens), (12, 7))
        self.assertEqual(usage.as_dict()["total_tokens"], 19)
        self.assertIsNone(usage.cost_usd)
        raw = {"usage": {"prompt_tokens": 12, "completion_tokens": 7}}
        self.assertEqual(usage.raw_sha256, hashlib.sha256(json.dumps(raw, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest())

    def test_ollama_usage_does_not_invent_cost_or_tool_counts(self):
        usage = normalize_ollama({"prompt_eval_count": 8, "eval_count": 4})
        self.assertEqual((usage.input_tokens, usage.output_tokens), (8, 4))
        self.assertIsNone(usage.cost_usd)
        self.assertIsNone(usage.tool_calls)

    def test_partial_usage_is_not_reported_as_complete(self):
        usage = normalize_openai_compatible({"usage": {"prompt_tokens": 8}})
        self.assertEqual(usage.input_tokens, 8)
        self.assertIsNone(usage.output_tokens)
        self.assertIsNone(usage.as_dict()["total_tokens"])

    def test_malformed_and_non_finite_usage_rejected(self):
        for record in ({"input_tokens": -1}, {"output_tokens": True}, {"cost_usd": float("nan")}, {"tool_calls": 1.5}):
            with self.subTest(record=record), self.assertRaises(TelemetryError):
                normalize_usage(record)

    def test_contradictory_provider_fields_rejected(self):
        with self.assertRaisesRegex(TelemetryError, "contradictory_input_tokens"):
            normalize_openai_compatible({"input_tokens": 10, "usage": {"prompt_tokens": 11}})

    def test_non_object_usage_rejected(self):
        with self.assertRaises(TelemetryError):
            normalize_openai_compatible({"usage": []})

    def test_raw_trace_is_preserved_byte_for_byte_and_create_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, destination = root / "raw.jsonl", root / "evidence" / "raw.jsonl"
            original = b'{"event":"provider\\nraw"}\\n'
            source.write_bytes(original)
            evidence = preserve_raw_trace(source, destination)
            self.assertEqual(destination.read_bytes(), original)
            self.assertEqual(evidence["bytes"], len(original))
            with self.assertRaisesRegex(TelemetryError, "destination_exists"):
                preserve_raw_trace(source, destination)


class RepeatedTrialTests(unittest.TestCase):
    def rows(self):
        return [
            {"trial_id": "t1", "task_id": "crud", "candidate_id": "model-a", "randomized_order": 2, "accepted": True, "input_tokens": 100, "cost_usd": None},
            {"trial_id": "t2", "task_id": "crud", "candidate_id": "model-a", "randomized_order": 1, "accepted": False, "input_tokens": None, "cost_usd": 0.02},
            {"trial_id": "t3", "task_id": "crud", "candidate_id": "model-a", "randomized_order": 3, "accepted": True, "input_tokens": 120, "cost_usd": 0.03},
        ]

    def test_randomized_repeated_trials_and_confidence_intervals(self):
        first = aggregate_trials(self.rows(), seed=42, bootstrap_samples=1000)
        second = aggregate_trials(self.rows(), seed=42, bootstrap_samples=1000)
        self.assertEqual(first, second)
        group = first["groups"][0]
        self.assertEqual(group["accepted"], 2)
        self.assertIsNotNone(group["acceptance_wilson_95"])
        self.assertEqual(group["randomized_order"], [1, 2, 3])
        self.assertFalse(group["metrics"]["input_tokens"]["complete"])
        self.assertEqual(group["metrics"]["input_tokens"]["observed"], 2)
        self.assertFalse(group["metrics"]["cost_usd"]["complete"])
        self.assertEqual(group["metrics"]["cost_usd"]["observed"], 2)

    def test_duplicate_trial_id_rejected(self):
        rows = self.rows()
        rows[1]["trial_id"] = "t1"
        with self.assertRaises(TrialError):
            aggregate_trials(rows, bootstrap_samples=1000)

    def test_duplicate_randomized_order_rejected_as_contradiction(self):
        rows = self.rows()
        rows[1]["randomized_order"] = 2
        with self.assertRaisesRegex(TrialError, "duplicate_randomized_order"):
            aggregate_trials(rows, bootstrap_samples=1000)

    def test_malformed_metrics_rejected(self):
        rows = self.rows()
        rows[0]["cost_usd"] = -0.1
        with self.assertRaises(TrialError):
            aggregate_trials(rows, bootstrap_samples=1000)


class EvaluatorAdapterTests(unittest.TestCase):
    def lock(self):
        return {
            "schema_version": 2,
            "provider": "local-ollama",
            "model_id": "provider/model",
            "model_revision": "sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            "tool_catalog_version": "tools-v1",
            "tool_policy_sha256": "a" * 64,
            "context_limit": 8192,
            "corpus_sha256": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
            "trace_schema_sha256": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
            "postgres_reference": {
                "connection_secret_env": "M3_POSTGRES_DSN",
                "evaluator_role": "m3_evaluator",
                "schema": "m3_reference",
                "manifest_table": "dataset_manifest",
                "schema_revision": "schema-v1",
                "dataset_revision": "dataset-v1",
                "dataset_sha256": "a" * 64,
                "require_tls": True,
            },
            "randomization_seed": 42,
            "repetitions": 5,
            "limits": {"cpus": 2.0, "memory": "4g", "pids": 128, "wall_seconds": 900},
            "agent_image": "registry.example/agent@sha256:" + "b" * 64,
            "evaluator_image": "registry.example/evaluator@sha256:" + "c" * 64,
            "evaluator_command": ["python", "-m", "private_evaluator"],
        }

    def test_run_lock_requires_digest_pins(self):
        validate_run_lock(self.lock())
        bad = self.lock()
        bad["evaluator_image"] = "registry.example/evaluator:latest"
        with self.assertRaises(AdapterError):
            validate_run_lock(bad)

    def test_command_is_networkless_and_readonly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            private = root / "evaluator-private"
            workspace.mkdir()
            private.mkdir(mode=0o700)
            candidate = workspace / "candidate.json"
            oracle = private / "oracle.json"
            candidate.write_text("{}")
            oracle.write_text("{}")
            oracle.chmod(0o600)
            command = build_evaluator_command(
                image=self.lock()["evaluator_image"], workspace=workspace, candidate=candidate,
                oracle=oracle, output=root / "out", command=["python", "evaluate.py"],
                limits=SandboxLimits(),
            )
            self.assertIn("--network=none", command)
            self.assertIn("--read-only", command)
            self.assertIn("--cap-drop=ALL", command)
            self.assertTrue(any("dst=/evaluator/oracle,readonly" in x for x in command))

    def test_symlink_inputs_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            private = root / "evaluator-private"
            workspace.mkdir()
            private.mkdir(mode=0o700)
            real = workspace / "real"
            real.write_text("{}")
            link = workspace / "link"
            link.symlink_to(real)
            oracle = private / "oracle"
            oracle.write_text("{}")
            oracle.chmod(0o600)
            with self.assertRaisesRegex(AdapterError, "must_not_be_symlinks"):
                build_evaluator_command(
                    image=self.lock()["evaluator_image"], workspace=workspace, candidate=link,
                    oracle=oracle, output=root / "out", command=["python", "evaluate.py"],
                )

    def test_failure_domains_are_distinct(self):
        self.assertEqual(classify_trial_failure(sandbox_ok=False), "sandbox_failure")
        self.assertEqual(classify_trial_failure(agent_exit=1, evaluator_exit=0), "agent_failure")
        self.assertEqual(classify_trial_failure(agent_exit=0, evaluator_exit=1), "evaluator_failure")
        self.assertEqual(classify_trial_failure(agent_exit=0, evaluator_exit=0), "completed")
        self.assertEqual(classify_trial_failure(agent_exit=0, evaluator_exit=0, evaluator_timed_out=True), "evaluator_timeout")
        self.assertEqual(classify_trial_failure(agent_exit=-1, agent_timed_out=True, evaluator_exit=0), "agent_timeout")
        self.assertEqual(classify_trial_failure(agent_exit=0, evaluator_exit=None), "evaluator_not_started")


    def test_evaluator_output_is_retained_privately_but_never_returned(self):
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "private"
            result = run_evaluator(
                [sys.executable, "-c",
                 "import sys; print('oracle-secret'); print('private-diagnostic', file=sys.stderr)"],
                timeout=5,
                private_log_dir=private,
            )
            self.assertEqual(result["status"], "evaluator_passed")
            self.assertNotIn("oracle-secret", json.dumps(result))
            self.assertNotIn("private-diagnostic", json.dumps(result))
            stdout = private / "evaluator.stdout.raw"
            stderr = private / "evaluator.stderr.raw"
            self.assertEqual(stdout.read_text(encoding="utf-8"), "oracle-secret" + chr(10))
            self.assertEqual(stderr.read_text(encoding="utf-8"), "private-diagnostic" + chr(10))
            self.assertEqual(result["stdout_sha256"], hashlib.sha256(stdout.read_bytes()).hexdigest())
            self.assertEqual(result["stderr_sha256"], hashlib.sha256(stderr.read_bytes()).hexdigest())
            self.assertEqual(result["stdout_bytes"], stdout.stat().st_size)
            self.assertEqual(private.stat().st_mode & 0o777, 0o700)
            self.assertEqual(stdout.stat().st_mode & 0o777, 0o600)
            self.assertEqual(stderr.stat().st_mode & 0o777, 0o600)

    def test_evaluator_rejects_world_readable_private_log_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "public"
            private.mkdir(mode=0o755)
            private.chmod(0o755)
            with self.assertRaisesRegex(AdapterError, "private_log_dir_must_be_owner_only_0700"):
                run_evaluator(
                    [sys.executable, "-c", "print('not-run')"],
                    timeout=5,
                    private_log_dir=private,
                )

    def test_evaluator_rejects_symlinked_private_log_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "private"
            target.mkdir(mode=0o700)
            link = root / "private-link"
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(AdapterError, "private_log_dir_must_not_traverse_symlink"):
                run_evaluator(
                    [sys.executable, "-c", "print('not-run')"],
                    timeout=5,
                    private_log_dir=link,
                )

    def test_evaluator_timeout_keeps_partial_output_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "private"
            result = run_evaluator(
                [sys.executable, "-c",
                 "import time; print('partial-oracle-secret', flush=True); time.sleep(3)"],
                timeout=1,
                private_log_dir=private,
            )
            self.assertEqual(result["status"], "evaluator_timeout")
            self.assertNotIn("partial-oracle-secret", json.dumps(result))
            self.assertIn("partial-oracle-secret", (private / "evaluator.stdout.raw").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
