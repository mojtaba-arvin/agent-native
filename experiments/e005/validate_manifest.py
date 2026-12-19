"""Fail-closed validation for preparation-only E-005 paired trial manifests.

This module validates preregistration metadata only. It never dispatches a model,
executes a trial, or grants an execution capability.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

HEX40 = re.compile(r"^[a-f0-9]{40}$")
HEX64 = re.compile(r"^[a-f0-9]{64}$")
FORBIDDEN_KEYS = {"oracle", "expected_outcomes", "answer_key", "scoring_rubric", "hidden_assertions"}


def _has_forbidden_key(value: Any) -> bool:
    if isinstance(value, dict):
        return any(str(key).lower() in FORBIDDEN_KEYS or _has_forbidden_key(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_has_forbidden_key(item) for item in value)
    return False


def validate_manifest(manifest: Any) -> list[str]:
    """Return stable diagnostic codes; an empty list means the manifest is valid."""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["MANIFEST_SHAPE"]
    allowed_manifest_keys = {"schema_version", "experiment", "run_plan_id", "source_revision", "fixture_sha256", "task_set_sha256", "catalog_sha256", "environment", "repetitions", "execution_allowed", "trials"}
    if set(manifest) - allowed_manifest_keys:
        errors.append("MANIFEST_FIELDS_INVALID")
    if manifest.get("schema_version") != "1.0" or manifest.get("experiment") != "E-005":
        errors.append("MANIFEST_VERSION")
    if manifest.get("execution_allowed") is not False:
        errors.append("EXECUTION_MUST_REMAIN_DISABLED")
    if not isinstance(manifest.get("run_plan_id"), str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{2,79}", manifest["run_plan_id"]):
        errors.append("RUN_PLAN_ID")
    if not isinstance(manifest.get("source_revision"), str) or not HEX40.fullmatch(manifest["source_revision"]):
        errors.append("SOURCE_REVISION_UNPINNED")
    for field in ("fixture_sha256", "task_set_sha256", "catalog_sha256"):
        if not isinstance(manifest.get(field), str) or not HEX64.fullmatch(manifest[field]):
            errors.append("CONTENT_HASH_INVALID")
    environment = manifest.get("environment")
    if not isinstance(environment, dict) or set(environment) != {"os", "architecture", "runtime", "runner_class"} or any(
        not isinstance(environment.get(key), str) or not environment[key].strip()
        for key in ("os", "architecture", "runtime", "runner_class")
    ):
        errors.append("ENVIRONMENT_INCOMPLETE")
    elif environment.get("runner_class") not in {"hosted", "controlled_host", "local_reproduction"}:
        errors.append("RUNNER_CLASS_INVALID")
    repetitions = manifest.get("repetitions")
    if isinstance(repetitions, bool) or not isinstance(repetitions, int) or not 1 <= repetitions <= 1000:
        errors.append("REPETITIONS_INVALID")
    trials = manifest.get("trials")
    if not isinstance(trials, list) or len(trials) < 2:
        errors.append("TRIALS_INCOMPLETE")
        trials = []
    if _has_forbidden_key(manifest):
        errors.append("HIDDEN_ORACLE_LEAKAGE")

    trial_ids: set[str] = set()
    pairs: dict[str, list[dict]] = defaultdict(list)
    for trial in trials:
        if not isinstance(trial, dict):
            errors.append("TRIAL_SHAPE")
            continue
        allowed_trial_keys = {"trial_id", "pair_id", "cohort", "protocol", "disclosure", "model", "tokenizer", "generation", "budget", "randomization_seed", "stopping_rule_id", "metrics", "unavailable_metric_reasons"}
        if set(trial) - allowed_trial_keys:
            errors.append("TRIAL_FIELDS_INVALID")
        trial_id, pair_id = trial.get("trial_id"), trial.get("pair_id")
        if not isinstance(trial_id, str) or not trial_id.strip() or trial_id in trial_ids:
            errors.append("TRIAL_ID_INVALID_OR_DUPLICATE")
        else:
            trial_ids.add(trial_id)
        if not isinstance(pair_id, str) or not pair_id.strip():
            errors.append("PAIR_ID_MISSING")
        else:
            pairs[pair_id].append(trial)
        if trial.get("cohort") not in {"constrained", "general", "advanced"}:
            errors.append("COHORT_INVALID")
        if trial.get("protocol") not in {"structured_native", "json_rpc", "mcp_compatible", "cli_workflow"}:
            errors.append("PROTOCOL_INVALID")
        if trial.get("disclosure") not in {"upfront", "progressive"}:
            errors.append("DISCLOSURE_INVALID")
        for group, fields in {
            "model": ("provider", "model_id", "revision"),
            "tokenizer": ("id", "revision"),
        }.items():
            value = trial.get(group)
            expected_keys = set(fields)
            if not isinstance(value, dict) or set(value) != expected_keys or any(
                not isinstance(value.get(field), str) or not value[field].strip() for field in fields
            ):
                errors.append(f"{group.upper()}_UNPINNED")
        budget = trial.get("budget")
        if not isinstance(budget, dict) or any(
            isinstance(budget.get(field), bool) or not isinstance(budget.get(field), int) or budget[field] < 1
            for field in ("input_tokens", "output_tokens", "tool_calls", "wall_time_ms")
        ):
            errors.append("BUDGET_INVALID")
        if not isinstance(trial.get("generation"), dict) or not trial["generation"]:
            errors.append("GENERATION_SETTINGS_MISSING")
        if isinstance(trial.get("randomization_seed"), bool) or not isinstance(trial.get("randomization_seed"), int):
            errors.append("RANDOMIZATION_SEED_MISSING")
        if not isinstance(trial.get("stopping_rule_id"), str) or not trial["stopping_rule_id"].strip():
            errors.append("STOPPING_RULE_MISSING")
        metrics = trial.get("metrics")
        required_metrics = {
            "input_tokens", "output_tokens", "tool_calls", "wall_time_ms",
            "repair_loops", "task_completion", "human_intervention",
        }
        if not isinstance(metrics, dict) or set(metrics) != required_metrics:
            errors.append("METRIC_CONTRACT_INVALID")
        else:
            if any(not isinstance(metrics.get(key), str) or metrics[key] not in {"provider_exact", "unavailable"} for key in ("input_tokens", "output_tokens")):
                errors.append("TOKEN_METRIC_MUST_BE_EXACT_OR_UNAVAILABLE")
            if any(metrics.get(key) != expected for key, expected in {
                "tool_calls": "instrumented", "wall_time_ms": "monotonic_clock",
                "repair_loops": "instrumented", "task_completion": "independent_oracle",
                "human_intervention": "instrumented",
            }.items()):
                errors.append("METRIC_INSTRUMENTATION_INVALID")
            reasons = trial.get("unavailable_metric_reasons", {})
            if not isinstance(reasons, dict):
                errors.append("UNAVAILABLE_REASON_INVALID")
            else:
                for key in ("input_tokens", "output_tokens"):
                    if metrics.get(key) == "unavailable" and (
                        not isinstance(reasons.get(key), str) or not reasons[key].strip()
                    ):
                        errors.append("UNAVAILABLE_REASON_REQUIRED")
                    if metrics.get(key) == "provider_exact" and key in reasons:
                        errors.append("UNAVAILABLE_REASON_CONTRADICTS_EXACT_METRIC")

    for pair_id, members in pairs.items():
        if len(members) != 2:
            errors.append("PAIR_CARDINALITY_INVALID")
            continue
        left, right = members
        invariant_fields = ("cohort", "model", "tokenizer", "generation", "budget",
                            "randomization_seed", "stopping_rule_id")
        if any(left.get(field) != right.get(field) for field in invariant_fields):
            errors.append("PAIR_METADATA_MISMATCH")
        if left.get("protocol") == right.get("protocol") and left.get("disclosure") == right.get("disclosure"):
            errors.append("PAIR_HAS_NO_COMPARISON")
        if left.get("protocol") != right.get("protocol") and left.get("disclosure") != right.get("disclosure"):
            errors.append("PAIR_CHANGES_MULTIPLE_DIMENSIONS")
    return sorted(set(errors))
