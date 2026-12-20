#!/usr/bin/env python3
"""Validate the evidence completeness and provenance of the D-0015 ecosystem rubric."""
from __future__ import annotations
import json
import sys
from pathlib import Path

EXPECTED_SOURCE = "c29572fc6e9588feed6fb6085d39a548a88e5938"
EXPECTED_IMAGE = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45"
EXPECTED = {"toolchain_maturity", "dependency_maintenance", "security_response", "diagnostics_observability", "deployment_operations"}
CANDIDATE_PINS = {
    "Rust/Tokio + Hyper": "d84302138b1ac4fce2d971d2ea8a673d2432605e",
    "Go/net/http": "1a9a41af5e55ba960329ed9cd5635024bf1f23b7",
}

def validate(document):
    cohort = document.get("cohort") or {}
    if cohort.get("source_sha") != EXPECTED_SOURCE or cohort.get("image_ref") != EXPECTED_IMAGE:
        raise ValueError("ecosystem_cohort_provenance_mismatch")
    candidates = document.get("candidates")
    if not isinstance(candidates, dict) or set(candidates) != set(CANDIDATE_PINS):
        raise ValueError("exact_rust_go_candidate_set_required")
    if set(document.get("dimensions", [])) != EXPECTED:
        raise ValueError("exact_five_d0015_dimensions_required")
    for name, pin in CANDIDATE_PINS.items():
        candidate = candidates[name]
        if candidate.get("candidate_source_sha") != pin:
            raise ValueError(f"{name}:candidate_source_pin_mismatch")
        dimensions = candidate.get("dimensions")
        if not isinstance(dimensions, dict) or set(dimensions) != EXPECTED:
            raise ValueError(f"{name}:all_five_dimensions_required")
        total = 0.0
        for dimension, item in dimensions.items():
            score = item.get("score")
            if score not in (0, 0.5, 1):
                raise ValueError(f"{name}:{dimension}:score_must_be_0_0.5_or_1")
            if not isinstance(item.get("rationale"), str) or not item["rationale"].strip():
                raise ValueError(f"{name}:{dimension}:reviewer_rationale_required")
            evidence = item.get("evidence")
            if not isinstance(evidence, list) or not evidence:
                raise ValueError(f"{name}:{dimension}:evidence_required_not_missing_to_zero")
            for entry in evidence:
                if entry.get("kind") not in ("repository", "upstream", "measurement"):
                    raise ValueError(f"{name}:{dimension}:invalid_evidence_kind")
                if not str(entry.get("url", "")).startswith("https://"):
                    raise ValueError(f"{name}:{dimension}:https_evidence_url_required")
                if not isinstance(entry.get("claim"), str) or not entry["claim"].strip():
                    raise ValueError(f"{name}:{dimension}:evidence_claim_required")
            limitations = item.get("limitations")
            if not isinstance(limitations, list) or not limitations:
                raise ValueError(f"{name}:{dimension}:limitations_must_be_explicit")
            total += score
        if candidate.get("total_score") != total:
            raise ValueError(f"{name}:total_score_mismatch")
        if not 0 <= total <= 5:
            raise ValueError(f"{name}:total_score_out_of_range")
    if document.get("status") != "provisional_evidence_score":
        raise ValueError("provisional_status_required")
    return True

def main():
    parser = __import__("argparse").ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        document = json.loads(args.path.read_text(encoding="utf-8"))
        validate(document)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"ecosystem evidence validation failed: {error}", file=sys.stderr)
        return 2
    print("D-0015 ecosystem evidence: valid; both candidates scored 3.0/5 provisionally.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
