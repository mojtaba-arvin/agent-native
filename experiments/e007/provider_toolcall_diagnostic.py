"""Conservative classification of provider tool-call failures at output limits."""
from __future__ import annotations

from typing import Any


def classify_provider_failure(evidence: dict[str, Any]) -> dict[str, Any]:
    """Classify evidence without promoting correlation to proven causality.

    A generation-limit correlation requires all of: HTTP 500, the known malformed
    tool-argument diagnostic, service.propose, and server generation exactly equal
    to the configured per-request num_predict limit. Missing or contradictory
    evidence stays unclassified.
    """
    generation = evidence.get("generation")
    cell = evidence.get("cell")
    if not isinstance(generation, dict) or not isinstance(cell, dict):
        return {"classification": "insufficient_evidence", "causal_status": "unknown"}

    cap = generation.get("num_predict")
    generated = generation.get("failed_request_eval_tokens")
    if type(cap) is not int or cap <= 0 or type(generated) is not int or generated < 0:
        return {"classification": "insufficient_evidence", "causal_status": "unknown"}

    failure = cell.get("failure")
    error = cell.get("error")
    tool = cell.get("tool")
    status = cell.get("http_status")
    if (
        failure != "provider_http_500"
        or status != 500
        or tool != "service.propose"
        or not isinstance(error, str)
        or "invalid tool call arguments" not in error
        or "unexpected end of JSON input" not in error
    ):
        return {"classification": "unclassified_provider_failure", "causal_status": "not_established"}

    if generated < cap:
        return {"classification": "generation_limit_not_demonstrated", "causal_status": "not_supported"}
    if generated > cap:
        return {"classification": "contradictory_generation_evidence", "causal_status": "unknown"}

    raw_captured = generation.get("failed_response_body_captured")
    if type(raw_captured) is not bool:
        return {"classification": "insufficient_evidence", "causal_status": "unknown"}

    return {
        "classification": "generation_limit_correlated",
        "causal_status": "strongly_supported_not_proven" if not raw_captured else "correlated_raw_response_available",
    }
