#!/usr/bin/env python3
"""Analyze a completed, preregistered T02 Rust/Go cohort. Never launches workloads."""

from __future__ import annotations

import argparse
import itertools
import json
import math
import random
import re
import statistics
import sys
try:
    from .failure_assertions import EXPECTED_ASSERTION_IDS
except ImportError:  # Direct script execution from the T02 directory.
    from failure_assertions import EXPECTED_ASSERTION_IDS
from pathlib import Path
from typing import Any

CANDIDATES = ("Rust/Tokio + Hyper", "Go/net/http")
WEIGHTS = {
    "p99_ms": 25,
    "completed_rps": 20,
    "peak_memory_bytes": 15,
    "cpu_seconds": 10,
    "ecosystem_score": 10,
    "failure_semantics": 10,
    "startup_ms": 5,
    "artifact_size_bytes": 5,
}
LOWER = ("p99_ms", "peak_memory_bytes", "cpu_seconds", "startup_ms", "artifact_size_bytes")
METRICS = ("completed_rps", "p50_ms", "p95_ms", "p99_ms", "max_ms", "peak_memory_bytes", "cpu_seconds", "startup_ms")
MEMORY_LIMIT = 1_073_741_824
HEX_256 = re.compile(r"^[0-9a-f]{64}$")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def validate_input(data: dict[str, Any]) -> tuple[bool, list[str], dict[str, list[dict[str, Any]]]]:
    errors: list[str] = []
    require(isinstance(data, dict), "top-level evidence must be a JSON object")
    require(data.get("schema_version") == 1, "schema_version must equal 1")
    prereg = data.get("preregistration")
    require(isinstance(prereg, dict), "preregistration object is required")
    require(isinstance(prereg.get("bootstrap_seed"), int) and not isinstance(prereg.get("bootstrap_seed"), bool), "preregistered integer bootstrap_seed is required")
    require(0 <= prereg.get("bootstrap_seed", -1) <= (2**64 - 1), "bootstrap_seed must be an unsigned 64-bit integer")
    randomization_seed = prereg.get("randomization_seed")
    require(isinstance(randomization_seed, str) and re.fullmatch(r"[0-9a-f]{32}", randomization_seed), "preregistered 128-bit randomization_seed is required")
    require(prereg.get("bootstrap_seed") != int(randomization_seed, 16), "bootstrap_seed must be distinct from randomization_seed")
    require(prereg.get("bootstrap_resamples") == 10000, "D-0015 requires exactly 10,000 bootstrap resamples")
    require(isinstance(prereg.get("failure_assertion_set_sha256"), str) and HEX_256.fullmatch(prereg["failure_assertion_set_sha256"]), "preregistered D-0015 failure assertion set SHA-256 is required")
    require(prereg.get("failure_assertion_executor_ready") is True, "D-0015 failure assertion executor must be ready before cohort execution")
    require(prereg.get("weights") == WEIGHTS, "weights differ from frozen D-0015/T02 weights")
    require(prereg.get("repetitions_per_candidate") == 10, "exactly 10 repetitions are required")
    require(prereg.get("measured_requests_per_repetition") == 5000, "exactly 5,000 measured requests are required")
    require(prereg.get("warmup_requests_per_repetition") == 250, "exactly 250 warm-up requests are required")
    require(prereg.get("concurrency") == 32 and prereg.get("target_rps") == 100, "registered 32 concurrency / 100 RPS envelope required")
    for key in ("host_fingerprint", "storage_config_digest", "fixture_digest", "request_schedule_digest"):
        require(isinstance(prereg.get(key), str) and prereg[key], f"preregistration.{key} is required")
    candidates = data.get("candidates")
    require(isinstance(candidates, dict) and set(candidates) == set(CANDIDATES), "exact Rust and Go candidate records are required")

    all_runs: dict[str, list[dict[str, Any]]] = {}
    pair_sets: dict[str, set[str]] = {}
    for candidate in CANDIDATES:
        record = candidates[candidate]
        require(isinstance(record, dict), f"{candidate}: candidate record is required")
        require(isinstance(record.get("source_sha"), str) and re.fullmatch(r"[0-9a-f]{40}", record["source_sha"]), f"{candidate}: exact source_sha required")
        require(isinstance(record.get("image_digest"), str) and re.fullmatch(r"sha256:[0-9a-f]{64}", record["image_digest"]), f"{candidate}: immutable sha256 image_digest required")
        require(isinstance(record.get("toolchain_version"), str) and record["toolchain_version"], f"{candidate}: toolchain_version required")
        require(isinstance(record.get("artifact_size_bytes"), int) and not isinstance(record.get("artifact_size_bytes"), bool) and record["artifact_size_bytes"] > 0, f"{candidate}: comparable positive artifact_size_bytes required")
        require(record.get("artifact_scope") == "complete_linux_amd64_deployable_payload", f"{candidate}: artifact scope must be complete Linux amd64 payload")
        require(isinstance(record.get("artifact_evidence"), str) and record["artifact_evidence"], f"{candidate}: artifact evidence reference required")
        ecosystem = record.get("ecosystem_score")
        require(isinstance(ecosystem, (int, float)) and not isinstance(ecosystem, bool) and 0 <= ecosystem <= 5, f"{candidate}: ecosystem_score must be numeric 0..5")
        require(isinstance(record.get("ecosystem_evidence"), list) and len(record["ecosystem_evidence"]) == 5 and all(isinstance(item, str) and item.strip() for item in record["ecosystem_evidence"]), f"{candidate}: five non-empty rubric evidence references required")
        runs = record.get("runs")
        require(isinstance(runs, list) and len(runs) == 10, f"{candidate}: exactly 10 run records required")
        ids: set[str] = set()
        run_ids: set[str] = set()
        for index, run in enumerate(runs):
            require(isinstance(run, dict), f"{candidate}: run {index} must be an object")
            require(isinstance(run.get("run_id"), str) and run["run_id"].strip(), f"{candidate}: run {index} requires a non-empty run_id")
            require(run["run_id"] not in run_ids, f"{candidate}: duplicate run_id {run['run_id']}")
            run_ids.add(run["run_id"])
            require(run.get("source_sha") == record["source_sha"], f"{candidate}/{run['run_id']}: source_sha differs from candidate provenance")
            require(run.get("image_digest") == record["image_digest"], f"{candidate}/{run['run_id']}: image_digest differs from candidate provenance")
            require(run.get("toolchain_version") == record["toolchain_version"], f"{candidate}/{run['run_id']}: toolchain_version differs from candidate provenance")
            require(isinstance(run.get("pair_id"), str) and run["pair_id"].strip(), f"{candidate}: run {index} requires a non-empty pair_id")
            require(isinstance(run.get("seed"), int) and not isinstance(run.get("seed"), bool), f"{candidate}: run {index} requires an integer seed")
            pair_id = run["pair_id"]
            require(pair_id not in ids, f"{candidate}: duplicate pair_id {pair_id}")
            ids.add(pair_id)
            for key in METRICS:
                value = run.get(key)
                require(isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0, f"{candidate}/{pair_id}: positive numeric {key} required")
            require(run["p50_ms"] <= run["p95_ms"] <= run["p99_ms"] <= run["max_ms"], f"{candidate}/{pair_id}: latency percentiles must satisfy p50 <= p95 <= p99 <= max")
            require(isinstance(run.get("completed_requests"), int) and not isinstance(run.get("completed_requests"), bool) and run["completed_requests"] == 5000, f"{candidate}/{pair_id}: completed_requests must equal 5000")
            require(isinstance(run.get("functional_conformance_pass"), bool), f"{candidate}/{pair_id}: boolean functional_conformance_pass required")
            for key in ("integrity_violations", "failure_assertions_passed", "failure_assertions_failed", "failure_assertions_unmeasured", "failure_assertions_total", "oom_events"):
                require(isinstance(run.get(key), int) and not isinstance(run.get(key), bool) and run[key] >= 0, f"{candidate}/{pair_id}: non-negative integer {key} required")
            require(run["failure_assertions_total"] == len(EXPECTED_ASSERTION_IDS), f"{candidate}/{pair_id}: registered failure assertion total mismatch")
            require(
                run["failure_assertions_passed"] + run["failure_assertions_failed"] + run["failure_assertions_unmeasured"] == run["failure_assertions_total"]
                and run["failure_assertions_passed"] == run["failure_assertions_total"]
                and run["failure_assertions_failed"] == 0
                and run["failure_assertions_unmeasured"] == 0
                and run.get("failure_assertion_status") == "pass",
                f"{candidate}/{pair_id}: complete D-0015 failure assertion suite must pass",
            )
            require(run.get("failure_assertion_set_sha256") == prereg["failure_assertion_set_sha256"], f"{candidate}/{pair_id}: failure assertion registry digest differs from preregistration")
            assertion_results = run.get("failure_assertion_results")
            require(
                isinstance(assertion_results, list)
                and [item.get("id") for item in assertion_results if isinstance(item, dict)] == list(EXPECTED_ASSERTION_IDS)
                and len(assertion_results) == len(EXPECTED_ASSERTION_IDS)
                and all(item.get("status") == "pass" and isinstance(item.get("evidence_ref"), str) and item["evidence_ref"] for item in assertion_results),
                f"{candidate}/{pair_id}: complete per-assertion evidence is required",
            )
            require(isinstance(run.get("raw_trace_sha256"), str) and HEX_256.fullmatch(run["raw_trace_sha256"]), f"{candidate}/{pair_id}: raw trace SHA-256 required")
            require(isinstance(run.get("ledger_entry"), str) and run["ledger_entry"], f"{candidate}/{pair_id}: ledger_entry required")
            for key in ("host_fingerprint", "storage_config_digest", "fixture_digest", "request_schedule_digest"):
                require(run.get(key) == prereg.get(key), f"{candidate}/{pair_id}: {key} differs from preregistration")
        all_runs[candidate] = runs
        pair_sets[candidate] = ids

    require(pair_sets[CANDIDATES[0]] == pair_sets[CANDIDATES[1]], "Rust and Go must contain the same 10 matched pair IDs")
    rust_by_pair = {str(r["pair_id"]): r for r in all_runs[CANDIDATES[0]]}
    go_by_pair = {str(r["pair_id"]): r for r in all_runs[CANDIDATES[1]]}
    for pair_id in rust_by_pair:
        require(rust_by_pair[pair_id]["seed"] == go_by_pair[pair_id]["seed"], f"pair {pair_id}: workload seeds differ")
    return True, errors, all_runs


