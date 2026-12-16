from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from validate_factorial_dispatch import DispatchValidationError, validate_dispatch


ROOT = Path(__file__).resolve().parents[2]
MANIFEST = Path(__file__).parent / "dispatch-v2.json"


class FactorialDispatchTests(unittest.TestCase):
    def _copy_fixture(self, temporary: str) -> tuple[Path, Path]:
        root = Path(temporary)
        eval_dir = root / "experiments" / "e007" / "evals"
        eval_dir.mkdir(parents=True)
        (root / "experiments" / "e009").mkdir(parents=True)
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        for item in manifest["cases"]:
            source = ROOT / item["case_path"]
            shutil.copy2(source, eval_dir / source.name)
        target_manifest = root / "experiments" / "e007" / "dispatch-v2.json"
        target_manifest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return root, target_manifest

    def test_checked_in_manifest_validates_as_four_matched_cells(self):
        manifest, rows = validate_dispatch(ROOT, MANIFEST)
        self.assertEqual(manifest["status"], "ready_for_manual_dispatch")
        self.assertEqual(manifest["agent_protocol_version"], "e009-next-actions-advisory-v1")
        self.assertTrue(manifest["no_apply"])
        self.assertEqual(len(rows), 4)
        self.assertEqual(
            {(row["proposal_mode"], row["base_disclosure"]) for row in rows},
            {
                ("snapshot", "per_operation"),
                ("delta", "per_operation"),
                ("snapshot", "upfront_full"),
                ("delta", "upfront_full"),
            },
        )
        self.assertEqual(
            [(row["proposal_mode"], row["base_disclosure"]) for row in rows],
            [
                ("snapshot", "per_operation"),
                ("delta", "upfront_full"),
                ("delta", "per_operation"),
                ("snapshot", "upfront_full"),
            ],
        )

    def test_protocol_version_must_match_the_manifest_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, manifest_path = self._copy_fixture(temporary)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["agent_protocol_version"] = "stale-protocol"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(DispatchValidationError, "agent_protocol_version_mismatch"):
                validate_dispatch(root, manifest_path)
    def test_case_eval_id_must_match_manifest_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, manifest_path = self._copy_fixture(temporary)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["cases"][0]["eval_id"] = "different-eval-id"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(DispatchValidationError, "identity_or_settings_mismatch"):
                validate_dispatch(root, manifest_path)


    def test_case_content_must_match_pre_registered_git_blob_sha(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, manifest_path = self._copy_fixture(temporary)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            case_path = root / manifest["cases"][0]["case_path"]
            case = json.loads(case_path.read_text(encoding="utf-8"))
            case["purpose"] = "tampered after preregistration"
            case_path.write_text(json.dumps(case, indent=2), encoding="utf-8")
            with self.assertRaisesRegex(DispatchValidationError, "case_blob_sha_mismatch"):
                validate_dispatch(root, manifest_path)

    def test_duplicate_factorial_cell_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, manifest_path = self._copy_fixture(temporary)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["cases"][1]["proposal_mode"] = manifest["cases"][0]["proposal_mode"]
            manifest["cases"][1]["base_disclosure"] = manifest["cases"][0]["base_disclosure"]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(DispatchValidationError, "duplicate"):
                validate_dispatch(root, manifest_path)


    def test_execution_order_must_be_a_complete_pre_registered_permutation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, manifest_path = self._copy_fixture(temporary)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["execution_order"] = ["A", "A", "C", "D"]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(DispatchValidationError, "execution_order_invalid"):
                validate_dispatch(root, manifest_path)


    def test_randomization_seed_must_reproduce_the_recorded_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, manifest_path = self._copy_fixture(temporary)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["randomization_seed"] = 20261118
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(DispatchValidationError, "execution_order_invalid"):
                validate_dispatch(root, manifest_path)

    def test_model_budget_change_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, manifest_path = self._copy_fixture(temporary)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["model_settings"]["max_input_tokens"] += 1
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(DispatchValidationError, "model_or_budget_changed"):
                validate_dispatch(root, manifest_path)



    def test_tsv_rows_are_real_tabs_and_shell_parser_preserves_all_columns(self):
        completed = subprocess.run(
            [
                "python",
                str(Path(__file__).parent / "validate_factorial_dispatch.py"),
                "--root", str(ROOT),
                "--manifest", str(MANIFEST),
                "--format", "tsv",
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        rows = completed.stdout.splitlines()
        self.assertEqual(len(rows), 4)
        fields = rows[0].split("\t")
        self.assertEqual(len(fields), 15)
        self.assertTrue(fields[0].startswith("experiments/e007/evals/"))
        self.assertIn(fields[2], {"snapshot", "delta"})
        self.assertIn(fields[3], {"per_operation", "upfront_full"})
        self.assertEqual(fields[4], "upfront")
        self.assertEqual(fields[5], "1")
        script = (Path(__file__).parent / "run_factorial_pilot.sh").read_text(encoding="utf-8")
        command_start = script.index('  python "$WORKTREE/experiments/e007/eval_runner.py"')
        command_end = script.index('  EXIT_CODE=$?', command_start)
        command_lines = script[command_start:command_end].splitlines()
        self.assertGreater(len(command_lines), 10)
        for line in command_lines[:-1]:
            self.assertTrue(line.endswith("\\"), f"missing shell continuation: {line!r}")
            self.assertFalse(line.endswith("\\\\"), f"escaped continuation does not join next line: {line!r}")
        self.assertIn('CASE_PATH="$(printf \'%s\\n\' "$row" | cut -f1)"', script)
        self.assertIn('MAX_WALL="$(printf \'%s\\n\' "$row" | cut -f15)"', script)
        self.assertIn(r"printf '%s\t%s\t%s\t%s\t%s\n'", script)

    def test_second_light_compatibility_entrypoint_cannot_bypass_factorial_runner(self):
        legacy = (Path(__file__).parent / "run_second_light.sh").read_text(encoding="utf-8")
        self.assertIn('exec bash "$(dirname "$0")/run_factorial_pilot.sh" "$@"', legacy)

    def test_factorial_runner_runs_gateway_security_regressions_before_model_calls(self):
        script = (Path(__file__).parent / "run_factorial_pilot.sh").read_text(encoding="utf-8")
        model_call = 'python "$WORKTREE/experiments/e007/eval_runner.py"'
        self.assertIn("test_agent_gateway.py", script)
        self.assertIn("test_local_agent.py", script)
        self.assertIn("test_delta_materializer.py", script)
        self.assertLess(script.index("test_agent_gateway.py"), script.index(model_call))
        self.assertLess(script.index("test_local_agent.py"), script.index(model_call))
        self.assertLess(script.index("test_delta_materializer.py"), script.index(model_call))

    def test_pilot_shell_entrypoint_passes_bash_syntax_check(self):
        script = Path(__file__).parent / "run_factorial_pilot.sh"
        completed = subprocess.run(
            ["bash", "-n", str(script)],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_pilot_aborts_only_on_invalid_shared_infrastructure_evidence(self):
        script = (Path(__file__).parent / "run_factorial_pilot.sh").read_text(encoding="utf-8")
        self.assertIn("pilot_guard.py", script)
        self.assertIn("not_started_infrastructure_abort", script)
        self.assertIn("Stopping matched cohort before further model calls", script)
        self.assertIn("all matched cells remain comparable", (Path(__file__).parent / "README.md").read_text(encoding="utf-8"))

    def test_dispatch_cannot_enable_apply_or_unapproved_status(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, manifest_path = self._copy_fixture(temporary)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["no_apply"] = False
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(DispatchValidationError, "no_apply_policy"):
                validate_dispatch(root, manifest_path)


if __name__ == "__main__":
    unittest.main()
