from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_json(relative: str) -> dict:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


class RealAgentPinAuditTests(unittest.TestCase):
    def test_e010_runner_and_dispatch_share_an_immutable_source_revision(self):
        runner = (ROOT / "experiments/e010/run_demo.sh").read_text(encoding="utf-8")
        match = re.search(r'^PINNED_REV="([0-9a-f]{40})"$', runner, re.MULTILINE)
        self.assertIsNotNone(match)
        manifest = read_json("experiments/e010/dispatch.json")
        self.assertEqual(manifest["source_revision"], match.group(1))
        self.assertEqual(manifest["source_revision"], "a972418e5795a863a1435bf69cc6592e782c6abd")
        self.assertIn('git worktree add --detach', runner)
        self.assertIn('ACTUAL_REV', runner)

    def test_e007_legacy_entry_point_delegates_to_guarded_factorial_runner(self):
        entry = (ROOT / "experiments/e007/run_second_light.sh").read_text(encoding="utf-8")
        runner = (ROOT / "experiments/e007/run_factorial_pilot.sh").read_text(encoding="utf-8")
        manifest = read_json("experiments/e007/dispatch.json")
        self.assertIn('run_factorial_pilot.sh', entry)
        self.assertIn('exec bash', entry)
        self.assertIn('validate_factorial_dispatch.py', runner)
        self.assertIn('research/reboot-core', runner)
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(len(manifest["cases"]), 4)
        self.assertTrue(manifest["no_apply"])
        self.assertEqual(manifest["status"], "ready_for_manual_dispatch")

    def test_model_candidate_manifest_matches_preserved_immutable_lock(self):
        candidates = read_json("experiments/e007/model_candidates.json")
        lock = read_json("experiments/e007/model-lock.json")
        self.assertEqual(candidates["status"], "provisional_manifest_pinned")
        self.assertEqual(lock["status"], "provisional_pinned_not_qualified")
        self.assertEqual(candidates["runtime"]["image"], lock["runtime"]["image"])
        self.assertEqual(candidates["runtime"]["python_image"], lock["runtime"]["python_image"])
        self.assertEqual(candidates["runtime"]["platform"], lock["runtime"]["platform"])
        self.assertRegex(candidates["runtime"]["image"], r"@sha256:[0-9a-f]{64}$")
        self.assertRegex(candidates["runtime"]["python_image"], r"@sha256:[0-9a-f]{64}$")
        locked = {item["tag"]: item for item in lock["models"]}
        self.assertEqual(set(locked), {item["tag"] for item in candidates["models"]})
        for candidate in candidates["models"]:
            pin = locked[candidate["tag"]]
            self.assertEqual(candidate["manifest_sha256"], pin["manifest_sha256"])
            self.assertEqual(candidate["config_digest"], pin["config_digest"])
            self.assertEqual(candidate["model_size_bytes"], pin["model_size_bytes"])
            self.assertEqual(candidate["quantization_expected"], pin["quantization_level"])
            self.assertRegex(pin["manifest_sha256"], r"^[0-9a-f]{64}$")
            self.assertRegex(pin["config_digest"], r"^sha256:[0-9a-f]{64}$")
            self.assertTrue(pin["layers"])
            for layer in pin["layers"]:
                self.assertRegex(layer["digest"], r"^sha256:[0-9a-f]{64}$")

    def test_container_base_image_and_build_hash_lockfiles_are_consistent(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        base_lock = (ROOT / "container/base-image.lock").read_text(encoding="utf-8")
        docker_pin = re.search(r"^ARG PYTHON_BASE=(.+)$", dockerfile, re.MULTILINE)
        lock_pin = re.search(r"^PYTHON_BASE=(.+)$", base_lock, re.MULTILINE)
        self.assertIsNotNone(docker_pin)
        self.assertIsNotNone(lock_pin)
        self.assertEqual(docker_pin.group(1), lock_pin.group(1))
        self.assertRegex(docker_pin.group(1), r"@sha256:[0-9a-f]{64}$")
        build_lock = (ROOT / "container/build-requirements.lock").read_text(encoding="utf-8")
        hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})", build_lock)
        self.assertGreaterEqual(len(hashes), 2)


if __name__ == "__main__":
    unittest.main()