def gate_failures(candidate: str, record: dict[str, Any], runs: list[dict[str, Any]]) -> list[str]:
    failures: list[str] = []
    for run in runs:
        pair = run["pair_id"]
        checks = {
            "functional_conformance": run["functional_conformance_pass"] is True,
            "integrity": run["integrity_violations"] == 0,
            "failure_semantics": run["failure_assertions_passed"] == run["failure_assertions_total"],
            "throughput": run["completed_rps"] >= 100,
            "p99": run["p99_ms"] <= 100,
            "CPU": run["cpu_seconds"] <= 25,
            "memory": run["peak_memory_bytes"] <= MEMORY_LIMIT,
            "OOM": run["oom_events"] == 0,
        }
        failures.extend(f"{pair}:{name}" for name, passed in checks.items() if not passed)
    return failures


def normalized_score(values: dict[str, float], best: dict[str, float], weights: dict[str, float]) -> float:
    normalized = {
        "p99_ms": best["p99_ms"] / values["p99_ms"],
        "completed_rps": values["completed_rps"] / best["completed_rps"],
        "peak_memory_bytes": best["peak_memory_bytes"] / values["peak_memory_bytes"],
        "cpu_seconds": best["cpu_seconds"] / values["cpu_seconds"],
        "ecosystem_score": values["ecosystem_score"] / 5,
        "failure_semantics": 1.0,
        "startup_ms": best["startup_ms"] / values["startup_ms"],
        "artifact_size_bytes": best["artifact_size_bytes"] / values["artifact_size_bytes"],
    }
    return sum(weights[key] * normalized[key] for key in WEIGHTS)


