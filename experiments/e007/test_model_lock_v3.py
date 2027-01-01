from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from verify_model_lock_v3 import (
    CANDIDATE_PATH,
    CANDIDATE_RECORD_ID,
    LOCK_PATH,
    LOCK_RECORD_ID,
    git_blob_sha1,
    verify,
)


ROOT = Path(__file__).resolve().parents[2]
EVENT_ID = "DECISION-M3-007-PREREG-2027-01-01-V1"


def encode_json(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


class ModelLockV3PrereqTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.candidates_path = self.root / CANDIDATE_PATH
        self.lock_path = self.root / LOCK_PATH
        self.sidecar_path = self.root / "experiments/e007/model-lock-v3.sha256"
        self.registry_path = self.root / "research/registry/preregistrations.json"
        self.events_path = self.root / "research/registry/decision-events.jsonl"
        self.candidates_path.parent.mkdir(parents=True)
        self.sidecar_path.parent.mkdir(parents=True, exist_ok=True)
        self.registry_path.parent.mkdir(parents=True)

        policy = {
            "apply_enabled": False,
            "gemma4_e2b": "reserve_only",
            "gpu_allowed": False,
            "hidden_oracle_enabled": False,
            "inference_network": "none",
            "model_download_network": "public Ollama registry only",
            "paid_api_usd_ceiling": 0,
            "synthetic_oracle_enabled": False,
        }
        runtime = {
            "image": "ollama/ollama@sha256:" + "a" * 64,
            "name": "Ollama",
            "platform": "linux/amd64",
            "version": "0.40.15",
        }
        specs = [
            ("llama3.1:8b", "weak", "llama"),
            ("granite4.2:8b", "medium", "granite"),
            ("qwen3:8b", "strong", "qwen3"),
        ]
        candidate_models = []
        lock_models = []
        for index, (tag, tier, family) in enumerate(specs, start=1):
            common = {
                "tier": tier,
                "tag": tag,
                "manifest_sha256": f"{index:064x}",
                "config_digest": "sha256:" + f"{index:064x}",
                "quantization_level": "Q4_K_M",
                "parameter_size": f"{index}.0B",
                "format": "gguf",
                "family": family,
                "model_size_bytes": index * 1000,
                "layers": [{
                    "digest": "sha256:" + f"{index + 10:064x}",
                    "size": index * 1000,
                    "media_type": "application/vnd.ollama.image.model",
                }],
            }
            candidate_models.append({**common, "quantization_expected": "Q4_K_M"})
            lock_models.append(common)

        candidates = {
            "schema_version": 2,
            "no_apply": True,
            "cohort": "m3-007-alternative-cpu-v2",
            "status": "manifest_locked_not_qualified",
            "policy": policy,
            "runtime": runtime,
            "models": candidate_models,
        }
        candidate_bytes = encode_json(candidates)
        self.candidates_path.write_bytes(candidate_bytes)
        lock = {
            "schema_version": 1,
            "no_apply": True,
            "cohort": "m3-007-alternative-cpu-v2",
            "status": "locked_not_qualified",
            "candidate_manifest_sha256": hashlib.sha256(candidate_bytes).hexdigest(),
            "policy": policy,
            "runtime": runtime,
            "models": lock_models,
        }
        lock_bytes = encode_json(lock)
        self.lock_path.write_bytes(lock_bytes)
        lock_sha = hashlib.sha256(lock_bytes).hexdigest()
        self.sidecar_path.write_text(f"{lock_sha}  model-lock-v3.json\n", encoding="utf-8")

        records = [
            {
                "record_id": CANDIDATE_RECORD_ID,
                "kind": "cohort_manifest",
                "path": CANDIDATE_PATH,
                "git_blob_sha1": git_blob_sha1(self.candidates_path),
                "status": "ready_for_manual_dispatch",
                "run_ids": [],
                "no_apply": True,
                "decision_event_id": EVENT_ID,
            },
            {
                "record_id": LOCK_RECORD_ID,
                "kind": "cohort_manifest",
                "path": LOCK_PATH,
                "git_blob_sha1": git_blob_sha1(self.lock_path),
                "status": "ready_for_manual_dispatch",
                "run_ids": [],
                "no_apply": True,
                "decision_event_id": EVENT_ID,
            },
        ]
        self.registry = {"schema_version": 1, "records": records}
        self.registry_path.write_bytes(encode_json(self.registry))
        event = {
            "event_id": EVENT_ID,
            "affected_preregistration_ids": [CANDIDATE_RECORD_ID, LOCK_RECORD_ID],
        }
        self.events_path.write_text(json.dumps(event) + "\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def args(self):
        return Namespace(
            root=self.root,
            candidates=Path(CANDIDATE_PATH),
            lock=Path(LOCK_PATH),
            sha256_file=Path("experiments/e007/model-lock-v3.sha256"),
            registry=Path("research/registry/preregistrations.json"),
            events=Path("research/registry/decision-events.jsonl"),
            candidate_record_id=CANDIDATE_RECORD_ID,
            lock_record_id=LOCK_RECORD_ID,
            output=None,
        )

    def write_registry(self):
        self.registry_path.write_bytes(encode_json(self.registry))

    def test_exact_candidate_lock_sidecar_and_registry_are_accepted(self):
        result = verify(self.args())
        self.assertEqual(result["status"], "preregistered_and_hash_verified")
        self.assertTrue(result["no_apply"])
        self.assertFalse(result["inference_executed"])
        self.assertEqual(result["candidate_record_id"], CANDIDATE_RECORD_ID)
        self.assertEqual(result["lock_record_id"], LOCK_RECORD_ID)

    def test_candidate_blob_must_match_registry(self):
        candidates = json.loads(self.candidates_path.read_text())
        candidates["description"] = "changed"
        candidate_bytes = encode_json(candidates)
        self.candidates_path.write_bytes(candidate_bytes)
        lock = json.loads(self.lock_path.read_text())
        lock["candidate_manifest_sha256"] = hashlib.sha256(candidate_bytes).hexdigest()
        self.lock_path.write_bytes(encode_json(lock))
        self.sidecar_path.write_text(
            hashlib.sha256(self.lock_path.read_bytes()).hexdigest() + "  model-lock-v3.json\n"
        )
        with self.assertRaisesRegex(ValueError, "preregistration_blob_sha1_mismatch"):
            verify(self.args())

    def test_lock_blob_must_match_registry(self):
        lock = json.loads(self.lock_path.read_text())
        lock["description"] = "changed"
        self.lock_path.write_bytes(encode_json(lock))
        self.sidecar_path.write_text(
            hashlib.sha256(self.lock_path.read_bytes()).hexdigest() + "  model-lock-v3.json\n"
        )
        with self.assertRaisesRegex(ValueError, "preregistration_blob_sha1_mismatch"):
            verify(self.args())

    def test_sidecar_must_match_exact_lock_bytes(self):
        self.sidecar_path.write_text("0" * 64 + "  model-lock-v3.json\n")
        with self.assertRaisesRegex(ValueError, "model_lock_sha256_sidecar_mismatch"):
            verify(self.args())

    def test_no_apply_is_mandatory(self):
        candidates = json.loads(self.candidates_path.read_text())
        candidates["no_apply"] = False
        self.candidates_path.write_bytes(encode_json(candidates))
        with self.assertRaisesRegex(ValueError, "m3_007_manifest_must_be_no_apply"):
            verify(self.args())

    def test_registry_record_must_be_ready_and_no_apply(self):
        self.registry["records"][0]["status"] = "draft"
        self.write_registry()
        with self.assertRaisesRegex(ValueError, "preregistration_not_ready"):
            verify(self.args())

    def test_both_records_must_be_pinned_by_one_decision_event(self):
        event = {
            "event_id": EVENT_ID,
            "affected_preregistration_ids": [CANDIDATE_RECORD_ID],
        }
        self.events_path.write_text(json.dumps(event) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "decision_event_does_not_pin_both"):
            verify(self.args())

    def test_primary_cohort_excludes_reserve_model(self):
        candidates = json.loads(self.candidates_path.read_text())
        candidates["models"].append({
            "tag": "gemma4:e2b",
            "tier": "reserve",
        })
        self.candidates_path.write_bytes(encode_json(candidates))
        with self.assertRaisesRegex(ValueError, "candidate_model_set_or_tiers_mismatch"):
            verify(self.args())

    def test_workflow_gates_trial_before_model_download(self):
        workflow = (ROOT / ".github" / "workflows" / "m3-007-alternative-models-v3.yml").read_text()
        self.assertIn("test_model_lock_v3.py", workflow)
        gate_name = "Require exact M3-007 preregistration before trial"
        self.assertIn(gate_name, workflow)
        gate_at = workflow.index(gate_name)
        download_at = workflow.index("Pull pinned runtime images")
        self.assertLess(gate_at, download_at)
        self.assertIn("if: inputs.phase == 'trial'", workflow[gate_at:download_at])
        self.assertIn("verify_model_lock_v3.py", workflow[gate_at:download_at])
        self.assertIn(CANDIDATE_RECORD_ID, workflow[gate_at:download_at])
        self.assertIn(LOCK_RECORD_ID, workflow[gate_at:download_at])


    def test_checked_in_candidate_manifest_matches_sealed_lock(self):
        candidates = ROOT / CANDIDATE_PATH
        lock = ROOT / LOCK_PATH
        self.assertEqual(
            json.loads(lock.read_text(encoding="utf-8"))["candidate_manifest_sha256"],
            hashlib.sha256(candidates.read_bytes()).hexdigest(),
        )

    def test_checked_in_lock_matches_sha256_sidecar(self):
        lock = ROOT / LOCK_PATH
        sidecar = ROOT / "experiments/e007/model-lock-v3.sha256"
        expected = [hashlib.sha256(lock.read_bytes()).hexdigest(), "model-lock-v3.json"]
        self.assertEqual(sidecar.read_text(encoding="utf-8").strip().split(), expected)


if __name__ == "__main__":
    unittest.main()
