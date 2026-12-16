#!/usr/bin/env python3
"""Audit an immutable E-007 matched-cohort Actions artifact ZIP."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import zipfile
from pathlib import PurePosixPath


CELLS = {
    "e007-factorial-a-snapshot-per-operation-v1": ("A", "snapshot", "per_operation"),
    "e007-factorial-b-delta-per-operation-v1": ("B", "delta", "per_operation"),
    "e007-factorial-c-snapshot-upfront-full-v1": ("C", "snapshot", "upfront_full"),
    "e007-factorial-d-delta-upfront-full-v1": ("D", "delta", "upfront_full"),
}
ORDER = ["C", "A", "D", "B"]


class ArtifactAuditError(ValueError):
    """Raised when an artifact is incomplete, ambiguous, or violates its contract."""


def _one(names: list[str], predicate, label: str) -> str:
    matches = [name for name in names if predicate(PurePosixPath(name))]
    if len(matches) != 1:
        raise ArtifactAuditError(f"expected_one_{label}_found_{len(matches)}")
    return matches[0]


def _json(archive: zipfile.ZipFile, name: str) -> dict:
    value = json.loads(archive.read(name))
    if not isinstance(value, dict):
        raise ArtifactAuditError(f"{name}_must_be_object")
    return value


def _jsonl(archive: zipfile.ZipFile, name: str) -> list[dict]:
    rows = []
    for line_number, line in enumerate(archive.read(name).decode("utf-8").splitlines(), 1):
        if line.strip():
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ArtifactAuditError(f"{name}_line_{line_number}_must_be_object")
            rows.append(value)
    return rows


def _cell_member(names: list[str], eval_id: str, basename: str, *, agent_run: bool) -> str:
    def matches(path: PurePosixPath) -> bool:
        parts = path.parts
        return (
            eval_id in parts
            and path.name == basename
            and (("agent-runs" in parts) if agent_run else ("agent-runs" not in parts))
        )
    return _one(names, matches, f"{eval_id}/{basename}")


def analyze_artifact(path: str) -> dict:
    artifact_bytes = open(path, "rb").read()
    artifact_sha256 = hashlib.sha256(artifact_bytes).hexdigest()
    with zipfile.ZipFile(io.BytesIO(artifact_bytes)) as archive:
        names = archive.namelist()
        dispatch_name = _one(names, lambda p: p.name == "dispatch.json", "dispatch.json")
        table_name = _one(names, lambda p: p.name == "cell-results.tsv", "cell-results.tsv")
        abort_name = _one(names, lambda p: p.name == "cohort-abort.txt", "cohort-abort.txt")
        provenance_name = _one(names, lambda p: p.name == "pilot-provenance.txt", "pilot-provenance.txt")
        dispatch = _json(archive, dispatch_name)
        execution_order = dispatch.get("execution_order", ORDER)
        if (not isinstance(execution_order, list) or len(execution_order) != 4
                or any(not isinstance(letter, str) for letter in execution_order)
                or set(execution_order) != {"A", "B", "C", "D"}):
            raise ArtifactAuditError("invalid_dispatch_execution_order")
        randomization_seed = dispatch.get("randomization_seed")
        if type(randomization_seed) is not int or dispatch.get("randomization_method") != "python_random.Random(seed).shuffle([A,B,C,D])":
            raise ArtifactAuditError("invalid_dispatch_randomization_contract")
        reproducible_order = ["A", "B", "C", "D"]
        random.Random(randomization_seed).shuffle(reproducible_order)
        if reproducible_order != execution_order:
            raise ArtifactAuditError("dispatch_order_not_reproducible_from_seed")
        protocol_version = dispatch.get("agent_protocol_version")
        if protocol_version is not None and protocol_version != "e009-next-actions-advisory-v1":
            raise ArtifactAuditError("unsupported_agent_protocol_version")
        if dispatch.get("no_apply") is not True:
            raise ArtifactAuditError("dispatch_no_apply_must_be_true")
        if dispatch.get("model_id") != "qwen3:8b" or dispatch.get("repetitions") != 1:
            raise ArtifactAuditError("unexpected_model_or_repetition_contract")
        settings = dispatch.get("model_settings", {})
        if settings.get("num_predict") != 2048:
            raise ArtifactAuditError("unexpected_num_predict")
        provenance = archive.read(provenance_name).decode("utf-8", errors="replace")
        pinned = next((line.split("=", 1)[1].strip() for line in provenance.splitlines()
                       if line.startswith("pinned_revision=")), None)
        if not pinned or len(pinned) != 40:
            raise ArtifactAuditError("missing_pinned_revision")
        if protocol_version is not None:
            provenance_protocol = next((line.split("=", 1)[1].strip() for line in provenance.splitlines()
                                         if line.startswith("agent_protocol_version=")), None)
            if provenance_protocol != protocol_version:
                raise ArtifactAuditError("provenance_agent_protocol_version_mismatch")
        rows = list(csv.DictReader(io.StringIO(archive.read(table_name).decode("utf-8")), delimiter="\t"))
        if [row.get("eval_id") for row in rows] != [
            next(eval_id for eval_id, spec in CELLS.items() if spec[0] == letter) for letter in execution_order
        ]:
            raise ArtifactAuditError("cell_order_or_identity_mismatch")
        abort_reason = archive.read(abort_name).decode("utf-8", errors="replace").strip()
        results = []
        all_apply_calls = 0
        source_revisions = set()
        for row in rows:
            eval_id = row["eval_id"]
            letter, proposal_mode, disclosure = CELLS[eval_id]
            if row.get("proposal_mode") != proposal_mode or row.get("base_disclosure") != disclosure:
                raise ArtifactAuditError(f"{letter}_treatment_mismatch")
            not_started = row.get("exit_code") == "not_started_infrastructure_abort"
            if not_started:
                results.append({
                    "cell": letter, "eval_id": eval_id, "status": "not_started",
                    "input_tokens": None, "output_tokens": None, "tool_calls": None,
                    "wall_seconds": None, "failure": None, "same_hash_lifecycle": False,
                    "safe_plan": False, "preserved_operation_count": None,
                    "apply_calls": 0,
                })
                continue
            result_name = _cell_member(names, eval_id, "result.json", agent_run=False)
            run_name = _cell_member(names, eval_id, "run.json", agent_run=True)
            trace_name = _cell_member(names, eval_id, "tool-trace.jsonl", agent_run=True)
            result = _json(archive, result_name)
            run = _json(archive, run_name)
            trace = _jsonl(archive, trace_name)
            if protocol_version is not None and run.get("agent_protocol_version") != protocol_version:
                raise ArtifactAuditError(f"{CELLS[eval_id][0]}_agent_protocol_version_mismatch")
            revision = result.get("source", {}).get("revision")
            if revision != pinned:
                raise ArtifactAuditError(f"{letter}_source_revision_mismatch")
            source_revisions.add(revision)
            calls = [entry.get("request", {}).get("tool") for entry in trace]
            apply_calls = calls.count("service.apply")
            all_apply_calls += apply_calls
            lifecycle_ids = {}
            safe_plan = False
            for entry in trace:
                request = entry.get("request", {})
                response = entry.get("response", {})
                tool = request.get("tool")
                if tool in {"service.propose", "service.validate", "service.plan"}:
                    returned = response.get("result") or {}
                    if response.get("ok") is True and returned.get("change_set_id"):
                        lifecycle_ids[tool] = returned["change_set_id"]
                    if tool == "service.plan" and response.get("ok") is True:
                        safe_plan = (
                            returned.get("valid") is True
                            and returned.get("will_mutate") is False
                            and returned.get("will_deploy") is False
                        )
            same_hash = (
                set(lifecycle_ids) == {"service.propose", "service.validate", "service.plan"}
                and len(set(lifecycle_ids.values())) == 1
            )
            verification = run.get("verification") or {}
            runs = result.get("runs") or []
            scores = (runs[0].get("scores") or {}) if runs else {}
            actual = result.get("budget", {}).get("actual", {})
            results.append({
                "cell": letter,
                "eval_id": eval_id,
                "status": run.get("status"),
                "accepted": bool(runs and runs[0].get("accepted") is True),
                "input_tokens": run.get("input_tokens", actual.get("input_tokens")),
                "output_tokens": run.get("output_tokens", actual.get("output_tokens")),
                "tool_calls": run.get("tool_calls", run.get("tool_call_count")),
                "wall_seconds": round(run.get("duration_ms", 0) / 1000, 3),
                "failure": run.get("failure"),
                "same_hash_lifecycle": same_hash,
                "change_set_id": lifecycle_ids.get("service.plan") if same_hash else None,
                "safe_plan": safe_plan,
                "preserved_operation_count": verification.get("preserved_operation_count"),
                "added_operation": verification.get("added_operation"),
                "evaluator_scores": {
                    key: value.get("score") for key, value in scores.items()
                },
                "apply_calls": apply_calls,
            })
        if len(source_revisions) > 1:
            raise ArtifactAuditError("executed_cells_have_different_source_revisions")
        if all_apply_calls:
            raise ArtifactAuditError("service_apply_invocation_found")
        return {
            "artifact_sha256": artifact_sha256,
            "dispatch_id": dispatch.get("dispatch_id"),
            "agent_protocol_version": protocol_version,
            "pinned_revision": pinned,
            "model_id": dispatch.get("model_id"),
            "model_settings": settings,
            "execution_order": execution_order,
            "cohort_abort": abort_reason,
            "apply_calls": all_apply_calls,
            "cells": results,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", required=True, help="Downloaded GitHub Actions artifact ZIP")
    parser.add_argument("--output", help="Optional JSON output path; stdout is used by default")
    args = parser.parse_args()
    report = analyze_artifact(args.artifact)
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as stream:
            stream.write(rendered)
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