def medians(record: dict[str, Any], runs: list[dict[str, Any]]) -> dict[str, float]:
    result = {key: statistics.median(run[key] for run in runs) for key in METRICS}
    result["ecosystem_score"] = float(record["ecosystem_score"])
    result["failure_semantics"] = 1.0
    result["artifact_size_bytes"] = float(record["artifact_size_bytes"])
    return result


def stability_summary(runs: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """Summarize between-repetition stability without pooling request-level samples."""
    summary: dict[str, dict[str, float]] = {}
    for key in METRICS:
        values = [float(run[key]) for run in runs]
        mean = statistics.mean(values)
        sd = statistics.stdev(values) if len(values) > 1 else 0.0
        summary[key] = {
            "median": statistics.median(values),
            "minimum": min(values),
            "maximum": max(values),
            "sample_sd": sd,
            "coefficient_of_variation": sd / mean if mean else 0.0,
        }
    return summary


def percentile(sorted_values: list[float], fraction: float) -> float:
    position = (len(sorted_values) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * (position - lower)


def bootstrap_ci(differences: list[float], seed: int, resamples: int = 10000) -> dict[str, float]:
    rng = random.Random(seed)
    n = len(differences)
    means = [statistics.mean(rng.choices(differences, k=n)) for _ in range(resamples)]
    means.sort()
    return {"lower_95": percentile(means, 0.025), "upper_95": percentile(means, 0.975), "resamples": resamples, "seed": seed}


def sensitivity(rust: dict[str, float], go: dict[str, float], best: dict[str, float], baseline_difference: float) -> dict[str, Any]:
    signs: set[int] = set()
    minimum = float("inf")
    maximum = float("-inf")
    names = list(WEIGHTS)
    for factors in itertools.product((0.8, 1.2), repeat=len(names)):
        varied = {name: WEIGHTS[name] * factor for name, factor in zip(names, factors)}
        total = sum(varied.values())
        varied = {name: value * 100 / total for name, value in varied.items()}
        difference = normalized_score(rust, best, varied) - normalized_score(go, best, varied)
        minimum, maximum = min(minimum, difference), max(maximum, difference)
        signs.add(1 if difference > 1e-12 else -1 if difference < -1e-12 else 0)
    baseline_sign = 1 if baseline_difference > 0 else -1 if baseline_difference < 0 else 0
    return {
        "variants_checked": 2 ** len(names),
        "difference_min": minimum,
        "difference_max": maximum,
        "ordering_stable": signs == {baseline_sign},
    }


def analyze_incomplete(data: dict[str, Any]) -> dict[str, Any]:
    """Preserve measured observations while failing closed on missing frozen evidence."""
    errors = data.get("evidence_gaps")
    if not isinstance(errors, list) or not errors:
        raise ValueError("schema_v2_requires_explicit_evidence_gaps")
    startup_gap_recorded = any(
        isinstance(gap, dict) and gap.get("id") == "startup_ms_missing"
        for gap in errors
    )
    if data.get("decision_rule") != "D-0015/T02":
        raise ValueError("schema_v2_decision_rule_mismatch")
    expected = set(CANDIDATES)
    runs = data.get("run_level_metrics")
    hard_gates = data.get("hard_gate_observations")
    medians = data.get("run_level_medians")
    stability = data.get("stability")
    if not isinstance(runs, dict) or set(runs) != expected:
        raise ValueError("schema_v2_exact_candidate_run_metrics_required")
    if not isinstance(hard_gates, dict) or set(hard_gates) != expected:
        raise ValueError("schema_v2_exact_candidate_hard_gates_required")
    if not isinstance(medians, dict) or set(medians) != expected:
        raise ValueError("schema_v2_candidate_medians_required")
    if not isinstance(stability, dict) or set(stability) != expected:
        raise ValueError("schema_v2_candidate_stability_required")
    for candidate in CANDIDATES:
        candidate_runs = runs[candidate]
        if not isinstance(candidate_runs, list) or len(candidate_runs) != 10:
            raise ValueError(f"{candidate}:schema_v2_requires_ten_measured_pair_records")
        run_ids = [run.get("run_id") for run in candidate_runs if isinstance(run, dict)]
        if len(run_ids) != 10 or len(set(run_ids)) != 10 or any(not value for value in run_ids):
            raise ValueError(f"{candidate}:schema_v2_run_ids_must_be_unique")
        for run in candidate_runs:
            if "startup_ms" not in run:
                if not startup_gap_recorded or "startup_measurement" in run:
                    raise ValueError(f"{candidate}:startup_ms_missing_or_invalid")
            else:
                startup = run.get("startup_ms")
                measurement = run.get("startup_measurement")
                if isinstance(startup, bool) or not isinstance(startup, (int, float)) or not math.isfinite(startup) or startup <= 0:
                    raise ValueError(f"{candidate}:startup_ms must not be synthesized; positive monotonic measurement required")
                if not isinstance(measurement, dict) or measurement.get("clock") != "CLOCK_MONOTONIC":
                    raise ValueError(f"{candidate}:startup_monotonic_clock_attestation_missing")
                start_ns = measurement.get("start_monotonic_ns")
                ready_ns = measurement.get("ready_monotonic_ns")
                if any(isinstance(value, bool) or not isinstance(value, int) for value in (start_ns, ready_ns)) or start_ns <= 0 or ready_ns <= start_ns:
                    raise ValueError(f"{candidate}:startup_monotonic_timestamps_invalid")
                if measurement.get("ready_probe") != "GET /health returned a successful response":
                    raise ValueError(f"{candidate}:startup_readiness_probe_attestation_mismatch")
                derived = (ready_ns - start_ns) / 1_000_000
                if not math.isclose(float(startup), derived, rel_tol=0.0, abs_tol=0.000001):
                    raise ValueError(f"{candidate}:startup_ms_does_not_match_monotonic_timestamps")
            failure_fields = (
                "failure_assertions_passed", "failure_assertions_failed", "failure_assertions_unmeasured",
                "failure_assertions_total", "failure_assertion_set_sha256", "failure_assertion_status",
                "failure_assertion_results",
            )
            if any(field in run for field in failure_fields):
                passed = run.get("failure_assertions_passed")
                failed = run.get("failure_assertions_failed")
                unmeasured = run.get("failure_assertions_unmeasured")
                total = run.get("failure_assertions_total")
                counts = (passed, failed, unmeasured, total)
                if any(isinstance(value, bool) or not isinstance(value, int) for value in counts):
                    raise ValueError(f"{candidate}:failure_assertion_counts_invalid")
                if total != len(EXPECTED_ASSERTION_IDS) or min(passed, failed, unmeasured) < 0 or passed + failed + unmeasured != total:
                    raise ValueError(f"{candidate}:failure_assertion_count_total_mismatch")
                if not isinstance(run.get("failure_assertion_set_sha256"), str) or not HEX_256.fullmatch(run["failure_assertion_set_sha256"]):
                    raise ValueError(f"{candidate}:failure_assertion_set_digest_missing_or_invalid")
                results = run.get("failure_assertion_results")
                if not isinstance(results, list) or [item.get("id") for item in results if isinstance(item, dict)] != list(EXPECTED_ASSERTION_IDS) or len(results) != total:
                    raise ValueError(f"{candidate}:failure_assertion_results_do_not_match_registered_set")
                for result in results:
                    if result.get("status") not in {"pass", "fail", "unmeasured"}:
                        raise ValueError(f"{candidate}:failure_assertion_result_status_invalid")
                    if result.get("status") == "unmeasured" and not result.get("reason"):
                        raise ValueError(f"{candidate}:unmeasured_failure_assertion_reason_missing")
                    if result.get("status") in {"pass", "fail"} and not result.get("evidence_ref"):
                        raise ValueError(f"{candidate}:measured_failure_assertion_evidence_ref_missing")
                expected_status = "fail" if failed else "unmeasured" if unmeasured else "pass"
                if run.get("failure_assertion_status") != expected_status:
                    raise ValueError(f"{candidate}:failure_assertion_status_mismatch")
        if not isinstance(hard_gates[candidate], dict):
            raise ValueError(f"{candidate}:schema_v2_hard_gate_observations_invalid")
        for gate, result in hard_gates[candidate].items():
            if not isinstance(result, dict) or result.get("status") not in {"pass", "fail", "unmeasured"}:
                raise ValueError(f"{candidate}:{gate}:hard_gate_status_must_be_pass_fail_or_unmeasured")
    attestation = data.get("preregistration_attestation")
    if not isinstance(attestation, dict) or not attestation.get("raw_preregistration_sha256"):
        raise ValueError("schema_v2_frozen_preregistration_attestation_required")
    assertion_set_sha256 = attestation.get("failure_assertion_set_sha256")
    runs_with_assertions = [
        run for candidate_runs in runs.values() for run in candidate_runs
        if "failure_assertion_set_sha256" in run
    ]
    if assertion_set_sha256 is not None:
        if attestation.get("failure_assertion_executor_ready") is not True:
            raise ValueError("schema_v2_failure_assertion_executor_not_ready")
        if not isinstance(assertion_set_sha256, str) or not HEX_256.fullmatch(assertion_set_sha256):
            raise ValueError("schema_v2_failure_assertion_set_digest_invalid")
        if len(runs_with_assertions) != 20 or any(run.get("failure_assertion_set_sha256") != assertion_set_sha256 for run in runs_with_assertions):
            raise ValueError("schema_v2_failure_assertion_set_digest_mismatch")
    elif runs_with_assertions:
        raise ValueError("schema_v2_failure_assertion_attestation_missing")
    if "bootstrap_seed" in attestation:
        bootstrap_seed = attestation.get("bootstrap_seed")
        if isinstance(bootstrap_seed, bool) or not isinstance(bootstrap_seed, int) or not 0 <= bootstrap_seed <= (2**64 - 1):
            raise ValueError("schema_v2_preregistered_bootstrap_seed_invalid")
        if attestation.get("bootstrap_resamples") != 10000:
            raise ValueError("schema_v2_preregistered_bootstrap_resamples_invalid")
        cohort_for_seed = data.get("cohort") or {}
        randomization_seed = cohort_for_seed.get("randomization_seed")
        if not isinstance(randomization_seed, str) or not re.fullmatch(r"[0-9a-f]{32}", randomization_seed):
            raise ValueError("schema_v2_randomization_seed_missing_or_invalid")
        if bootstrap_seed == int(randomization_seed, 16):
            raise ValueError("schema_v2_bootstrap_seed_must_be_distinct_from_randomization_seed")
    input_attestation = data.get("input_digest_attestation")
    cohort = data.get("cohort")
    if not isinstance(cohort, dict) or not isinstance(input_attestation, dict):
        raise ValueError("schema_v2_pair_input_digest_attestation_required")
    if input_attestation.get("status") != "verified_by_pinned_runner_source":
        raise ValueError("schema_v2_pair_input_digest_attestation_required")
    if input_attestation.get("runner_source_commit") != cohort.get("source_sha"):
        raise ValueError("schema_v2_runner_source_commit_mismatch")
    if input_attestation.get("workload_spec_sha256") != cohort.get("workload_spec_sha256"):
        raise ValueError("schema_v2_workload_spec_attestation_mismatch")
    if not isinstance(input_attestation.get("runner_source_sha256"), str) or not HEX_256.fullmatch(input_attestation["runner_source_sha256"]):
        raise ValueError("schema_v2_runner_source_sha256_required")
    if input_attestation.get("pair_input_hashes_checked_before_execution") is not True:
        raise ValueError("schema_v2_pair_input_hash_checks_not_attested")
    if input_attestation.get("published_input_file_hashes_verified_by_archive_manifest") is not True:
        raise ValueError("schema_v2_published_input_checksums_not_attested")
    if data.get("selection_authorized") is not False:
        raise ValueError("schema_v2_selection_must_remain_unauthorized")
    return {
        "schema_version": 2,
        "decision_rule": "D-0015/T02",
        "evidence_complete": False,
        "selection": "no_selection",
        "selection_reason": "The frozen measured cohort is missing preregistered required evidence; no candidate may be selected.",
        "evidence_errors": errors,
        "preregistration_attestation": attestation,
        "input_digest_attestation": input_attestation,
        "hard_gate_observations": hard_gates,
        "run_level_metrics": runs,
        "run_level_medians": medians,
        "stability": stability,
        "supplemental_ci_evidence": data.get("supplemental_ci_evidence", []),
        "weighted_analysis_status": "not_run_incomplete_evidence",
        "bootstrap": None,
        "weight_sensitivity": None,
        "scores": None,
        "selection_authorized": False,
        "capacity_evidence_authorized": False,
    }


def analyze(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("schema_version") == 2:
        return analyze_incomplete(data)
    try:
        _, _, runs = validate_input(data)
    except (ValueError, TypeError, KeyError) as error:
        return {
            "schema_version": 1,
            "decision_rule": "D-0015/T02",
            "evidence_complete": False,
            "selection": "no_selection",
            "selection_reason": "required evidence is missing or invalid",
            "evidence_errors": [str(error)],
            "scores": None,
            "bootstrap": None,
            "weight_sensitivity": None,
        }
    records = data["candidates"]
    failures = {name: gate_failures(name, records[name], runs[name]) for name in CANDIDATES}
    report: dict[str, Any] = {
        "schema_version": 1,
        "decision_rule": "D-0015/T02",
        "evidence_complete": True,
        "hard_gates": {name: {"passed": not failures[name], "failures": failures[name]} for name in CANDIDATES},
        "scores": None,
        "bootstrap": None,
        "weight_sensitivity": None,
        "selection": "no_selection",
    }
    values = {name: medians(records[name], runs[name]) for name in CANDIDATES}
    report["run_level_medians"] = values
    report["run_level_metrics"] = {
        candidate: [
            {"run_id": run["run_id"], "pair_id": run["pair_id"], "seed": run["seed"],
             "source_sha": run["source_sha"], "image_digest": run["image_digest"],
             "toolchain_version": run["toolchain_version"],
             **{key: run[key] for key in METRICS}}
            for run in runs[candidate]
        ]
        for candidate in CANDIDATES
    }
    report["stability"] = {
        candidate: stability_summary(runs[candidate])
        for candidate in CANDIDATES
    }
    if any(failures.values()):
        if not failures[CANDIDATES[0]] and failures[CANDIDATES[1]]:
            report["selection"] = CANDIDATES[0]
            report["selection_reason"] = "sole candidate passing every hard gate; no weighted score computed"
        elif not failures[CANDIDATES[1]] and failures[CANDIDATES[0]]:
            report["selection"] = CANDIDATES[1]
            report["selection_reason"] = "sole candidate passing every hard gate; no weighted score computed"
        else:
            report["selection"] = "select_neither"
            report["selection_reason"] = "neither candidate passes every hard gate"
        return report

    best = {key: min(values[name][key] for name in CANDIDATES) if key in LOWER else max(values[name][key] for name in CANDIDATES) for key in WEIGHTS}
    scores = {name: normalized_score(values[name], best, WEIGHTS) for name in CANDIDATES}
    difference = scores[CANDIDATES[0]] - scores[CANDIDATES[1]]

    rust = {str(r["pair_id"]): r for r in runs[CANDIDATES[0]]}
    go = {str(r["pair_id"]): r for r in runs[CANDIDATES[1]]}
    pair_differences: list[float] = []
    for pair_id in sorted(rust):
        pair_values = {}
        for candidate, run in ((CANDIDATES[0], rust[pair_id]), (CANDIDATES[1], go[pair_id])):
            pair_values[candidate] = {key: float(run[key]) for key in METRICS}
            pair_values[candidate]["ecosystem_score"] = float(records[candidate]["ecosystem_score"])
            pair_values[candidate]["failure_semantics"] = 1.0
            pair_values[candidate]["artifact_size_bytes"] = float(records[candidate]["artifact_size_bytes"])
        pair_best = {key: min(pair_values[c][key] for c in CANDIDATES) if key in LOWER else max(pair_values[c][key] for c in CANDIDATES) for key in WEIGHTS}
        pair_differences.append(
            normalized_score(pair_values[CANDIDATES[0]], pair_best, WEIGHTS)
            - normalized_score(pair_values[CANDIDATES[1]], pair_best, WEIGHTS)
        )

    ci = bootstrap_ci(pair_differences, data["preregistration"]["bootstrap_seed"])
    sensitivity_result = sensitivity(values[CANDIDATES[0]], values[CANDIDATES[1]], best, difference)
    margin_pass = abs(difference) >= 5
    ci_excludes_zero = ci["lower_95"] > 0 or ci["upper_95"] < 0
    if margin_pass and ci_excludes_zero and sensitivity_result["ordering_stable"]:
        report["selection"] = CANDIDATES[0] if difference > 0 else CANDIDATES[1]
        report["selection_reason"] = "5-point margin, paired 95% bootstrap interval, and ±20% weight sensitivity all pass"
    else:
        report["selection"] = "no_selection"
        report["selection_reason"] = "one or more D-0015 winner conditions did not pass"
    report["scores"] = scores
    report["score_difference_rust_minus_go"] = difference
    report["minimum_margin_passed"] = margin_pass
    report["bootstrap"] = ci
    report["weight_sensitivity"] = sensitivity_result
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="completed preregistered cohort evidence JSON")
    parser.add_argument("--output", type=Path, required=True, help="write the decision report JSON")
    args = parser.parse_args()
    try:
        data = json.loads(args.evidence.read_text(encoding="utf-8"))
        report = analyze(data)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as error:
        print(f"evidence rejected: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
