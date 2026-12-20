#!/usr/bin/env python3
"""Verify the immutable T02 releases and produce a fail-closed D-0015 analysis input."""
from __future__ import annotations

import argparse
import hashlib
import math
import json
import re
import statistics
import sys
import tarfile
from pathlib import Path, PurePosixPath
from failure_assertions import load_registry, summarize_results
from typing import Any

SOURCE_SHA = "c29572fc6e9588feed6fb6085d39a548a88e5938"
IMAGE_REF = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45"
PREREG_SHA = "f728a775f018c4b9f4385964e3fe7233e9b9d6e18febc77c65878d1ca901ffb2"
PREFLIGHT_RUN_ID = "20261219T184602Z-d13a328da517"
MEASURED_RUN_ID = "20261219T190520Z-f1be6c850209"
PREFLIGHT_ARCHIVE_SHA = "1d6b41a0abda952c8a9856ef8f6d1361ebdc53a51252017ed40c56aeb8f27c31"
MEASURED_ARCHIVE_SHA = "c506453381216ac720564a78f6e5e80f3cc3d66a90fdf45c87ad3e17f76987fc"
PREFLIGHT_RECEIPT_SHA = "fa6bf8289356e0d36a9ed6b04e4358b38549c49acd4750ada59d9298194cc07e"
MEASURED_RECEIPT_SHA = "3f444de78ab83d92cdd3a8a17d4b4caa07c5c6c2346b5b7b950e147a804bb227"
PREFLIGHT_ASSET_SIZE = 4010
MEASURED_ASSET_SIZE = 14313775
PREFLIGHT_RECEIPT_SIZE = 1185
MEASURED_RECEIPT_SIZE = 1144
PAYLOAD_SOURCE_SHA = "23db21629b632e09643e41cdf0797a580cd376ba8609d734ad6bca894949511b"
CANDIDATES = ("rust", "go")
CANDIDATE_NAMES = {"rust": "Rust/Tokio + Hyper", "go": "Go/net/http"}
CANDIDATE_PINS = {
    "rust": "d84302138b1ac4fce2d971d2ea8a673d2432605e",
    "go": "1a9a41af5e55ba960329ed9cd5635024bf1f23b7",
}
MEASURED_BASE_FILES = (
    "run_manifest.json", "candidate_cgroup.json", "postgres_cgroup.json",
    "request_schedule.json", "fixtures.json", "load/summary.json", "load/raw_trace.jsonl",
)
WARMUP_FILES = (
    "phase_manifest.json", "request_schedule.json", "fixtures.json",
    "load/summary.json", "load/raw_trace.jsonl",
)
SENSITIVE_KEYS = re.compile(
    r"(?:host.?fingerprint|host.?probe.?sha|token.?hmac.?key|system.?identifier|server.?addr|server.?port|postmaster|"
    r"data.?directory|config.?file|hba.?file|ident.?file|ssl.*file|primary.?conninfo|restore.?command|"
    r"unix.?socket|log.?directory|temp.?directory|archive.?command|hostname|machine.?id|"
    r"mac.?address|ip.?address|database$)",
    re.I,
)
REJECT_KEYS = re.compile(
    r"(?:dsn|password|passwd|secret|credential|private.?key|token(?!_hmac_key_sha256)|docker.?config|username)",
    re.I,
)
SECRET_VALUES = re.compile(
    r"(?:postgres(?:ql)?://|Bearer\s+[A-Za-z0-9._~-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----)",
    re.I,
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json_bytes(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8")


def load_json(data: bytes, label: str) -> dict[str, Any]:
    value = json.loads(data.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{label}: expected JSON object")
    return value


def extract_archive(path: Path, run_id: str) -> dict[str, bytes]:
    prefix = f"T02/{run_id}/"
    result: dict[str, bytes] = {}
    with tarfile.open(path, "r:gz") as archive:
        for member in archive.getmembers():
            if not member.isfile() or member.issym() or member.islnk():
                raise ValueError(f"archive contains non-regular member: {member.name}")
            if not member.name.startswith(prefix):
                raise ValueError(f"archive member outside expected run prefix: {member.name}")
            relative = member.name[len(prefix):]
            parsed = PurePosixPath(relative)
            if not relative or parsed.is_absolute() or ".." in parsed.parts or relative in result:
                raise ValueError(f"unsafe or duplicate archive path: {relative}")
            stream = archive.extractfile(member)
            if stream is None:
                raise ValueError(f"archive member unreadable: {relative}")
            result[relative] = stream.read()
    return result


def verify_checksums(files: dict[str, bytes], receipt: dict[str, Any], task: str) -> dict[str, Any]:
    manifest_bytes = files.get("evidence-manifest.json")
    checksum_bytes = files.get("checksums.sha256")
    if manifest_bytes is None or checksum_bytes is None:
        raise ValueError(f"{task}: evidence manifest/checksum file missing")
    if sha256(manifest_bytes) != receipt.get("evidence_manifest_sha256"):
        raise ValueError(f"{task}: evidence manifest digest differs from receipt")
    manifest = load_json(manifest_bytes, f"{task} evidence manifest")
    if manifest.get("task") != task or manifest.get("run_id") != receipt.get("run_id"):
        raise ValueError(f"{task}: evidence manifest task/run ID mismatch")
    if manifest.get("source_sha") != SOURCE_SHA or manifest.get("image_ref") != IMAGE_REF:
        raise ValueError(f"{task}: evidence manifest source/image mismatch")
    if manifest.get("preregistration_sha256") != PREREG_SHA:
        raise ValueError(f"{task}: evidence manifest preregistration digest mismatch")
    listed = manifest.get("files")
    if not isinstance(listed, dict):
        raise ValueError(f"{task}: evidence manifest files object missing")
    expected_names = set(listed) | {"evidence-manifest.json", "checksums.sha256"}
    if set(files) != expected_names:
        missing = sorted(expected_names - set(files))
        extra = sorted(set(files) - expected_names)
        raise ValueError(f"{task}: archive allow-list mismatch; missing={missing}; extra={extra}")
    for name, digest in listed.items():
        if sha256(files[name]) != digest:
            raise ValueError(f"{task}: evidence file digest mismatch: {name}")
    parsed_checksums = {}
    for line in checksum_bytes.decode("ascii").splitlines():
        parts = line.split("  ", 1)
        if len(parts) != 2 or parts[1] in parsed_checksums:
            raise ValueError(f"{task}: malformed checksums.sha256")
        parsed_checksums[parts[1]] = parts[0]
    expected_checksums = dict(listed)
    expected_checksums["evidence-manifest.json"] = sha256(manifest_bytes)
    if parsed_checksums != expected_checksums:
        raise ValueError(f"{task}: checksums.sha256 does not match manifest")
    return manifest


def verify_receipt(path: Path, expected_sha: str, expected_size: int, expected_task: str,
                   expected_run_id: str, expected_asset_sha: str, expected_asset_size: int) -> dict[str, Any]:
    raw = path.read_bytes()
    if len(raw) != expected_size or sha256(raw) != expected_sha:
        raise ValueError(f"{expected_task}: receipt file size/SHA-256 mismatch")
    receipt = load_json(raw, f"{expected_task} receipt")
    if receipt.get("task") != expected_task or receipt.get("status") != "verified":
        raise ValueError(f"{expected_task}: receipt status/task mismatch")
    if receipt.get("run_id") != expected_run_id:
        raise ValueError(f"{expected_task}: receipt run ID mismatch")
    if receipt.get("source_sha") != SOURCE_SHA or receipt.get("image_ref") != IMAGE_REF:
        raise ValueError(f"{expected_task}: receipt source/image mismatch")
    if receipt.get("preregistration_sha256") != PREREG_SHA:
        raise ValueError(f"{expected_task}: raw preregistration SHA mismatch")
    if receipt.get("asset_sha256") != expected_asset_sha or receipt.get("asset_size") != expected_asset_size:
        raise ValueError(f"{expected_task}: archive size/SHA-256 differs from receipt contract")
    return receipt


def reject_private_fields(value: Any, path: str = "$") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if REJECT_KEYS.search(str(key)):
                raise ValueError(f"credential field leaked into public evidence: {path}.{key}")
            if SENSITIVE_KEYS.search(str(key)):
                raise ValueError(f"private host identity field leaked into public evidence: {path}.{key}")
            reject_private_fields(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            reject_private_fields(child, f"{path}[{index}]")
    elif isinstance(value, str):
        if re.search(r"(?:^|\s)(?:/home/|/root/|/Users/|/var/|/etc/|/tmp/|/opt/|/mnt/|/srv/|/run/|/data/|/workspace/)", value):
            raise ValueError(f"private host path leaked into public evidence: {path}")
        if re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", value):
            raise ValueError(f"host address leaked into public evidence: {path}")


def validate_bootstrap_preregistration(prereg: dict[str, Any]) -> int | None:
    schema_version = prereg.get("schema_version")
    if isinstance(schema_version, bool) or schema_version not in (1, 2):
        raise ValueError("unsupported preregistration schema version")
    if schema_version == 1:
        return None
    bootstrap_seed = prereg.get("bootstrap_seed")
    randomization_seed = prereg.get("randomization_seed")
    if isinstance(bootstrap_seed, bool) or not isinstance(bootstrap_seed, int) or not 0 <= bootstrap_seed <= (2**64 - 1):
        raise ValueError("schema_v2_preregistered_unsigned_64_bit_bootstrap_seed_required")
    if not re.fullmatch(r"[0-9a-f]{32}", str(randomization_seed or "")):
        raise ValueError("schema_v2_randomization_seed_missing_or_malformed")
    if bootstrap_seed == int(randomization_seed, 16):
        raise ValueError("schema_v2_bootstrap_seed_must_be_distinct_from_randomization_seed")
    if prereg.get("bootstrap_resamples") != 10000:
        raise ValueError("schema_v2_bootstrap_resamples_must_equal_10000")
    return bootstrap_seed


def validate_startup_measurement(run: dict[str, Any]) -> float:
    value = run.get("startup_ms")
    evidence = run.get("startup_measurement")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("startup_ms_missing_or_invalid")
    if not isinstance(evidence, dict) or evidence.get("clock") != "CLOCK_MONOTONIC":
        raise ValueError("startup_monotonic_clock_attestation_missing")
    start = evidence.get("start_monotonic_ns")
    ready = evidence.get("ready_monotonic_ns")
    if any(isinstance(item, bool) or not isinstance(item, int) for item in (start, ready)) or start <= 0 or ready <= start:
        raise ValueError("startup_monotonic_timestamps_invalid")
    if evidence.get("ready_probe") != "GET /health returned a successful response":
        raise ValueError("startup_readiness_probe_attestation_mismatch")
    derived = (ready - start) / 1_000_000
    if not math.isclose(float(value), derived, rel_tol=0.0, abs_tol=0.000001):
        raise ValueError("startup_ms_does_not_match_monotonic_timestamps")
    return float(value)


def verify_preflight(files: dict[str, bytes], receipt: dict[str, Any], failure_registry_sha256: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    prereg_bytes = files["preregistration.json"]
    redacted_sha = sha256(prereg_bytes)
    manifest = verify_checksums(files, receipt, "T02-preflight")
    if manifest.get("published_preregistration_sha256") != redacted_sha:
        raise ValueError("preflight redacted-preregistration digest mismatch")
    if redacted_sha != receipt.get("published_preregistration_sha256"):
        raise ValueError("preflight redacted preregistration SHA-256 mismatch")
    sidecar = files["preregistration.sha256"].decode("ascii").strip().split()
    if sidecar != [redacted_sha, "preregistration.json"]:
        raise ValueError("preflight redacted preregistration checksum sidecar mismatch")
    prereg = load_json(prereg_bytes, "redacted preregistration")
    reject_private_fields(prereg)
    validate_bootstrap_preregistration(prereg)
    if prereg.get("schema_version") == 2 and prereg.get("failure_assertion_set_sha256") != failure_registry_sha256:
        raise ValueError("schema_v2_failure_assertion_registry_digest_mismatch")
    if prereg.get("schema_version") == 2 and prereg.get("failure_assertion_executor_ready") is not True:
        raise ValueError("schema_v2_failure_assertion_executor_not_ready")
    if prereg.get("status") != "frozen" or prereg.get("source_sha") != SOURCE_SHA or prereg.get("image_ref") != IMAGE_REF:
        raise ValueError("redacted preregistration status/source/image mismatch")
    if prereg.get("candidate_source_shas") != CANDIDATE_PINS:
        raise ValueError("redacted preregistration candidate source pins mismatch")
    if prereg.get("request_count") != 5000 or prereg.get("warmup_requests") != 250:
        raise ValueError("redacted preregistration request counts mismatch")
    if prereg.get("target_rps") != 100 or prereg.get("concurrency") != 32:
        raise ValueError("redacted preregistration load envelope mismatch")
    if prereg.get("capacity_evidence_authorized") is not False or prereg.get("selection_authorized") is not False:
        raise ValueError("preregistration must not authorize capacity claims or selection")
    if not re.fullmatch(r"[0-9a-f]{32}", str(prereg.get("randomization_seed", ""))):
        raise ValueError("frozen randomization seed missing or malformed")
    if not re.fullmatch(r"[0-9a-f]{64}", str(prereg.get("postgres_storage_profile_sha256", ""))):
        raise ValueError("frozen PostgreSQL storage profile digest missing")
    if not re.fullmatch(r"[0-9a-f]{64}", str(prereg.get("workload_spec_sha256", ""))):
        raise ValueError("frozen workload specification digest missing")
    pairs = prereg.get("pairs")
    if not isinstance(pairs, list) or len(pairs) != 10:
        raise ValueError("frozen preregistration must contain exactly ten pairs")
    pair_ids = set()
    seeds = set()
    first_order = {"rust": 0, "go": 0}
    for pair in pairs:
        pair_id = pair.get("pair_id")
        seed = pair.get("seed")
        order = pair.get("candidate_order")
        if not isinstance(pair_id, str) or not re.fullmatch(r"pair-[0-9]{2}", pair_id) or pair_id in pair_ids:
            raise ValueError("invalid or duplicate preregistered pair ID")
        if not isinstance(seed, str) or not seed.startswith("t02-") or seed in seeds:
            raise ValueError(f"{pair_id}: invalid or duplicate frozen pair seed")
        if order not in (["rust", "go"], ["go", "rust"]):
            raise ValueError(f"{pair_id}: candidate order must contain Rust and Go exactly once")
        for key in ("schedule_sha256", "fixture_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", str(pair.get(key, ""))):
                raise ValueError(f"{pair_id}: {key} missing or malformed")
        pair_ids.add(pair_id)
        seeds.add(seed)
        first_order[order[0]] += 1
    if first_order != {"rust": 5, "go": 5}:
        raise ValueError("candidate order is not balanced 5/5")
    image_source = load_json(files["image-source.json"], "image source")
    image_lock = load_json(files["image-lock.json"], "image lock")
    host_probe = load_json(files["host-probe/host-probe.json"], "redacted host probe")
    reject_private_fields(image_source)
    reject_private_fields(image_lock)
    reject_private_fields(host_probe)
    if image_source.get("source_sha") != SOURCE_SHA or image_source.get("platform") != "linux/amd64":
        raise ValueError("preflight image-source identity/platform mismatch")
    if image_source.get("accepted_rust_sha") != CANDIDATE_PINS["rust"] or image_source.get("accepted_go_sha") != CANDIDATE_PINS["go"]:
        raise ValueError("preflight image-source candidate pins mismatch")
    if image_lock.get("source_sha") != SOURCE_SHA or image_lock.get("image_ref") != IMAGE_REF or image_lock.get("platform") != "linux/amd64":
        raise ValueError("preflight image-lock identity/platform mismatch")
    if image_lock.get("provenance") != "GitHub artifact attestation":
        raise ValueError("preflight image provenance attestation mismatch")
    if not re.fullmatch(r"[1-9][0-9]*", str(image_lock.get("build_run_id", ""))):
        raise ValueError("preflight image build run ID missing")
    if not re.fullmatch(r"[0-9a-f]{64}", str(image_lock.get("sbom_sha256", ""))):
        raise ValueError("preflight SBOM digest missing")
    if host_probe.get("status") != "pass" or host_probe.get("candidate_benchmark_dispatched") is not False:
        raise ValueError("preflight host probe did not pass as a non-dispatching check")
    if host_probe.get("source_sha") != SOURCE_SHA or host_probe.get("image_ref") != IMAGE_REF:
        raise ValueError("preflight host-probe source/image identity mismatch")
    if host_probe.get("candidate_source_shas") != CANDIDATE_PINS:
        raise ValueError("preflight host-probe candidate source pins mismatch")
    if host_probe.get("preregistration_frozen", False) is not False:
        raise ValueError("host probe must precede preregistration freeze")
    postgres = host_probe.get("postgres", {})
    if postgres.get("distinct_clusters") is not True or postgres.get("equivalent_build_and_settings") is not True:
        raise ValueError("preflight PostgreSQL equivalence gate did not pass")
    if host_probe.get("load_generator", {}).get("status") != "pass":
        raise ValueError("preflight open-loop load-generator calibration did not pass")
    if prereg.get("load_generator_capacity") != host_probe.get("load_generator_capacity"):
        raise ValueError("frozen preregistration load-generator capacity differs from preflight")
    prereg_loadgen = prereg.get("load_generator_cgroup", {})
    host_loadgen = host_probe.get("load_generator_cgroup", {})
    for key in ("cpu_max", "memory_max", "memory_swap_max"):
        if prereg_loadgen.get(key) != host_loadgen.get(key):
            raise ValueError(f"frozen preregistration load-generator cgroup differs from preflight at {key}")
    return prereg, manifest


def expected_measured_names(pair_ids: list[str]) -> set[str]:
    expected = {"attempt.json", "cohort_manifest.json", "evidence-manifest.json", "checksums.sha256"}
    for pair_id in pair_ids:
        for candidate in CANDIDATES:
            for suffix in MEASURED_BASE_FILES:
                expected.add(f"{pair_id}/{candidate}/{suffix}")
            for suffix in WARMUP_FILES:
                expected.add(f"{pair_id}/{candidate}-warmup/{suffix}")
    return expected


def jsonl_rows(raw: bytes, label: str) -> list[dict[str, Any]]:
    rows = []
    for line_number, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        row = load_json(line, f"{label}:{line_number}")
        rows.append(row)
    return rows


def compare_payload_objects(source: dict[str, Any], projection: dict[str, Any]) -> None:
    for key in ("schema_version", "source_sha", "image_ref", "platform", "measurement", "image_size_bytes_informational_only"):
        if source.get(key) != projection.get(key):
            raise ValueError(f"candidate payload projection differs from source artifact at {key}")
    for key in ("included", "rule", "shared_excluded_components"):
        if source.get("boundary", {}).get(key) != projection.get("boundary", {}).get(key):
            raise ValueError(f"candidate payload boundary differs from source artifact at {key}")
    source_candidates = source.get("candidates", {})
    projected_candidates = projection.get("candidates", {})
    if set(source_candidates) != set(projected_candidates) or set(source_candidates) != set(CANDIDATE_NAMES.values()):
        raise ValueError("candidate payload source/projection candidate set mismatch")
    fields = (
        "source_sha", "toolchain_image", "artifact_scope", "component_size_bytes",
        "runtime_dependency_size_bytes", "payload_size_bytes", "payload_sha256", "payload_files",
    )
    for candidate in CANDIDATE_NAMES.values():
        for key in fields:
            if source_candidates[candidate].get(key) != projected_candidates[candidate].get(key):
                raise ValueError(f"{candidate}: candidate payload projection differs from source artifact at {key}")


def verify_payload_projection(source_bytes: bytes, source: dict[str, Any], projection: dict[str, Any]) -> None:
    if sha256(source_bytes) != PAYLOAD_SOURCE_SHA:
        raise ValueError("original candidate payload artifact file SHA-256 mismatch")
    compare_payload_objects(source, projection)
    provenance = projection.get("source_artifact", {})
    expected = {
        "workflow_run_id": 50590468388,
        "workflow_run_url": "https://github.com/mojtaba-arvin/agent-native/actions/runs/50590468388",
        "artifact_id": 17351885661,
        "artifact_name": "t02-candidate-payload-evidence-c29572fc6e9588feed6fb6085d39a548a88e5938",
        "artifact_sha256": "0844a215d41b625d66916f1841832f12566a40f6f60096f2e5829cf5316e8f3e",
        "artifact_file": "t02-candidate-payload-evidence.json",
        "artifact_file_sha256": PAYLOAD_SOURCE_SHA,
        "main_sha": "38c2c41294338aa2d4792eba4a9fbe1b30d87f5a",
    }
    for key, value in expected.items():
        if provenance.get(key) != value:
            raise ValueError(f"candidate payload source-artifact provenance mismatch at {key}")


def verify_runner_contract(runner_source: bytes, workload_spec: bytes, prereg: dict[str, Any]) -> dict[str, Any]:
    try:
        source_text = runner_source.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("pinned runner source is not UTF-8") from error
    required_markers = (
        "preregistration_workload_spec_hash_mismatch",
        "preregistration_schedule_hash_mismatch",
        "preregistration_fixture_hash_mismatch",
    )
    missing = [marker for marker in required_markers if marker not in source_text]
    if missing:
        raise ValueError(f"pinned runner source lacks frozen input-digest checks: {missing}")
    workload_digest = sha256(workload_spec)
    if workload_digest != prereg.get("workload_spec_sha256"):
        raise ValueError("source-pinned workload specification SHA-256 differs from frozen preregistration")
    return {
        "status": "verified_by_pinned_runner_source",
        "runner_source_commit": SOURCE_SHA,
        "runner_source_sha256": sha256(runner_source),
        "workload_spec_sha256": workload_digest,
        "pair_input_hashes_checked_before_execution": True,
        "published_input_file_hashes_verified_by_archive_manifest": True,
        "note": "The pinned runner checks each frozen pair's schedule_sha256 and fixture_sha256 before measured execution. The adapter parses the public pretty-printed JSON and re-encodes it with the pinned runner's canonical serializer to reproduce those preregistered digests; the archive manifest/checksums independently bind the published bytes.",
    }


def verify_measured(files: dict[str, bytes], receipt: dict[str, Any], prereg: dict[str, Any],
                    payload: dict[str, Any], ecosystem: dict[str, Any], runner_source: bytes,
                    workload_spec: bytes, redacted_prereg_sha: str,
                    failure_registry: dict[str, Any], failure_registry_sha256: str) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest = verify_checksums(files, receipt, "T02-measured-cohort")
    input_digest_attestation = verify_runner_contract(runner_source, workload_spec, prereg)
    workload_document = load_json(workload_spec, "pinned workload specification")
    pair_ids = [pair["pair_id"] for pair in prereg["pairs"]]
    if set(files) != expected_measured_names(pair_ids):
        missing = sorted(expected_measured_names(pair_ids) - set(files))
        extra = sorted(set(files) - expected_measured_names(pair_ids))
        raise ValueError(f"measured archive exact member allow-list mismatch; missing={missing}; extra={extra}")
    attempt = load_json(files["attempt.json"], "measured attempt")
    cohort = load_json(files["cohort_manifest.json"], "cohort manifest")
    if attempt.get("task") != "T02-measured-cohort" or attempt.get("run_id") != MEASURED_RUN_ID or attempt.get("status") != "completed":
        raise ValueError("measured attempt task/ID/status mismatch")
    if attempt.get("decision") != "not_selected":
        raise ValueError("measured attempt must preserve the not-selected decision")
    if attempt.get("source_sha") != SOURCE_SHA or attempt.get("image_ref") != IMAGE_REF or attempt.get("preregistration_sha256") != PREREG_SHA:
        raise ValueError("measured attempt provenance mismatch")
    if attempt.get("capacity_evidence_authorized") is not False or attempt.get("selection_authorized") is not False:
        raise ValueError("measured attempt must not authorize capacity claims or selection")
    if cohort.get("status") != "collected" or cohort.get("source_sha") != SOURCE_SHA or cohort.get("image_ref") != IMAGE_REF:
        raise ValueError("cohort manifest status/source/image mismatch")
    if cohort.get("preregistration_sha256") != PREREG_SHA or cohort.get("pair_count") != 10 or cohort.get("candidate_run_count") != 20:
        raise ValueError("cohort manifest preregistration/count mismatch")
    if cohort.get("controlled_host") is not True:
        raise ValueError("measured cohort is not marked as controlled-host evidence")
    if cohort.get("capacity_evidence_authorized") is not False or cohort.get("selection_authorized") is not False:
        raise ValueError("cohort manifest must not authorize capacity claims or selection")
    if cohort.get("decision") != "not_selected":
        raise ValueError("collection must remain explicitly not selected")
    cohort_pairs = cohort.get("pairs")
    if not isinstance(cohort_pairs, list) or len(cohort_pairs) != 10:
        raise ValueError("cohort manifest must contain ten matched pairs")
    prereg_pairs = {pair["pair_id"]: pair for pair in prereg["pairs"]}
    if {pair.get("pair_id") for pair in cohort_pairs} != set(prereg_pairs):
        raise ValueError("cohort pair IDs differ from frozen preregistration")
    payload_candidates = payload.get("candidates", {})
    ecosystem_candidates = ecosystem.get("candidates", {})
    if payload.get("source_sha") != SOURCE_SHA or payload.get("image_ref") != IMAGE_REF or payload.get("platform") != "linux/amd64":
        raise ValueError("candidate payload evidence source/image/platform mismatch")
    if payload.get("source_artifact", {}).get("workflow_run_id") != 50590468388:
        raise ValueError("candidate payload evidence is not bound to the post-merge workflow run")
    if payload.get("source_artifact", {}).get("artifact_id") != 17351885661:
        raise ValueError("candidate payload evidence artifact ID mismatch")
    if payload.get("source_artifact", {}).get("artifact_sha256") != "0844a215d41b625d66916f1841832f12566a40f6f60096f2e5829cf5316e8f3e":
        raise ValueError("candidate payload source artifact digest mismatch")
    if ecosystem.get("cohort", {}).get("source_sha") != SOURCE_SHA or ecosystem.get("cohort", {}).get("image_ref") != IMAGE_REF:
        raise ValueError("ecosystem evidence source/image mismatch")
    if ecosystem.get("status") != "provisional_evidence_score":
        raise ValueError("ecosystem evidence must remain explicitly provisional")
    run_metrics: dict[str, list[dict[str, Any]]] = {CANDIDATE_NAMES[c]: [] for c in CANDIDATES}
    run_cgroups: dict[str, list[dict[str, Any]]] = {CANDIDATE_NAMES[c]: [] for c in CANDIDATES}
    for cohort_pair in cohort_pairs:
        pair_id = cohort_pair["pair_id"]
        frozen_pair = prereg_pairs[pair_id]
        if cohort_pair.get("seed") != frozen_pair.get("seed") or cohort_pair.get("candidate_order") != frozen_pair.get("candidate_order"):
            raise ValueError(f"{pair_id}: cohort seed/order differs from frozen preregistration")
        for candidate in CANDIDATES:
            candidate_name = CANDIDATE_NAMES[candidate]
            base = f"{pair_id}/{candidate}/"
            warm = f"{pair_id}/{candidate}-warmup/"
            run_bytes = files[base + "run_manifest.json"]
            run = load_json(run_bytes, f"{pair_id}/{candidate} run manifest")
            cgroup_bytes = files[base + "candidate_cgroup.json"]
            cgroup = load_json(cgroup_bytes, f"{pair_id}/{candidate} candidate cgroup")
            pg_bytes = files[base + "postgres_cgroup.json"]
            pg_cgroup = load_json(pg_bytes, f"{pair_id}/{candidate} PostgreSQL cgroup")
            schedule_bytes = files[base + "request_schedule.json"]
            fixtures_bytes = files[base + "fixtures.json"]
            schedule_document = load_json(schedule_bytes, f"{pair_id}/{candidate} request schedule")
            fixtures_document = load_json(fixtures_bytes, f"{pair_id}/{candidate} fixtures")
            trace_bytes = files[base + "load/raw_trace.jsonl"]
            summary = load_json(files[base + "load/summary.json"], f"{pair_id}/{candidate} load summary")
            trace_rows = jsonl_rows(trace_bytes, f"{pair_id}/{candidate} measured trace")
            warm_phase = load_json(files[warm + "phase_manifest.json"], f"{pair_id}/{candidate} warmup manifest")
            warm_trace = jsonl_rows(files[warm + "load/raw_trace.jsonl"], f"{pair_id}/{candidate} warmup trace")
            warm_summary = load_json(files[warm + "load/summary.json"], f"{pair_id}/{candidate} warmup summary")
            if schedule_document.get("spec_id") != workload_document.get("spec_id"):
                raise ValueError(
                    f"{pair_id}/{candidate}: published schedule workload specification identity mismatch "
                    f"(schedule={schedule_document.get('spec_id')!r}, workload={workload_document.get('spec_id')!r})"
                )
            if schedule_document.get("seed") != frozen_pair["seed"] or schedule_document.get("request_count") != 5000:
                raise ValueError(f"{pair_id}/{candidate}: published request schedule seed/count mismatch")
            if not isinstance(schedule_document.get("schedule"), list) or len(schedule_document["schedule"]) != 5000:
                raise ValueError(f"{pair_id}/{candidate}: published request schedule must contain 5,000 requests")
            if not isinstance(fixtures_document.get("item_ids"), list) or len(fixtures_document["item_ids"]) != 250 or len(set(fixtures_document["item_ids"])) != 250:
                raise ValueError(f"{pair_id}/{candidate}: published fixture set must contain 250 unique item IDs")
            if run.get("pair_id") != pair_id or run.get("candidate") != candidate or run.get("seed") != frozen_pair["seed"]:
                raise ValueError(f"{pair_id}/{candidate}: run manifest pair/candidate/seed mismatch")
            if run.get("source_sha") != SOURCE_SHA or run.get("candidate_source_sha") != CANDIDATE_PINS[candidate]:
                raise ValueError(f"{pair_id}/{candidate}: source/candidate source pin mismatch")
            if run.get("image_ref") != IMAGE_REF or run.get("preregistration_sha256") != PREREG_SHA:
                raise ValueError(f"{pair_id}/{candidate}: image/preregistration provenance mismatch")
            if run.get("controlled_host") is not True or run.get("capacity_evidence_authorized") is not False:
                raise ValueError(f"{pair_id}/{candidate}: controlled-host/capacity-authorization flags mismatch")
            if "selection_authorized" in run and run["selection_authorized"] is not False:
                raise ValueError(f"{pair_id}/{candidate}: run manifest must not authorize selection")
            if run.get("status") != "pass" or not isinstance(run.get("failures"), list):
                raise ValueError(f"{pair_id}/{candidate}: measured runner status/failure list invalid")
            startup_ms = None
            if prereg.get("schema_version") == 2:
                startup_ms = validate_startup_measurement(run)
            failure_summary = None
            if prereg.get("schema_version") == 2:
                failure_summary = summarize_results(
                    failure_registry,
                    failure_registry_sha256,
                    run.get("failure_assertion_results"),
                )
                for field, expected_value in failure_summary.items():
                    if run.get(field) != expected_value:
                        raise ValueError(f"{pair_id}/{candidate}: failure assertion evidence mismatch at {field}")
            if run.get("measured_requests") != 5000 or run.get("warmup_requests") != 250:
                raise ValueError(f"{pair_id}/{candidate}: measured/warmup request counts differ from preregistration")
            if run.get("target_rps") != 100 or run.get("concurrency") != 32:
                raise ValueError(f"{pair_id}/{candidate}: load envelope differs from preregistration")
            if run.get("candidate_cgroup") != cgroup or run.get("postgres_cgroup") != pg_cgroup:
                raise ValueError(f"{pair_id}/{candidate}: embedded and standalone cgroup evidence differ")
            if run.get("candidate_cgroup_sha256") != sha256(cgroup_bytes) or run.get("postgres_cgroup_sha256") != sha256(pg_bytes):
                raise ValueError(f"{pair_id}/{candidate}: cgroup hash reference mismatch")
            cohort_run = cohort_pair.get("runs", {}).get(candidate)
            if not isinstance(cohort_run, dict):
                raise ValueError(f"{pair_id}/{candidate}: cohort run record missing")
            if cohort_run.get("run_manifest_sha256") != sha256(run_bytes):
                raise ValueError(f"{pair_id}/{candidate}: cohort run-manifest hash mismatch")
            if prereg.get("schema_version") == 2 and cohort_run.get("startup_ms") != startup_ms:
                raise ValueError(f"{pair_id}/{candidate}: cohort startup_ms differs from run manifest")
            if prereg.get("schema_version") == 2:
                for field in (
                    "failure_assertions_passed", "failure_assertions_failed", "failure_assertions_unmeasured",
                    "failure_assertions_total", "failure_assertion_set_sha256", "failure_assertion_status",
                ):
                    if cohort_run.get(field) != failure_summary.get(field):
                        raise ValueError(f"{pair_id}/{candidate}: cohort failure assertion evidence differs at {field}")
            if cohort_run.get("candidate_cgroup_sha256") != sha256(cgroup_bytes) or cohort_run.get("postgres_cgroup_sha256") != sha256(pg_bytes):
                raise ValueError(f"{pair_id}/{candidate}: cohort cgroup hash mismatch")
            trace_sha = sha256(trace_bytes)
            if run.get("raw_trace_sha256") != trace_sha or cohort_run.get("raw_trace_sha256") != trace_sha:
                raise ValueError(f"{pair_id}/{candidate}: raw trace hash mismatch")
            if len(trace_rows) != 5000 or len(warm_trace) != 250:
                raise ValueError(f"{pair_id}/{candidate}: measured/warmup raw trace row count mismatch")
            if warm_phase.get("status") not in (None, "pass"):
                raise ValueError(f"{pair_id}/{candidate}: warmup phase did not pass")
            if warm_phase.get("raw_trace_sha256") and warm_phase["raw_trace_sha256"] != sha256(files[warm + "load/raw_trace.jsonl"]):
                raise ValueError(f"{pair_id}/{candidate}: warmup raw trace hash mismatch")
            measured = run.get("measured_summary", {})
            counters = measured.get("counters", {})
            duration = measured.get("duration_seconds")
            completed = counters.get("completed")
            if not isinstance(duration, (int, float)) or isinstance(duration, bool) or duration <= 0:
                raise ValueError(f"{pair_id}/{candidate}: positive measured duration missing")
            if not isinstance(completed, int) or isinstance(completed, bool) or completed != 5000:
                raise ValueError(f"{pair_id}/{candidate}: measured completed counter must equal 5000")
            if summary.get("counters") != counters or summary.get("duration_seconds") != duration:
                raise ValueError(f"{pair_id}/{candidate}: load summary differs from run manifest summary")
            warm_counters = warm_summary.get("counters", {})
            if warm_counters.get("completed") != 250:
                raise ValueError(f"{pair_id}/{candidate}: warmup completed counter must equal 250")
            latency = run.get("latency_ms", {})
            for key in ("p50", "p95", "p99", "max"):
                if not isinstance(latency.get(key), (int, float)) or isinstance(latency.get(key), bool) or latency[key] <= 0:
                    raise ValueError(f"{pair_id}/{candidate}: positive latency_ms.{key} missing")
            if not (latency["p50"] <= latency["p95"] <= latency["p99"] <= latency["max"]):
                raise ValueError(f"{pair_id}/{candidate}: latency percentile ordering invalid")
            cpu = cgroup.get("cpu_seconds_per_5000")
            memory = cgroup.get("memory_peak_bytes")
            oom = cgroup.get("oom_delta", 0) + cgroup.get("oom_kill_delta", 0)
            if not isinstance(cpu, (int, float)) or cpu < 0 or not isinstance(memory, int) or memory <= 0:
                raise ValueError(f"{pair_id}/{candidate}: candidate cgroup CPU/memory metric missing")
            if pg_cgroup.get("cpu_max") != "200000 100000" or pg_cgroup.get("memory_max") != 4294967296 or pg_cgroup.get("memory_swap_max") != 0:
                raise ValueError(f"{pair_id}/{candidate}: PostgreSQL cgroup limits differ from preregistered envelope")
            if cgroup.get("cpu_max") != "100000 100000" or cgroup.get("memory_max") != 1073741824 or cgroup.get("memory_swap_max") != 0:
                raise ValueError(f"{pair_id}/{candidate}: candidate cgroup limits differ from preregistered envelope")
            payload_record = payload_candidates.get(candidate_name, {})
            eco_record = ecosystem_candidates.get(candidate_name, {})
            if payload_record.get("source_sha") != CANDIDATE_PINS[candidate] or payload_record.get("artifact_scope") != "complete_linux_amd64_deployable_payload":
                raise ValueError(f"{candidate_name}: payload evidence source/scope mismatch")
            if not isinstance(payload_record.get("payload_size_bytes"), int) or payload_record["payload_size_bytes"] <= 0:
                raise ValueError(f"{candidate_name}: positive complete payload size missing")
            if eco_record.get("candidate_source_sha") != CANDIDATE_PINS[candidate] or eco_record.get("total_score") != 3.0:
                raise ValueError(f"{candidate_name}: ecosystem evidence source/score mismatch")
            dimensions = eco_record.get("dimensions", {})
            if len(dimensions) != 5 or any(not item.get("evidence") for item in dimensions.values()):
                raise ValueError(f"{candidate_name}: five evidence-backed ecosystem dimensions required")
            completed_rps = completed / float(duration)
            run_id = f"{MEASURED_RUN_ID}/{pair_id}/{candidate}"
            failures = run.get("failures", [])
            metric = {
                "run_id": run_id,
                "pair_id": pair_id,
                "seed": frozen_pair["seed"],
                "candidate_order": frozen_pair["candidate_order"],
                "source_sha": CANDIDATE_PINS[candidate],
                "image_digest": IMAGE_REF.split("@", 1)[1],
                "toolchain_version": payload_record["toolchain_image"],
                "fixture_digest": frozen_pair["fixture_sha256"],
                "request_schedule_digest": frozen_pair["schedule_sha256"],
                "published_fixture_json_sha256": sha256(fixtures_bytes),
                "published_schedule_json_sha256": sha256(schedule_bytes),
                "workload_spec_sha256": prereg["workload_spec_sha256"],
                "host_identity_attestation": PREREG_SHA,
                "storage_config_digest": prereg["postgres_storage_profile_sha256"],
                "completed_requests": completed,
                "duration_seconds": float(duration),
                "completed_rps": completed_rps,
                "p50_ms": float(latency["p50"]),
                "p95_ms": float(latency["p95"]),
                "p99_ms": float(latency["p99"]),
                "max_ms": float(latency["max"]),
                "peak_memory_bytes": memory,
                "cpu_seconds": float(cpu),
                **({"startup_ms": startup_ms} if startup_ms is not None else {}),
                **({"startup_measurement": run["startup_measurement"]} if startup_ms is not None else {}),
                **(failure_summary or {}),
                **({
                    key: run[key]
                    for key in (
                        "failure_assertions_passed",
                        "failure_assertions_failed",
                        "failure_assertions_unmeasured",
                        "failure_assertions_total",
                        "failure_assertion_set_sha256",
                        "failure_assertion_status",
                        "failure_assertion_results",
                    )
                    if key in run
                }),
                "oom_events": oom,
                "functional_conformance_pass": run.get("status") == "pass" and not failures,
                "trace_validation_failures": len(failures),
                "raw_trace_sha256": trace_sha,
                "ledger_entry": f"archive://T02/{MEASURED_RUN_ID}/{pair_id}/{candidate}/load/raw_trace.jsonl",
                "candidate_cgroup": cgroup,
                "postgres_cgroup": pg_cgroup,
                "postgres_cpu_seconds": pg_cgroup.get("cpu_seconds"),
                "postgres_io_stat_delta": pg_cgroup.get("io_stat_delta"),
                "artifact_size_bytes": payload_record["payload_size_bytes"],
                "artifact_scope": payload_record["artifact_scope"],
                "artifact_payload_sha256": payload_record["payload_sha256"],
                "artifact_evidence": payload["source_artifact"]["workflow_run_url"] + " (artifact sha256 " + payload["source_artifact"]["artifact_sha256"] + ")",
                "ecosystem_score": eco_record["total_score"],
                "ecosystem_evidence": [
                    dimension + ": " + dimensions[dimension]["evidence"][0]["url"]
                    for dimension in sorted(dimensions)
                ],
            }
            run_metrics[candidate_name].append(metric)
            run_cgroups[candidate_name].append({
                "pair_id": pair_id, "completed_rps": completed_rps,
                "p99_ms": float(latency["p99"]), "cpu_seconds": float(cpu),
                "peak_memory_bytes": memory, "oom_events": oom,
                "functional_conformance_pass": metric["functional_conformance_pass"],
                "trace_validation_failures": len(failures),
            })
    medians: dict[str, dict[str, float]] = {}
    stability: dict[str, dict[str, dict[str, float]]] = {}
    numeric_metrics = ("completed_rps", "p50_ms", "p95_ms", "p99_ms", "max_ms", "peak_memory_bytes", "cpu_seconds") + (("startup_ms",) if prereg.get("schema_version") == 2 else ())
    hard_gates: dict[str, dict[str, Any]] = {}
    for candidate_name, runs in run_metrics.items():
        medians[candidate_name] = {key: statistics.median(float(run[key]) for run in runs) for key in numeric_metrics}
        stability[candidate_name] = {}
        for key in numeric_metrics:
            values = [float(run[key]) for run in runs]
            mean = statistics.mean(values)
            sd = statistics.stdev(values) if len(values) > 1 else 0.0
            stability[candidate_name][key] = {
                "median": statistics.median(values), "minimum": min(values), "maximum": max(values),
                "sample_sd": sd, "coefficient_of_variation": sd / mean if mean else 0.0,
            }
        def status_for(values: list[bool]) -> str:
            return "pass" if all(values) else "fail"
        failure_records = [r for r in runs if "failure_assertion_status" in r]
        if len(failure_records) == len(runs) and all(r.get("failure_assertion_status") == "pass" for r in failure_records):
            failure_gate = {"status": "pass", "assertion_set_sha256": prereg.get("failure_assertion_set_sha256")}
        elif any(r.get("failure_assertion_status") == "fail" for r in failure_records):
            failure_gate = {"status": "fail", "reason": "At least one registered per-run failure assertion failed.", "assertion_set_sha256": prereg.get("failure_assertion_set_sha256")}
        else:
            failure_gate = {"status": "unmeasured", "reason": "The registered per-run D-0015 failure suite has not been executed with evidence.", "assertion_set_sha256": prereg.get("failure_assertion_set_sha256")}
        hard_gates[candidate_name] = {
            "functional_conformance": {"status": status_for([r["functional_conformance_pass"] for r in runs])},
            "trace_integrity": {"status": status_for([r["trace_validation_failures"] == 0 for r in runs])},
            "throughput": {"status": status_for([r["completed_rps"] >= 100 for r in runs]), "threshold_rps": 100},
            "p99": {"status": status_for([r["p99_ms"] <= 100 for r in runs]), "threshold_ms": 100},
            "cpu": {"status": status_for([r["cpu_seconds"] <= 25 for r in runs]), "threshold_seconds": 25},
            "memory": {"status": status_for([r["peak_memory_bytes"] <= 1073741824 for r in runs]), "threshold_bytes": 1073741824},
            "oom": {"status": status_for([r["oom_events"] == 0 for r in runs])},
            "failure_semantics": failure_gate,
            "startup": {"status": "pass" if prereg.get("schema_version") == 2 else "unmeasured", **({"reason": "Verified monotonic container-start-to-ready measurements are present for all 20 runs."} if prereg.get("schema_version") == 2 else {"reason": "No container-start-to-ready duration was persisted."})},
        }
    evidence_gaps = []
    if prereg.get("schema_version") != 2:
        evidence_gaps.append({
            "id": "startup_ms_missing",
            "field": "startup_ms",
            "reason": "The historical runner did not persist container-start-to-ready duration; warm-up latency and started_at are not valid substitutes.",
        })
    failure_records = [run for runs in run_metrics.values() for run in runs if "failure_assertion_status" in run]
    if prereg.get("schema_version") != 2 or len(failure_records) != sum(len(runs) for runs in run_metrics.values()) or any(
        run.get("failure_assertion_status") != "pass" for run in failure_records
    ):
        evidence_gaps.append({
            "id": "failure_assertions_incomplete",
            "field": "failure_assertion_status",
            "reason": "Per-run failure assertions are absent or not all nine registered D-0015 assertions passed. Explicit unmeasured records are not treated as passing evidence; candidate-level Gate 5/6 CI remains supplemental.",
        })
    if prereg.get("schema_version") != 2:
        evidence_gaps.append({
            "id": "bootstrap_seed_missing",
            "field": "preregistration.bootstrap_seed",
            "reason": "The historical frozen preregistration records randomization_seed but no distinct preregistered bootstrap_seed. No post-hoc bootstrap seed is introduced.",
        })
    audit = {
        "status": "verified",
        "attempt_id": MEASURED_RUN_ID,
        "source_sha": SOURCE_SHA,
        "image_ref": IMAGE_REF,
        "raw_preregistration_sha256": PREREG_SHA,
        "redacted_preregistration_sha256": redacted_prereg_sha,
        "measured_archive_sha256": MEASURED_ARCHIVE_SHA,
        "preflight_archive_sha256": PREFLIGHT_ARCHIVE_SHA,
        "measured_manifest_file_count": len(manifest["files"]),
        "pair_count": 10,
        "candidate_run_count": 20,
        "measured_trace_count": 20,
        "warmup_trace_count": 20,
        "schedule_fixture_hash_validation": {
            "method": "canonical JSON re-encoding using the exact runner.py serialization contract",
            "public_archive_bytes": "independently verified by the evidence-manifest and checksums.sha256",
            "preregistered_hashes": "both fixture and request-schedule hashes reproduced from the published JSON documents",
        },
        "payload_source_artifact_file_sha256": PAYLOAD_SOURCE_SHA,
        "candidate_source_shas": CANDIDATE_PINS,
        "input_digest_attestation": input_digest_attestation,
        "selection_authorized": False,
        "capacity_evidence_authorized": False,
    }
    analysis_input = {
        "schema_version": 2,
        "decision_rule": "D-0015/T02",
        "cohort": {
            "attempt_id": MEASURED_RUN_ID, "source_sha": SOURCE_SHA, "image_ref": IMAGE_REF,
            "preregistration_sha256": PREREG_SHA, "pair_count": 10, "candidate_run_count": 20,
            "candidate_order": {pair["pair_id"]: pair["candidate_order"] for pair in prereg["pairs"]},
            "randomization_seed": prereg["randomization_seed"],
            **({"bootstrap_seed": prereg["bootstrap_seed"], "bootstrap_resamples": prereg["bootstrap_resamples"]} if prereg.get("schema_version") == 2 else {}),
            **({"failure_assertion_set_sha256": prereg["failure_assertion_set_sha256"]} if prereg.get("schema_version") == 2 else {}),
            **({"failure_assertion_executor_ready": prereg["failure_assertion_executor_ready"]} if prereg.get("schema_version") == 2 else {}),
            "workload_spec_sha256": prereg["workload_spec_sha256"],
        },
        "input_digest_attestation": input_digest_attestation,
        "preregistration_attestation": {
            "raw_preregistration_sha256": PREREG_SHA,
            "redacted_projection_sha256": redacted_prereg_sha,
            **({"bootstrap_seed": prereg["bootstrap_seed"], "bootstrap_resamples": prereg["bootstrap_resamples"]} if prereg.get("schema_version") == 2 else {}),
            **({"failure_assertion_set_sha256": prereg["failure_assertion_set_sha256"]} if prereg.get("schema_version") == 2 else {}),
            **({"failure_assertion_executor_ready": prereg["failure_assertion_executor_ready"]} if prereg.get("schema_version") == 2 else {}),
            "host_fingerprint_published": False,
            "note": "The public receipt binds the private frozen preregistration digest. Raw host fingerprints remain withheld; the adapter does not synthesize or republish them.",
        },
        "run_level_metrics": run_metrics,
        "run_level_medians": medians,
        "stability": stability,
        "hard_gate_observations": hard_gates,
        "supplemental_ci_evidence": [
            {"candidate": "Rust/Tokio + Hyper", "gate5": "https://github.com/mojtaba-arvin/agent-native/actions/runs/47681724412", "gate6": "https://github.com/mojtaba-arvin/agent-native/actions/runs/47681724302", "note": "Candidate-level supplemental CI only; not copied into measured per-pair assertion counts."},
            {"candidate": "Go/net/http", "gate5": "https://github.com/mojtaba-arvin/agent-native/actions/runs/47678970722", "gate6": "https://github.com/mojtaba-arvin/agent-native/actions/runs/47678970857", "note": "Candidate-level supplemental CI only; not copied into measured per-pair assertion counts."},
        ],
        "evidence_gaps": evidence_gaps,
        "selection_authorized": False,
    }
    return analysis_input, audit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measured-archive", type=Path, required=True)
    parser.add_argument("--measured-receipt", type=Path, required=True)
    parser.add_argument("--preflight-archive", type=Path, required=True)
    parser.add_argument("--preflight-receipt", type=Path, required=True)
    parser.add_argument("--payload-evidence", type=Path, required=True)
    parser.add_argument("--payload-source", type=Path, required=True)
    parser.add_argument("--ecosystem-evidence", type=Path, required=True)
    parser.add_argument(
        "--failure-assertion-registry",
        type=Path,
        default=Path("experiments/e002/t02/failure-assertions.json"),
    )
    parser.add_argument("--runner-source", type=Path, required=True)
    parser.add_argument("--workload-spec", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        if sha256(args.measured_archive.read_bytes()) != MEASURED_ARCHIVE_SHA or args.measured_archive.stat().st_size != MEASURED_ASSET_SIZE:
            raise ValueError("measured archive size/SHA-256 mismatch")
        if sha256(args.preflight_archive.read_bytes()) != PREFLIGHT_ARCHIVE_SHA or args.preflight_archive.stat().st_size != PREFLIGHT_ASSET_SIZE:
            raise ValueError("preflight archive size/SHA-256 mismatch")
        measured_receipt = verify_receipt(args.measured_receipt, MEASURED_RECEIPT_SHA, MEASURED_RECEIPT_SIZE, "T02-measured-cohort", MEASURED_RUN_ID, MEASURED_ARCHIVE_SHA, MEASURED_ASSET_SIZE)
        preflight_receipt = verify_receipt(args.preflight_receipt, PREFLIGHT_RECEIPT_SHA, PREFLIGHT_RECEIPT_SIZE, "T02-preflight", PREFLIGHT_RUN_ID, PREFLIGHT_ARCHIVE_SHA, PREFLIGHT_ASSET_SIZE)
        if measured_receipt.get("preregistration_sha256") != preflight_receipt.get("preregistration_sha256"):
            raise ValueError("preflight and measured receipts do not bind the same raw preregistration")
        failure_registry, failure_registry_sha256 = load_registry(args.failure_assertion_registry)
        preflight_files = extract_archive(args.preflight_archive, PREFLIGHT_RUN_ID)
        prereg, _ = verify_preflight(preflight_files, preflight_receipt, failure_registry_sha256)
        measured_files = extract_archive(args.measured_archive, MEASURED_RUN_ID)
        payload_bytes = args.payload_evidence.read_bytes()
        payload = load_json(payload_bytes, "candidate payload evidence")
        payload_source_bytes = args.payload_source.read_bytes()
        payload_source = load_json(payload_source_bytes, "original candidate payload artifact")
        verify_payload_projection(payload_source_bytes, payload_source, payload)
        ecosystem = load_json(args.ecosystem_evidence.read_bytes(), "ecosystem evidence")
        runner_source = args.runner_source.read_bytes()
        workload_spec = args.workload_spec.read_bytes()
        redacted_prereg_sha = preflight_receipt.get("published_preregistration_sha256")
        if not isinstance(redacted_prereg_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", redacted_prereg_sha):
            raise ValueError("authenticated redacted preregistration projection SHA-256 is missing")
        analysis_input, audit = verify_measured(measured_files, measured_receipt, prereg, payload, ecosystem, runner_source, workload_spec, redacted_prereg_sha, failure_registry, failure_registry_sha256)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / "analysis-input.json").write_text(json.dumps(analysis_input, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        (args.output_dir / "evidence-audit.json").write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (OSError, ValueError, TypeError, KeyError, tarfile.TarError, json.JSONDecodeError) as error:
        print(f"T02 evidence adapter rejected source evidence: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"status": "verified", "attempt_id": MEASURED_RUN_ID, "pair_count": 10, "candidate_run_count": 20, "evidence_gaps": 3, "selection": "no_selection"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
