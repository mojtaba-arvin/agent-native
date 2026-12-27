#!/usr/bin/env python3
"""Validate only redacted, public M3 hidden-oracle attestations and run summaries."""
from __future__ import annotations

import argparse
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


def validate_public_outputs(
    *,
    attestation_path: str | Path,
    readback_path: str | Path,
    summary_path: str | Path | None = None,
) -> None:
    attestation = validate_document(
        attestation_path,
        SCHEMA_DIR / "hidden-oracle-attestation.schema.json",
    )
    readback = validate_document(
        readback_path,
        SCHEMA_DIR / "private-evidence-readback.schema.json",
    )
    _assert_redacted(attestation)
    _assert_redacted(readback)
    for left, right in (
        ("dataset_sha256", "dataset_sha256"),
        ("seed_sha256", "seed_sha256"),
        ("evaluator_image_digest", "evaluator_image_digest"),
        ("generator_git_sha", "generator_git_sha"),
    ):
        if attestation.get(left) != readback.get(right):
            raise SchemaValidationError(f"public_hidden_oracle_readback_mismatch:{left}")
    if attestation.get("private_evidence_key_id") != readback.get("key_id"):
        raise SchemaValidationError("public_hidden_oracle_key_id_mismatch")
    if summary_path is not None:
        summary = validate_document(
            summary_path,
            SCHEMA_DIR / "hidden-oracle-run-summary.schema.json",
        )
        _assert_redacted(summary)
        pairs = (
            ("evaluator_image_digest", "evaluator_image_digest"),
            ("postgres_service_image", "postgres_service_image"),
            ("private_evidence_sha256", "private_evidence_sha256"),
            ("private_evidence_key_id", "private_evidence_key_id"),
            ("private_evidence_size_bytes", "private_evidence_size_bytes"),
            ("target_issue_number", "target_issue_number"),
            ("dataset_sha256", "dataset_sha256"),
            ("seed_sha256", "seed_sha256"),
            ("case_count", "case_count"),
            ("run_id", "run_id"),
            ("run_attempt", "run_attempt"),
            ("gateway_request_id", "gateway_request_id"),
            ("gateway_source_issue_number", "gateway_source_issue_number"),
        )
        for summary_key, attestation_key in pairs:
            if summary.get(summary_key) != attestation.get(attestation_key):
                raise SchemaValidationError(f"public_hidden_oracle_summary_mismatch:{summary_key}")
        if summary.get("dataset_sha256") != readback.get("dataset_sha256"):
            raise SchemaValidationError("public_hidden_oracle_summary_readback_mismatch")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attestation", required=True, type=Path)
    parser.add_argument("--readback", required=True, type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    validate_public_outputs(
        attestation_path=args.attestation,
        readback_path=args.readback,
        summary_path=args.summary,
    )
    print("M3 hidden-oracle public outputs are schema-valid and contain no private fixture material.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SchemaValidationError as error:
        raise SystemExit(f"M3_HIDDEN_ORACLE_PUBLIC_VALIDATION_FAILED: {error}")
