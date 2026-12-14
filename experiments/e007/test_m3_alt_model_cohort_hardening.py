from __future__ import annotations

# Regression coverage for fail-closed bootstrap and immutable offline verification.

import hashlib
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from m3_alt_model_cohort import collect, model_manifest_path, observed_model, seal, verify


def digest(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


class AlternativeModelLockHardeningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.model_dir = self.root / "models"
        self.details_dir = self.root / "details"
        self.details_dir.mkdir()
        self.tag = "qwen3:1.7b"
        self.model = {"tier": "weak", "tag": self.tag, "quantization_expected": "Q4_K_M"}
        self.manifest_path = model_manifest_path(self.model_dir, self.tag)
        self.manifest_path.parent.mkdir(parents=True)
        self.details_path = self.details_dir / (hashlib.sha256(self.tag.encode()).hexdigest() + ".json")
        self.write_manifest()
        self.details_path.write_text(json.dumps({"details": {
            "quantization_level": "Q4_K_M", "parameter_size": "1.8B",
            "format": "gguf", "family": "qwen3",
        }}), encoding="utf-8")
        self.candidates = self.root / "candidates.json"
        self.candidates.write_text(json.dumps({
            "schema_version": 2, "no_apply": True, "cohort": "m3-007-test", "status": "bootstrap_pending",
            "runtime": {"version": "0.40.15", "image": "ollama@sha256:" + "a" * 64},
            "models": [self.model],
            "policy": {"paid_api_usd_ceiling": 0, "gpu_allowed": False, "apply_enabled": False},
        }), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def write_manifest(self, layers=None):
        value = {
            "schemaVersion": 2,
            "config": {"digest": digest("config"), "size": 512},
            "layers": layers if layers is not None else [{
                "digest": digest("model"), "size": 123,
                "mediaType": "application/vnd.ollama.image.model",
            }],
        }
        self.manifest_path.write_text(json.dumps(value), encoding="utf-8")

    def observed(self):
        return observed_model(self.model_dir, self.model, {"details": {
            "quantization_level": "Q4_K_M", "parameter_size": "1.8B",
            "format": "gguf", "family": "qwen3",
        }})

    def sealed(self):
        observation = self.root / "observation.json"
        observation.write_text(json.dumps({
            "cohort": "m3-007-test", "source_sha": "source-sha",
            "bootstrap_run_id": "100", "observed_at": "2026-11-29T00:00:00Z",
            "runtime": {"version": "0.40.15", "image": "ollama@sha256:" + "a" * 64},
            "runtime_observed": "ollama version 0.40.15", "runner": {"logical_cpu_count": 2},
            "models": [self.observed()],
            "policy": {"paid_api_usd_ceiling": 0, "gpu_allowed": False, "apply_enabled": False},
        }), encoding="utf-8")
        sealed_candidates, lock = self.root / "sealed.json", self.root / "lock.json"
        seal(Namespace(candidates=self.candidates, observation=observation, source_sha="source-sha",
                       candidates_output=sealed_candidates, lock_output=lock))
        return sealed_candidates, lock

    def test_collect_preserves_host_runner_measurement(self):
        runner = {
            "os": "Linux-test",
            "architecture": "x86_64",
            "logical_cpu_count": 8,
            "memory_total_bytes": 32 * 1024**3,
            "model_disk_total_bytes": 100 * 1024**3,
            "model_disk_free_bytes": 80 * 1024**3,
        }
        runner_path = self.root / "runner-info.json"
        runner_path.write_text(json.dumps(runner), encoding="utf-8")
        output = self.root / "bootstrap-observation.json"
        collect(Namespace(
            candidates=self.candidates,
            model_dir=self.model_dir,
            details_dir=self.details_dir,
            output=output,
            source_sha="source-sha",
            run_id="100",
            observed_at="2026-11-30T00:00:00Z",
            ollama_version="ollama version 0.40.15",
            runner_info=runner_path,
        ))
        observation = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(observation["runner"], runner)

    def test_malformed_manifest_fails_closed(self):
        self.manifest_path.write_text("{not-json", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            self.observed()

    def test_missing_layers_fails_closed(self):
        self.write_manifest(layers=[])
        with self.assertRaisesRegex(ValueError, "model_layers_invalid"):
            self.observed()

    def test_changed_manifest_digest_fails_offline_verification(self):
        candidates, lock = self.sealed()
        self.write_manifest(layers=[{
            "digest": digest("different-model"), "size": 123,
            "mediaType": "application/vnd.ollama.image.model",
        }])
        with self.assertRaisesRegex(ValueError, "model_lock_mismatch"):
            verify(Namespace(candidates=candidates, lock=lock, model_dir=self.model_dir,
                            details_dir=self.details_dir, output=self.root / "report.json",
                            source_sha="verify-sha", run_id="101",
                            ollama_version="ollama version 0.40.15"))

    def test_committed_bootstrap_lock_matches_sealed_candidate_manifest(self):
        repo_root = Path(__file__).resolve().parents[2]
        candidates_path = repo_root / "experiments" / "e007" / "model_candidates_v2.json"
        lock_path = repo_root / "experiments" / "e007" / "model-lock-v2.json"
        candidates = json.loads(candidates_path.read_text(encoding="utf-8"))
        lock = json.loads(lock_path.read_text(encoding="utf-8"))

        self.assertEqual(candidates["status"], "manifest_locked_not_qualified")
        self.assertEqual(lock["status"], "locked_not_qualified")
        self.assertEqual(
            hashlib.sha256(candidates_path.read_bytes()).hexdigest(),
            lock["candidate_manifest_sha256"],
        )
        self.assertEqual(lock["provenance"], candidates["bootstrap_provenance"])
        self.assertEqual(lock["cohort"], candidates["cohort"])
        self.assertEqual(lock["runtime"], candidates["runtime"])
        self.assertEqual(lock["policy"], candidates["policy"])
        self.assertEqual(
            [item["tag"] for item in candidates["models"]],
            [item["tag"] for item in lock["models"]],
        )
        self.assertEqual(len(lock["provenance"]["source_sha"]), 40)
        self.assertTrue(lock["provenance"]["run_id"].isdigit())
        self.assertEqual(lock["policy"]["paid_api_usd_ceiling"], 0)
        self.assertFalse(lock["policy"]["gpu_allowed"])
        self.assertFalse(lock["policy"]["apply_enabled"])
        self.assertEqual(lock["policy"]["inference_network"], "none")

        lock_by_tag = {item["tag"]: item for item in lock["models"]}
        for candidate in candidates["models"]:
            observed = lock_by_tag[candidate["tag"]]
            for field in (
                "tier", "manifest_sha256", "config_digest", "quantization_level",
                "parameter_size", "format", "family", "model_size_bytes", "layers",
            ):
                self.assertEqual(candidate[field], observed[field], (candidate["tag"], field))

    def test_successful_offline_verification_does_not_mutate_manifest_or_lock(self):
        candidates, lock = self.sealed()
        before = {
            path: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (candidates, lock, self.manifest_path)
        }
        verify(Namespace(candidates=candidates, lock=lock, model_dir=self.model_dir,
                         details_dir=self.details_dir, output=self.root / "report.json",
                         source_sha="verify-sha", run_id="101",
                         ollama_version="ollama version 0.40.15"))
        after = {
            path: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (candidates, lock, self.manifest_path)
        }
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
