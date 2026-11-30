#!/usr/bin/env python3
"""Reproduce E-007 post-proposal observations from immutable Actions ZIP artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path


def _json_member(archive: zipfile.ZipFile, basename: str) -> dict:
    matches = [name for name in archive.namelist() if name.endswith("/" + basename) or name == basename]
    if len(matches) != 1:
        raise ValueError(f"expected_one_{basename}_found_{len(matches)}")
    return json.loads(archive.read(matches[0]))


def _jsonl_member(archive: zipfile.ZipFile, basename: str) -> list[dict]:
    matches = [name for name in archive.namelist() if name.endswith("/" + basename) or name == basename]
    if len(matches) != 1:
        raise ValueError(f"expected_one_{basename}_found_{len(matches)}")
    rows = []
    for line in archive.read(matches[0]).decode("utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _log_observations(archive: zipfile.ZipFile) -> dict:
    matches = [name for name in archive.namelist() if name.endswith("/ollama-serve.log")]
    if len(matches) != 1:
        raise ValueError(f"expected_one_ollama_log_found_{len(matches)}")
    content = archive.read(matches[0]).decode("utf-8", errors="replace")
    prompts = []
    for line in content.splitlines():
        match = re.search(r"task\.n_tokens\s*=\s*(\d+)", line)
        if match:
            prompts.append(int(match.group(1)))
    progress = []
    for line in content.splitlines():
        match = re.search(
            r"prompt processing, n_tokens\s*=\s*(\d+), progress\s*=\s*([0-9.]+), t\s*=\s*([0-9.]+) s / ([0-9.]+) tokens per second",
            line,
        )
        if match:
            progress.append({
                "processed_tokens": int(match.group(1)),
                "progress_fraction": float(match.group(2)),
                "elapsed_seconds": float(match.group(3)),
                "tokens_per_second": float(match.group(4)),
            })
    generated = [int(value) for value in re.findall(r"n_gen\s*=\s*(\d+)", content)]
    statuses = [int(value) for value in re.findall(r"\[GIN\].*?\|\s*(\d{3})\s*\|", content)]
    return {
        "prompt_token_targets": prompts,
        "prompt_progress": progress,
        "max_generated_tokens_observed": max(generated) if generated else None,
        "http_statuses": statuses,
        "oom_marker_present": bool(re.search(r"out of memory|oom-kill|cuda out of memory", content, re.I)),
    }


def _proposal_integrity(calls: list[dict]) -> dict:
    base = next((
        call for call in calls
        if call["tool"] == "service.inspect" and call["ok"] is True
        and isinstance(call["arguments"], dict)
        and "service_id" in call["arguments"] and "operation" not in call["arguments"]
    ), None)
    if base is None:
        return {"available": False}
    base_result = base.get("_result") or {}
    overview = base_result.get("operations") or []
    operation_names = [item.get("name") for item in overview]
    inspected = {}
    for call in calls:
        args = call.get("arguments") or {}
        result = call.get("_result") or {}
        operation = args.get("operation")
        if call["tool"] == "service.inspect" and call["ok"] is True and operation and isinstance(result.get("operation"), dict):
            inspected[operation] = result["operation"]
    proposal_call = next((
        call for call in reversed(calls)
        if call["tool"] in {"service.propose", "service.propose_delta"} and call["ok"] is True
    ), None)
    if proposal_call is None:
        return {
            "available": True, "all_existing_operations_inspected": all(name in inspected for name in operation_names),
            "inspected_operation_count": len(inspected), "expected_operation_count": len(operation_names),
            "accepted_proposal_present": False,
        }
    proposal = proposal_call.get("arguments") or {}
    ir = proposal.get("ir") or {}
    existing = [inspected[name] for name in operation_names if name in inspected]
    operations = ir.get("operations") or []
    exact_service = ir.get("service") == base_result.get("service")
    exact_types = ir.get("types") == base_result.get("types")
    exact_existing_operations = len(existing) == len(operation_names) and operations[:len(operation_names)] == existing
    appended_one_operation = len(operations) == len(operation_names) + 1
    import hashlib
    canonical = json.dumps(proposal, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    calculated_hash = hashlib.sha256(canonical).hexdigest()
    gateway_hash = proposal_call.get("change_set_id")
    return {
        "available": True,
        "all_existing_operations_inspected": len(existing) == len(operation_names),
        "inspected_operation_count": len(existing),
        "expected_operation_count": len(operation_names),
        "service_preserved_exactly": exact_service,
        "types_preserved_exactly": exact_types,
        "existing_operation_objects_preserved_in_order": exact_existing_operations,
        "exactly_one_operation_appended": appended_one_operation,
        "proposal_ir_version": ir.get("ir_version"),
        "calculated_change_set_id": calculated_hash,
        "gateway_change_set_id": gateway_hash,
        "change_set_hash_matches_gateway": calculated_hash == gateway_hash,
        "exact_preservation_verified": exact_service and exact_types and exact_existing_operations
            and appended_one_operation and ir.get("ir_version") == 1 and len(existing) == len(operation_names),
    }


def analyze_artifact(path: str | Path) -> dict:
    path = Path(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with zipfile.ZipFile(path) as archive:
        result = _json_member(archive, "result.json")
        run = _json_member(archive, "run.json")
        trace = _jsonl_member(archive, "tool-trace.jsonl")
        provider = _jsonl_member(archive, "provider-responses.jsonl")
        log = _log_observations(archive)

    calls = []
    for event in trace:
        request = event.get("request") or {}
        response = event.get("response") or {}
        tool = request.get("tool")
        diagnostics = [item.get("code") for item in response.get("diagnostics", [])]
        change_set_id = (response.get("result") or {}).get("change_set_id")
        calls.append({
            "sequence": event.get("sequence"),
            "tool": tool,
            "arguments": request.get("arguments"),
            "ok": response.get("ok"),
            "diagnostics": diagnostics,
            "change_set_id": change_set_id,
            "_result": response.get("result"),
        })

    proposal_audit = _proposal_integrity(calls)
    accepted = [
        call["change_set_id"] for call in calls
        if call["tool"] in {"service.propose", "service.propose_delta"}
        and call["ok"] is True and call["change_set_id"]
    ]
    tools = [call["tool"] for call in calls]
    empty_inspects = [
        call for call in calls
        if call["tool"] == "service.inspect" and call["arguments"] == {}
    ]
    validation_count = tools.count("service.validate")
    plan_count = tools.count("service.plan")
    apply_count = tools.count("service.apply")
    actual = (result.get("budget") or {}).get("actual") or {}
    limits = (result.get("budget") or {}).get("limits") or {}

    if len(empty_inspects) >= 2 and sum("ARGUMENTS_REQUIRED" in call["diagnostics"] for call in calls) >= 2:
        classification = "repeated_invalid_tool_call"
    elif accepted and validation_count == 0 and actual.get("wall_seconds", 0) >= limits.get("max_total_wall_seconds", float("inf")):
        classification = "proposal_accepted_then_wall_deadline"
    elif log["max_generated_tokens_observed"] == 2048 and any(status == 500 for status in log["http_statuses"]):
        classification = "provider_http_500_at_2048_generation_boundary"
    else:
        classification = "unclassified_observation"

    return {
        "artifact": path.name,
        "artifact_sha256": digest,
        "eval_run_id": result.get("eval_run_id"),
        "run_id": run.get("run_id"),
        "source_revision": (result.get("source") or {}).get("revision"),
        "classification": classification,
        "actual_budget": actual,
        "budget_limits": limits,
        "result_failure_classes": result.get("failure_classes"),
        "tool_call_count": len(calls),
        "provider_completed_response_count": len(provider),
        "accepted_proposal_change_set_ids": accepted,
        "proposal_audit": proposal_audit,
        "validation_calls": validation_count,
        "plan_calls": plan_count,
        "apply_calls": apply_count,
        "tool_calls": calls,
        "ollama_log": log,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", action="append", required=True, metavar="ID=ZIP")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    reports = []
    for value in args.artifact:
        if "=" not in value:
            parser.error("--artifact must use ID=ZIP")
        artifact_id, path = value.split("=", 1)
        report = analyze_artifact(path)
        report["artifact_id"] = artifact_id
        reports.append(report)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"schema_version": 1, "artifacts": reports}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
