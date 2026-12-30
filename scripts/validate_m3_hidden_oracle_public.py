#!/usr/bin/env python3
"""Validate redacted public M3 hidden-oracle attestations and run summaries."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.m3_schema_validation import SchemaValidationError, validate_document

SCHEMA_DIR = ROOT / "experiments" / "e007" / "evaluator"
FORBIDDEN_KEYS = {
    "seed", "seed_bytes", "fixture", "expected_assertions", "raw_trace",
    "oracle", "oracle_answers", "private_evidence_contents",
    "private_evidence_archive", "dsn", "password", "private_key",
}
SECRET_PATTERNS = (
    re.compile(r"postgres(?:ql)?://", re.IGNORECASE),
    re.compile(r"(?:password|token|secret)=\S+", re.IGNORECASE),
    re.compile(r"\b(?:ghp_|github_pat_|gho_)[A-Za-z0-9_]+"),
    re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----"),
)


def _assert_redacted(value: Any) -> None:
    if isinstance(value, dict):
        if FORBIDDEN_KEYS.intersection(value):
            raise SchemaValidationError("public_hidden_oracle_private_key_forbidden")
        for child in value.values():
            _assert_redacted(child)
    elif isinstance(value, list):
        for child in value:
            _assert_redacted(child)
    elif isinstance(value, str):
        if any(pattern.search(value) for pattern in SECRET_PATTERNS):
            raise SchemaValidationError("public_hidden_oracle_secret_pattern_forbidden")


def validate_public_outputs(*, attestation_path: str | Path, summary_path: str | Path) -> None:
    attestation = validate_document(
        attestation_path,
        SCHEMA_DIR / "hidden-oracle-attestation.schema.json",
    )
    summary = validate_document(
        summary_path,
        SCHEMA_DIR / "hidden-oracle-run-summary.schema.json",
    )
    _assert_redacted(attestation)
    _assert_redacted(summary)
    source_manifest = json.loads(
        (ROOT / "experiments" / "e007" / "reference-fixtures" / "m3-qualification-source.json").read_text(encoding="utf-8")
    )
    if (
        attestation.get("qualification_dataset_revision") != source_manifest.get("dataset_revision")
        or attestation.get("qualification_schema_revision") != "m3-qualification-postgres-v1"
        or attestation.get("qualification_dataset_sha256") != source_manifest.get("expected_dataset_sha256")
        or attestation.get("qualification_dataset_loaded") is not True
        or attestation.get("qualification_dataset_eligible") is not True
        or attestation.get("qualification_store_digest_verified") is not True
        or attestation.get("qualification_store_read_only") is not True
    ):
        raise SchemaValidationError("public_qualification_dataset_provenance_mismatch")
    for key in (
        "run_id", "run_attempt", "target_issue_number", "gateway_request_id",
        "gateway_source_issue_number", "evaluator_image_digest",
        "postgres_service_image", "dataset_sha256", "seed_sha256",
        "raw_trace_sha256", "case_count", "private_fixture_exported",
        "qualification_dataset_loaded", "qualification_dataset_eligible",
        "qualification_dataset_revision", "qualification_schema_revision", "qualification_dataset_sha256",
        "qualification_tenant_count", "qualification_record_count",
        "qualification_legacy_record_count", "qualification_shared_sku_count",
        "qualification_store_digest_verified", "qualification_store_content_sha256", "qualification_store_read_only",
        "private_seed_exported", "raw_trace_exported", "qualification_eligible",
        "execution_allowed", "model_or_cohort_dispatched", "no_apply",
    ):
        if summary.get(key) != attestation.get(key):
            raise SchemaValidationError(f"public_hidden_oracle_summary_mismatch:{key}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attestation", required=True, type=Path)
    parser.add_argument("--summary", required=True, type=Path)
    args = parser.parse_args()
    validate_public_outputs(attestation_path=args.attestation, summary_path=args.summary)
    print("M3 hidden-oracle public outputs are schema-valid; private fixture, seed, and raw trace were not exported.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SchemaValidationError as error:
        raise SystemExit(f"M3_HIDDEN_ORACLE_PUBLIC_VALIDATION_FAILED: {error}")
