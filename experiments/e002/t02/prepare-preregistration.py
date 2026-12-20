#!/usr/bin/env python3
"""Freeze a deterministic ten-pair T02 preregistration from successful host evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import secrets
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
from runner import E002, pg_fingerprint, sha256_file, write_inputs  # noqa: E402
from preregistration import validate_bootstrap_seed  # noqa: E402
from failure_assertions import SUITE_EXECUTOR_READY, load_registry  # noqa: E402

ACCEPTED_INTEGRATION_SHA = "1c6d3734eebed800ce95b023a512923ba6281e2e"
ACCEPTED_CANDIDATES = {
    "rust": "d84302138b1ac4fce2d971d2ea8a673d2432605e",
    "go": "1a9a41af5e55ba960329ed9cd5635024bf1f23b7",
}
TOKEN_KEY_HEX = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_cgroup(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    values: dict[str, str] = {}
    for key in ("cpu.max", "memory.max", "memory.swap.max", "memory.peak"):
        match = re.search(rf"^{re.escape(key)}=(.*)$", text, re.MULTILINE)
        if not match:
            raise RuntimeError(f"missing_{key}:{path}")
        values[key] = match.group(1).strip()
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-ref", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--host-probe-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--randomization-seed", default=secrets.token_hex(16))
    parser.add_argument("--bootstrap-seed", type=int, default=secrets.randbits(64), help="optional distinct unsigned 64-bit seed; otherwise generated and frozen before any cohort run")
    args = parser.parse_args()

    if not re.fullmatch(r"ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}", args.image_ref):
        raise RuntimeError("immutable_ghcr_image_digest_required")
    if not re.fullmatch(r"[0-9a-f]{40}", args.source_sha):
        raise RuntimeError("full_source_sha_required")
    if not re.fullmatch(r"[0-9a-f]{32}", args.randomization_seed):
        raise RuntimeError("randomization_seed_must_be_32_lowercase_hex_chars")
    bootstrap_seed = validate_bootstrap_seed(args.bootstrap_seed, args.randomization_seed)
    _, failure_assertion_set_sha256 = load_registry(HERE / "failure-assertions.json")
    if not SUITE_EXECUTOR_READY:
        raise RuntimeError("d0015_failure_assertion_executor_not_ready; no new cohort may be preregistered")

    host_dir = args.host_probe_dir.resolve()
    host_probe_path = host_dir / "host-probe" / "host-probe.json"
    fingerprint_path = host_dir / "host-fingerprint.txt"
    host_probe = json.loads(host_probe_path.read_text(encoding="utf-8"))
    source = json.loads((ROOT / "source.json").read_text(encoding="utf-8"))
    if source.get("source_sha") != args.source_sha or host_probe.get("source_sha") != args.source_sha:
        raise RuntimeError("source_sha_mismatch")
    if host_probe.get("image_ref") != args.image_ref:
        raise RuntimeError("host_probe_image_ref_mismatch")
    if source.get("accepted_integration_sha") != ACCEPTED_INTEGRATION_SHA:
        raise RuntimeError("accepted_integration_sha_mismatch")
    if source.get("accepted_rust_sha") != ACCEPTED_CANDIDATES["rust"] or source.get("accepted_go_sha") != ACCEPTED_CANDIDATES["go"]:
        raise RuntimeError("accepted_candidate_source_pin_mismatch")
    if host_probe.get("status") != "pass" or host_probe.get("candidate_benchmark_dispatched") is not False:
        raise RuntimeError("successful_preflight_only_host_probe_required")
    if host_probe.get("preregistration_frozen") is not False:
        raise RuntimeError("host_probe_must_precede_preregistration_freeze")
    if host_probe.get("postgres", {}).get("distinct_clusters") is not True or host_probe.get("postgres", {}).get("equivalent_build_and_settings") is not True:
        raise RuntimeError("postgres_equivalence_gate_failed")
    if host_probe.get("load_generator", {}).get("status") != "pass":
        raise RuntimeError("load_generator_calibration_missing")
    if host_probe.get("token_hmac_key_sha256") != hashlib.sha256(bytes.fromhex(TOKEN_KEY_HEX)).hexdigest():
        raise RuntimeError("benchmark_auth_key_fingerprint_mismatch")
    if digest(fingerprint_path) != host_probe.get("host_fingerprint_sha256"):
        raise RuntimeError("host_fingerprint_hash_mismatch")

    loadgen_cgroup = host_probe.get("load_generator_cgroup", {})
    expected_loadgen = {"cpu_max": "200000 100000", "memory_max": 2147483648, "memory_swap_max": 0}
    if {key: loadgen_cgroup.get(key) for key in expected_loadgen} != expected_loadgen:
        raise RuntimeError("load_generator_cgroup_limit_mismatch")

    candidate_cgroups = {}
    postgres_cgroups = {}
    for candidate in ("rust", "go"):
        candidate_cgroups[candidate] = read_cgroup(host_dir / f"cgroup-candidate-{candidate}.txt")
        if candidate_cgroups[candidate]["cpu.max"] != "100000 100000" or candidate_cgroups[candidate]["memory.max"] != "1073741824" or candidate_cgroups[candidate]["memory.swap.max"] != "0":
            raise RuntimeError(f"candidate_cgroup_limit_mismatch:{candidate}")
        postgres_cgroups[candidate] = read_cgroup(host_dir / f"cgroup-postgres-{candidate}.txt")
        if postgres_cgroups[candidate]["cpu.max"] != "200000 100000" or postgres_cgroups[candidate]["memory.max"] != "4294967296" or postgres_cgroups[candidate]["memory.swap.max"] != "0":
            raise RuntimeError(f"postgres_cgroup_limit_mismatch:{candidate}")

    rust_dsn = os.environ["T02_RUST_DSN"]
    go_dsn = os.environ["T02_GO_DSN"]
    postgres_by_candidate = {"rust": pg_fingerprint(rust_dsn), "go": pg_fingerprint(go_dsn)}
    if postgres_by_candidate != {"rust": host_probe["postgres"]["rust"], "go": host_probe["postgres"]["go"]}:
        raise RuntimeError("postgres_fingerprint_changed_since_host_probe")

    rng = random.Random(int(args.randomization_seed, 16))
    orders = [["rust", "go"]] * 5 + [["go", "rust"]] * 5
    rng.shuffle(orders)
    pairs = []
    with tempfile.TemporaryDirectory(prefix="t02-prereg-") as temp:
        temp_root = Path(temp)
        for index, order in enumerate(orders, 1):
            pair_id = f"pair-{index:02d}"
            seed = f"t02-{index:02d}-{rng.getrandbits(128):032x}"
            hashes = {}
            for candidate, dsn, schema in (
                ("rust", rust_dsn, "e002_t02_rust"),
                ("go", go_dsn, "e002_t02_go"),
            ):
                os.environ["AGENT_NATIVE_E002_POSTGRES_DSN"] = dsn
                output = temp_root / pair_id / candidate
                output.mkdir(parents=True)
                schedule, fixtures, _, _ = write_inputs(output, seed, 5000, schema)
                hashes[candidate] = {
                    "schedule_sha256": sha256_file(schedule),
                    "fixture_sha256": sha256_file(fixtures),
                }
            if hashes["rust"] != hashes["go"]:
                raise RuntimeError(f"paired_schedule_or_fixture_mismatch:{pair_id}")
            pairs.append({
                "pair_id": pair_id, "seed": seed, "candidate_order": order,
                **hashes["rust"],
            })

    workload_path = E002 / "v01-rust-go-control-plane.json"
    host_probe_sha = digest(host_probe_path)
    prereg = {
        "schema_version": 2,
        "status": "frozen",
        "frozen_at": datetime.now(timezone.utc).isoformat(),
        "image_ref": args.image_ref,
        "source_sha": args.source_sha,
        "accepted_integration_sha": ACCEPTED_INTEGRATION_SHA,
        "candidate_source_shas": ACCEPTED_CANDIDATES,
        "candidates": ["rust", "go"],
        "host_probe_sha256": host_probe_sha,
        "host_fingerprint_sha256": digest(fingerprint_path),
        "token_hmac_key_sha256": host_probe["token_hmac_key_sha256"],
        "load_generator_cgroup": {key: loadgen_cgroup[key] for key in expected_loadgen},
        "load_generator_capacity": host_probe["load_generator_capacity"],
        "postgres_by_candidate": postgres_by_candidate,
        "candidate_cgroup": candidate_cgroups,
        "postgres_cgroup": postgres_cgroups,
        "postgres_storage_profile_sha256": digest(host_dir / "postgres-storage-profile.txt"),
        "load_generator_calibration_sha256": digest(host_probe_path.parent / "loadgen-calibration" / "calibration.json"),
        "workload_spec_sha256": sha256_file(workload_path),
        "request_count": 5000,
        "warmup_requests": 250,
        "target_rps": 100,
        "concurrency": 32,
        "late_threshold_ms": 10,
        "max_lateness_ms": 250,
        "randomization_seed": args.randomization_seed,
        "bootstrap_seed": bootstrap_seed,
        "bootstrap_resamples": 10000,
        "failure_assertion_set_sha256": failure_assertion_set_sha256,
        "failure_assertion_executor_ready": SUITE_EXECUTOR_READY,
        "pairs": pairs,
        "capacity_evidence_authorized": False,
        "selection_authorized": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(prereg, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    args.output.write_bytes(encoded)
    args.output.chmod(0o444)
    print(json.dumps({
        "status": "frozen",
        "output": str(args.output),
        "pairs": len(pairs),
        "image_ref": args.image_ref,
        "source_sha": args.source_sha,
        "preregistration_sha256": hashlib.sha256(encoded).hexdigest(),
        "bootstrap_seed": bootstrap_seed,
        "bootstrap_resamples": 10000,
        "failure_assertion_set_sha256": failure_assertion_set_sha256,
        "candidate_order_first_counts": {
            "rust": sum(pair["candidate_order"][0] == "rust" for pair in pairs),
            "go": sum(pair["candidate_order"][0] == "go" for pair in pairs),
        },
    }, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:  # noqa: BLE001
        print(f"T02 preregistration failed: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(1)
