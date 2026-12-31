from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import m3_evaluator_container_wrapper as wrapper


class EvaluatorContainerWrapperTests(unittest.TestCase):
    def test_evaluator_docker_context_includes_transitive_runtime_modules(self):
        root = Path(__file__).resolve().parents[1]
        dockerignore = root / "experiments" / "e007" / "evaluator" / "Dockerfile.dockerignore"
        dockerignore_text = dockerignore.read_text(encoding="utf-8")
        self.assertIn("!experiments/e007/m3-cohort-draft-postgres.json", dockerignore_text.splitlines())
        dockerfile = root / "experiments" / "e007" / "evaluator" / "Dockerfile"
        dockerfile_text = dockerfile.read_text(encoding="utf-8")
        self.assertIn("test -s /opt/m3-evaluator/experiments/e007/m3-cohort-draft-postgres.json", dockerfile_text)
        allowed = set(re.findall(r"^!scripts/([A-Za-z0-9_]+)\.py$", dockerignore_text, re.MULTILINE))
        pending = [
            root / "scripts" / "m3_evaluator_container_entrypoint.py",
            root / "scripts" / "m3_evaluator_container_wrapper.py",
            root / "experiments" / "e007" / "evaluator" / "postgres_preflight_entrypoint.py",
        ]
        runtime_modules = {"m3_evaluator_container_entrypoint", "m3_evaluator_container_wrapper"}
        while pending:
            source = pending.pop()
            source_text = source.read_text(encoding="utf-8")
            imports = set(re.findall(r"^\s*from\s+scripts\.([A-Za-z0-9_]+)\s+import", source_text, re.MULTILINE))
            imports.update(re.findall(r"^\s*import\s+scripts\.([A-Za-z0-9_]+)", source_text, re.MULTILINE))
            for module in sorted(imports - runtime_modules):
                runtime_modules.add(module)
                module_path = root / "scripts" / f"{module}.py"
                self.assertTrue(module_path.is_file(), f"runtime module missing from source tree: {module}")
                pending.append(module_path)
        self.assertTrue(runtime_modules <= allowed, f"runtime modules omitted from Docker context: {sorted(runtime_modules - allowed)}")

    def test_import_failure_exposes_only_bounded_module_identifier(self):
        with tempfile.TemporaryDirectory() as temporary:
            stderr = Path(temporary) / "stderr.log"
            stderr.write_text(
                "Traceback (most recent call last):\n"
                "  File \"entrypoint.py\", line 1, in <module>\n"
                "ModuleNotFoundError: No module named 'psycopg'\n",
                encoding="utf-8",
            )
            code = wrapper._safe_failure_code(stderr)
            self.assertEqual(code, "container_missing_dependency:psycopg")
            self.assertNotIn("No module named", code)
            self.assertNotIn("Traceback", code)
            stderr.write_text(
                'ModuleNotFoundError: No module named "psycopg"',
                encoding="utf-8",
            )
            self.assertEqual(
                wrapper._safe_failure_code(stderr),
                "container_missing_dependency:psycopg",
            )

    def test_unknown_pre_main_failure_uses_stable_non_sensitive_code(self):
        with tempfile.TemporaryDirectory() as temporary:
            stderr = Path(temporary) / "stderr.log"
            stderr.write_text("native runtime stopped\n", encoding="utf-8")
            self.assertEqual(
                wrapper._safe_failure_code(stderr),
                "container_entrypoint_failed_before_attestation",
            )

    def test_child_failure_writes_only_sanitized_public_attestation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "public"
            private = root / "private"
            output.mkdir()
            private.mkdir()

            def fake_runner(command, *, cwd, stdout, stderr, check):
                stdout.write(b"private stdout payload")
                stderr.write(b"Traceback (most recent call last):\nRuntimeError: secret DSN was redacted\n")
                return subprocess.CompletedProcess(command, 2)

            code = wrapper.run_entrypoint(
                ["--mode", "hidden-oracle-preflight"],
                root=root,
                output_dir=output,
                private_log_dir=private,
                runner=fake_runner,
            )
            self.assertEqual(code, 2)
            payload = json.loads((output / "failure.json").read_text(encoding="utf-8"))
            self.assertEqual(
                payload,
                {
                    "schema_version": 1,
                    "status": "failed",
                    "error_code": "container_python_exception:RuntimeError",
                },
            )
            self.assertEqual({path.name for path in output.iterdir()}, {"failure.json"})
            self.assertIn("secret DSN", (private / "entrypoint.stderr").read_text(encoding="utf-8"))
            self.assertEqual((output / "failure.json").stat().st_mode & 0o777, 0o600)

    def test_existing_valid_failure_attestation_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "public"
            private = root / "private"
            output.mkdir()
            private.mkdir()
            expected = {
                "schema_version": 1,
                "status": "failed",
                "error_code": "m3_reference_fixture_file_invalid",
            }
            (output / "failure.json").write_text(json.dumps(expected), encoding="utf-8")

            def fake_runner(command, *, cwd, stdout, stderr, check):
                stderr.write(b"RuntimeError: another private message\n")
                return subprocess.CompletedProcess(command, 2)

            wrapper.run_entrypoint(
                ["--mode", "hidden-oracle-preflight"],
                root=root,
                output_dir=output,
                private_log_dir=private,
                runner=fake_runner,
            )
            actual = json.loads((output / "failure.json").read_text(encoding="utf-8"))
            self.assertEqual(actual, expected)

    def test_host_broker_uses_wrapper_and_never_receives_raw_container_logs(self):
        broker = (Path(__file__).resolve().parents[1] / "scripts" / "run_m3_evaluator_container.py").read_text(encoding="utf-8")
        self.assertIn("scripts/m3_evaluator_container_wrapper.py", broker)
        self.assertIn("failure_attestation_missing:docker_exit_", broker)
        self.assertIn("stdout=subprocess.DEVNULL", broker)
        self.assertIn("stderr=subprocess.DEVNULL", broker)

    def test_success_does_not_create_failure_attestation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "public"
            private = root / "private"
            output.mkdir()
            private.mkdir()

            def fake_runner(command, *, cwd, stdout, stderr, check):
                stdout.write(b"internal success output")
                return subprocess.CompletedProcess(command, 0)

            code = wrapper.run_entrypoint(
                ["--mode", "hidden-oracle-preflight"],
                root=root,
                output_dir=output,
                private_log_dir=private,
                runner=fake_runner,
            )
            self.assertEqual(code, 0)
            self.assertEqual(list(output.iterdir()), [])
            self.assertEqual({path.name for path in private.iterdir()}, {
                "entrypoint.stdout",
                "entrypoint.stderr",
            })


if __name__ == "__main__":
    unittest.main()
