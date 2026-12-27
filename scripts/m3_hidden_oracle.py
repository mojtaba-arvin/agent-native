#!/usr/bin/env python3
"""Per-run synthetic hidden-oracle fixture generation and private verification."""
from __future__ import annotations

import hashlib
import json
import random
import re
from pathlib import Path
from typing import Any

from scripts.m3_private_evidence import (
    PrivateEvidenceError,
    decrypt_archive,
    key_identifier,
    read_encrypted_file,
)

GENERATOR_VERSION = "m3-hidden-oracle-generator-v1"
SCHEMA_REVISION = "m3-reference-schema-v1"
PURPOSE = "synthetic per-run hidden-oracle custody rehearsal; not a model-qualification dataset"
CASE_COUNT = 9
ASSERTIONS_PER_CASE = 3
SHA256_IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*(?::[A-Za-z0-9._-]+)?@sha256:[a-f0-9]{64}$")
GIT_SHA = re.compile(r"^[a-f0-9]{40}$")


class HiddenOracleError(ValueError):
    """Stable hidden-oracle failure without exposing private fixture data."""


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _validate_run_inputs(
    run_id: str,
    run_attempt: str,
    service_image: str,
    generator_git_sha: str,
) -> None:
    if not re.fullmatch(r"[1-9][0-9]{0,19}", str(run_id)):
        raise HiddenOracleError("hidden_oracle_run_id_invalid")
    if not re.fullmatch(r"[1-9][0-9]{0,5}", str(run_attempt)):
        raise HiddenOracleError("hidden_oracle_run_attempt_invalid")
    if not SHA256_IMAGE.fullmatch(service_image):
        raise HiddenOracleError("hidden_oracle_postgres_image_not_digest_pinned")
    if not GIT_SHA.fullmatch(generator_git_sha):
        raise HiddenOracleError("hidden_oracle_generator_revision_invalid")


def generate_hidden_fixture(
    *,
    seed: bytes,
    run_id: str,
    run_attempt: str,
    service_image: str,
    generator_git_sha: str,
) -> tuple[dict[str, Any], dict[str, Any], bytes, bytes]:
    """Generate a deterministic, synthetic, explicitly non-qualifying fixture."""
    if not isinstance(seed, bytes) or len(seed) != 32:
        raise HiddenOracleError("hidden_oracle_seed_invalid")
    _validate_run_inputs(run_id, run_attempt, service_image, generator_git_sha)
    rng = random.Random(int.from_bytes(seed, "big"))
    cases: list[dict[str, Any]] = []
    for index in range(CASE_COUNT):
        assertions = [
            f"oracle-assertion-{rng.getrandbits(128):032x}"
            for _ in range(ASSERTIONS_PER_CASE)
        ]
        cases.append({
            "task_id": f"m3-hidden-rehearsal-task-{index % 3 + 1:02d}",
            "case_id": f"hidden-{run_id}-{run_attempt}-{index + 1:02d}-{rng.getrandbits(64):016x}",
            "expected_assertions": assertions,
            "score_weight": round(rng.randint(1, 100) / 100, 2),
        })
    dataset_revision = f"m3-hidden-oracle-ci-{run_id}-{run_attempt}"
    fixture = {
        "schema_version": 1,
        "schema_revision": SCHEMA_REVISION,
        "dataset_revision": dataset_revision,
        "purpose": PURPOSE,
        "qualification_eligible": False,
        "cases": cases,
    }
    dataset_sha256 = hashlib.sha256(canonical_json_bytes(fixture)).hexdigest()
    seed_sha256 = hashlib.sha256(seed).hexdigest()
    manifest = {
        "schema_version": 1,
        "schema_revision": SCHEMA_REVISION,
        "dataset_revision": dataset_revision,
        "dataset_sha256": dataset_sha256,
        "case_count": len(cases),
        "purpose": PURPOSE,
        "qualification_eligible": False,
        "service_image": service_image,
        "seed_sha256": seed_sha256,
        "generator_version": GENERATOR_VERSION,
        "generator_git_sha": generator_git_sha,
        "run_id": str(run_id),
        "run_attempt": str(run_attempt),
    }
    fixture_bytes = canonical_json_bytes(fixture) + b"\n"
    manifest_bytes = canonical_json_bytes(manifest) + b"\n"
    return fixture, manifest, fixture_bytes, manifest_bytes


