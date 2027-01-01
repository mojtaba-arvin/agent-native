#!/usr/bin/env python3
"""Fail-closed preregistration gate for the M3-007 v3 alternate CPU cohort."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

CANDIDATE_RECORD_ID = "M3-007-ALTERNATE-CPU-CANDIDATES-20270101-V1"
LOCK_RECORD_ID = "M3-007-ALTERNATE-CPU-LOCK-20270101-V1"
CANDIDATE_PATH = "experiments/e007/model_candidates_v3.json"
LOCK_PATH = "experiments/e007/model-lock-v3.json"
EXPECTED_COHORT = "m3-007-alternative-cpu-v2"
EXPECTED_MODELS = {
    "llama3.1:8b": "weak",
    "granite4.2:8b": "medium",
    "qwen3:8b": "strong",
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"json_object_required:{path}")
    return value


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_blob_sha1(path: Path) -> str:
    data = path.read_bytes()
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def relative_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError as exc:
        raise ValueError(f"path_outside_repository:{path}") from exc


def unique_models(value: dict[str, Any], label: str) -> dict[str, dict[str, Any]]:
    raw = value.get("models")
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"{label}_models_missing")
    models: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(f"{label}_model_entry_invalid")
        tag = item.get("tag")
        if not isinstance(tag, str) or not tag or tag in models:
            raise ValueError(f"{label}_model_tag_invalid_or_duplicate")
        models[tag] = item
    if {tag: item.get("tier") for tag, item in models.items()} != EXPECTED_MODELS:
        raise ValueError(f"{label}_model_set_or_tiers_mismatch")
    return models


def find_record(registry: dict[str, Any], record_id: str) -> dict[str, Any]:
    records = registry.get("records")
    if not isinstance(records, list):
        raise ValueError("preregistration_records_missing")
    matches = [
        item for item in records
        if isinstance(item, dict) and item.get("record_id") == record_id
    ]
    if len(matches) != 1:
        raise ValueError(f"preregistration_record_missing_or_duplicated:{record_id}")
    return matches[0]


def validate_record(
    record: dict[str, Any],
    *,
    record_id: str,
    expected_path: str,
    actual_blob_sha1: str,
) -> str:
    if record.get("kind") != "cohort_manifest":
        raise ValueError(f"preregistration_kind_invalid:{record_id}")
    if record.get("path") != expected_path:
        raise ValueError(f"preregistration_path_mismatch:{record_id}")
    if record.get("status") != "ready_for_manual_dispatch":
        raise ValueError(f"preregistration_not_ready:{record_id}")
    if record.get("no_apply") is not True:
        raise ValueError(f"preregistration_no_apply_missing:{record_id}")
    if record.get("run_ids") != []:
        raise ValueError(f"preregistration_must_not_have_run_ids:{record_id}")
    expected = record.get("git_blob_sha1")
    if not isinstance(expected, str) or not SHA1_RE.fullmatch(expected):
        raise ValueError(f"preregistration_blob_sha1_invalid:{record_id}")
    if expected != actual_blob_sha1:
        raise ValueError(f"preregistration_blob_sha1_mismatch:{record_id}")
    event_id = record.get("decision_event_id")
    if not isinstance(event_id, str) or not event_id:
        raise ValueError(f"preregistration_decision_event_missing:{record_id}")
    return event_id


def verify(args: argparse.Namespace) -> dict[str, Any]:
    root = args.root.resolve()
    candidates_path = args.candidates if args.candidates.is_absolute() else root / args.candidates
    lock_path = args.lock if args.lock.is_absolute() else root / args.lock
    sidecar_path = args.sha256_file if args.sha256_file.is_absolute() else root / args.sha256_file
    registry_path = args.registry if args.registry.is_absolute() else root / args.registry
    events_path = args.events if args.events.is_absolute() else root / args.events

    candidate_path_text = relative_path(candidates_path, root)
    lock_path_text = relative_path(lock_path, root)
    if candidate_path_text != CANDIDATE_PATH or lock_path_text != LOCK_PATH:
        raise ValueError("m3_007_manifest_path_mismatch")

    candidates = read_json(candidates_path)
    lock = read_json(lock_path)
    registry = read_json(registry_path)

    if candidates.get("schema_version") != 2 or candidates.get("status") != "manifest_locked_not_qualified":
        raise ValueError("candidate_manifest_not_locked")
    if lock.get("schema_version") != 1 or lock.get("status") != "locked_not_qualified":
        raise ValueError("model_lock_not_sealed")
    if candidates.get("cohort") != EXPECTED_COHORT or lock.get("cohort") != EXPECTED_COHORT:
        raise ValueError("m3_007_cohort_mismatch")
    if candidates.get("no_apply") is not True or lock.get("no_apply") is not True:
        raise ValueError("m3_007_manifest_must_be_no_apply")

    policy = candidates.get("policy")
    if not isinstance(policy, dict):
        raise ValueError("m3_007_policy_missing")
    required_policy = {
        "apply_enabled": False,
        "gemma4_e2b": "reserve_only",
        "gpu_allowed": False,
        "hidden_oracle_enabled": False,
        "inference_network": "none",
        "model_download_network": "public Ollama registry only",
        "paid_api_usd_ceiling": 0,
        "synthetic_oracle_enabled": False,
    }
    for key, expected in required_policy.items():
        if policy.get(key) != expected:
            raise ValueError(f"m3_007_policy_mismatch:{key}")
    if lock.get("policy") != policy:
        raise ValueError("model_lock_policy_mismatch")
    if lock.get("runtime") != candidates.get("runtime"):
        raise ValueError("model_lock_runtime_mismatch")
    runtime_image = candidates.get("runtime", {}).get("image")
    if not isinstance(runtime_image, str) or "@sha256:" not in runtime_image:
        raise ValueError("m3_007_runtime_image_not_digest_pinned")

    candidate_models = unique_models(candidates, "candidate")
    lock_models = unique_models(lock, "lock")
    if set(candidate_models) != set(lock_models):
        raise ValueError("model_lock_candidate_set_mismatch")
    for tag, candidate in candidate_models.items():
        locked = lock_models[tag]
        if candidate.get("quantization_expected") != "Q4_K_M":
            raise ValueError(f"candidate_quantization_expectation_mismatch:{tag}")
        for field in (
            "tier", "manifest_sha256", "config_digest", "quantization_level",
            "parameter_size", "format", "family", "model_size_bytes", "layers",
        ):
            if candidate.get(field) != locked.get(field):
                raise ValueError(f"model_lock_mismatch:{tag}:{field}")
        if candidate.get("quantization_level") != "Q4_K_M":
            raise ValueError(f"candidate_quantization_mismatch:{tag}")

    candidate_sha256 = sha256_file(candidates_path)
    if lock.get("candidate_manifest_sha256") != candidate_sha256:
        raise ValueError("candidate_manifest_sha256_mismatch")
    lock_sha256 = sha256_file(lock_path)
    sidecar_parts = sidecar_path.read_text(encoding="utf-8").strip().split()
    if len(sidecar_parts) != 2 or sidecar_parts[0] != lock_sha256 or sidecar_parts[1] != "model-lock-v3.json":
        raise ValueError("model_lock_sha256_sidecar_mismatch")

    candidate_blob = git_blob_sha1(candidates_path)
    lock_blob = git_blob_sha1(lock_path)
    candidate_record_id = args.candidate_record_id
    lock_record_id = args.lock_record_id
    candidate_record = find_record(registry, candidate_record_id)
    lock_record = find_record(registry, lock_record_id)
    candidate_event = validate_record(
        candidate_record,
        record_id=candidate_record_id,
        expected_path=CANDIDATE_PATH,
        actual_blob_sha1=candidate_blob,
    )
    lock_event = validate_record(
        lock_record,
        record_id=lock_record_id,
        expected_path=LOCK_PATH,
        actual_blob_sha1=lock_blob,
    )
    if candidate_event != lock_event:
        raise ValueError("m3_007_records_must_share_decision_event")

    event_lines = [line for line in events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    events = [json.loads(line) for line in event_lines]
    matching_events = [event for event in events if event.get("event_id") == candidate_event]
    if len(matching_events) != 1:
        raise ValueError("m3_007_decision_event_missing_or_duplicated")
    affected = matching_events[0].get("affected_preregistration_ids", [])
    if not {candidate_record_id, lock_record_id}.issubset(set(affected)):
        raise ValueError("m3_007_decision_event_does_not_pin_both_records")

    return {
        "status": "preregistered_and_hash_verified",
        "cohort": EXPECTED_COHORT,
        "candidate_record_id": candidate_record_id,
        "lock_record_id": lock_record_id,
        "candidate_git_blob_sha1": candidate_blob,
        "lock_git_blob_sha1": lock_blob,
        "candidate_sha256": candidate_sha256,
        "lock_sha256": lock_sha256,
        "decision_event_id": candidate_event,
        "no_apply": True,
        "inference_executed": False,
    }


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=Path("."))
    p.add_argument("--candidates", type=Path, default=Path(CANDIDATE_PATH))
    p.add_argument("--lock", type=Path, default=Path(LOCK_PATH))
    p.add_argument("--sha256-file", type=Path, default=Path("experiments/e007/model-lock-v3.sha256"))
    p.add_argument("--registry", type=Path, default=Path("research/registry/preregistrations.json"))
    p.add_argument("--events", type=Path, default=Path("research/registry/decision-events.jsonl"))
    p.add_argument("--candidate-record-id", default=CANDIDATE_RECORD_ID)
    p.add_argument("--lock-record-id", default=LOCK_RECORD_ID)
    p.add_argument("--output", type=Path)
    return p


def main() -> int:
    args = parser().parse_args()
    result = verify(args)
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"verify_model_lock_v2_error: {exc}", file=sys.stderr)
        raise SystemExit(2)