def build_private_manifest(
    *,
    seed: bytes,
    fixture_bytes: bytes,
    manifest: dict[str, Any],
    raw_trace_bytes: bytes,
    evaluator_image: str,
    gateway_request_id: str,
    gateway_source_issue_number: str,
    target_issue_number: str,
    private_evidence_key_id: str,
) -> dict[str, Any]:
    if not SHA256_IMAGE.fullmatch(evaluator_image):
        raise HiddenOracleError("hidden_oracle_evaluator_image_not_digest_pinned")
    if not gateway_request_id or len(gateway_request_id) > 128:
        raise HiddenOracleError("hidden_oracle_gateway_request_id_missing")
    if not re.fullmatch(r"[1-9][0-9]{0,8}", str(gateway_source_issue_number)):
        raise HiddenOracleError("hidden_oracle_gateway_source_issue_invalid")
    if str(target_issue_number) != "1192":
        raise HiddenOracleError("hidden_oracle_target_issue_invalid")
    if not re.fullmatch(r"[a-f0-9]{64}", private_evidence_key_id):
        raise HiddenOracleError("hidden_oracle_key_id_invalid")
    return {
        "schema_version": 1,
        "run_id": manifest["run_id"],
        "run_attempt": manifest["run_attempt"],
        "generator_version": GENERATOR_VERSION,
        "generator_git_sha": manifest["generator_git_sha"],
        "gateway_request_id": gateway_request_id,
        "gateway_source_issue_number": str(gateway_source_issue_number),
        "target_issue_number": str(target_issue_number),
        "evaluator_image_digest": evaluator_image,
        "private_evidence_key_id": private_evidence_key_id,
        "postgres_service_image": manifest["service_image"],
        "postgres_schema_revision": manifest["schema_revision"],
        "fixture_schema_revision": manifest["schema_revision"],
        "dataset_revision": manifest["dataset_revision"],
        "seed_sha256": hashlib.sha256(seed).hexdigest(),
        "fixture_sha256": hashlib.sha256(fixture_bytes).hexdigest(),
        "dataset_sha256": manifest["dataset_sha256"],
        "raw_trace_sha256": hashlib.sha256(raw_trace_bytes).hexdigest(),
        "case_count": manifest["case_count"],
        "qualification_eligible": False,
        "execution_allowed": False,
        "model_or_cohort_dispatched": False,
        "no_apply": True,
    }


def verify_private_evidence_file(
    *,
    encrypted_path: str,
    key: bytes,
    expected_evaluator_image: str,
    expected_run_id: str,
    expected_run_attempt: str,
    expected_generator_git_sha: str,
    expected_gateway_request_id: str = "",
    expected_gateway_source_issue_number: str = "",
    expected_target_issue_number: str = "1192",
) -> dict[str, Any]:
    encrypted = read_encrypted_file(encrypted_path)
    entries = decrypt_archive(encrypted, key)
    try:
        private_manifest = json.loads(entries["private-evidence-manifest.json"])
        fixture = json.loads(entries["fixture.json"])
        fixture_manifest = json.loads(entries["fixture-manifest.json"])
        seed = entries["seed.bin"]
        raw_trace = entries["raw-trace.jsonl"]
    except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise HiddenOracleError("hidden_oracle_private_archive_invalid") from error

    if not isinstance(private_manifest, dict) or not isinstance(fixture, dict) or not isinstance(fixture_manifest, dict):
        raise HiddenOracleError("hidden_oracle_private_archive_invalid")
    from scripts.m3_schema_validation import validate_schema
    schema_path = Path(__file__).resolve().parents[1] / "experiments" / "e007" / "evaluator" / "private-evidence-manifest.schema.json"
    try:
        private_schema = json.loads(schema_path.read_text(encoding="utf-8"))
        validate_schema(private_manifest, private_schema)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        raise HiddenOracleError("hidden_oracle_private_manifest_schema_invalid") from error
    if (
        private_manifest.get("schema_version") != 1
        or private_manifest.get("run_id") != str(expected_run_id)
        or private_manifest.get("run_attempt") != str(expected_run_attempt)
        or private_manifest.get("generator_git_sha") != expected_generator_git_sha
        or private_manifest.get("evaluator_image_digest") != expected_evaluator_image
        or (expected_gateway_request_id and private_manifest.get("gateway_request_id") != expected_gateway_request_id)
        or (expected_gateway_source_issue_number and private_manifest.get("gateway_source_issue_number") != str(expected_gateway_source_issue_number))
        or private_manifest.get("target_issue_number") != str(expected_target_issue_number)
        or private_manifest.get("private_evidence_key_id") != key_identifier(key)
        or private_manifest.get("qualification_eligible") is not False
        or private_manifest.get("execution_allowed") is not False
        or private_manifest.get("model_or_cohort_dispatched") is not False
        or private_manifest.get("no_apply") is not True
    ):
        raise HiddenOracleError("hidden_oracle_private_manifest_mismatch")
    if (
        fixture.get("qualification_eligible") is not False
        or fixture_manifest.get("qualification_eligible") is not False
        or private_manifest.get("case_count") != len(fixture.get("cases", []))
        or private_manifest.get("case_count") != fixture_manifest.get("case_count")
    ):
        raise HiddenOracleError("hidden_oracle_qualification_boundary_invalid")

    seed_sha256 = hashlib.sha256(seed).hexdigest()
    fixture_sha256 = hashlib.sha256(entries["fixture.json"]).hexdigest()
    dataset_sha256 = hashlib.sha256(canonical_json_bytes(fixture)).hexdigest()
    raw_trace_sha256 = hashlib.sha256(raw_trace).hexdigest()
    if (
        len(seed) != 32
        or seed_sha256 != private_manifest.get("seed_sha256")
        or fixture_sha256 != private_manifest.get("fixture_sha256")
        or dataset_sha256 != private_manifest.get("dataset_sha256")
        or dataset_sha256 != fixture_manifest.get("dataset_sha256")
        or raw_trace_sha256 != private_manifest.get("raw_trace_sha256")
    ):
        raise HiddenOracleError("hidden_oracle_private_evidence_digest_mismatch")

    reproduced_fixture, reproduced_manifest, reproduced_fixture_bytes, reproduced_manifest_bytes = generate_hidden_fixture(
        seed=seed,
        run_id=str(expected_run_id),
        run_attempt=str(expected_run_attempt),
        service_image=private_manifest.get("postgres_service_image", ""),
        generator_git_sha=expected_generator_git_sha,
    )
    if (
        canonical_json_bytes(reproduced_fixture) != canonical_json_bytes(fixture)
        or reproduced_fixture_bytes != entries["fixture.json"]
        or reproduced_manifest_bytes != entries["fixture-manifest.json"]
        or reproduced_manifest.get("dataset_sha256") != dataset_sha256
    ):
        raise HiddenOracleError("hidden_oracle_seed_reproduction_failed")

    return {
        "schema_version": 1,
        "status": "private_evidence_readback_verified",
        "private_evidence_verified": True,
        "seed_reproduction_verified": True,
        "dataset_digest_verified": True,
        "raw_trace_digest_verified": True,
        "key_id": key_identifier(key),
        "seed_sha256": seed_sha256,
        "fixture_sha256": fixture_sha256,
        "dataset_sha256": dataset_sha256,
        "raw_trace_sha256": raw_trace_sha256,
        "case_count": len(fixture["cases"]),
        "dataset_revision": fixture_manifest["dataset_revision"],
        "schema_revision": fixture_manifest["schema_revision"],
        "evaluator_image_digest": expected_evaluator_image,
        "postgres_service_image": private_manifest["postgres_service_image"],
        "generator_git_sha": expected_generator_git_sha,
        "qualification_eligible": False,
        "execution_allowed": False,
        "model_or_cohort_dispatched": False,
        "no_apply": True,
    }


def load_and_verify_private_evidence(
    *,
    encrypted_path: str,
    key_path: str,
    expected_evaluator_image: str,
    expected_run_id: str,
    expected_run_attempt: str,
    expected_generator_git_sha: str,
) -> dict[str, Any]:
    from scripts.m3_private_evidence import load_private_key

    return verify_private_evidence_file(
        encrypted_path=encrypted_path,
        key=load_private_key(key_path),
        expected_evaluator_image=expected_evaluator_image,
        expected_run_id=expected_run_id,
        expected_run_attempt=expected_run_attempt,
        expected_generator_git_sha=expected_generator_git_sha,
    )
