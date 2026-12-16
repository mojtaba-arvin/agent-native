#!/usr/bin/env python3
"""Verify paired PostgreSQL instances and calibrate the Go generator; never load a candidate."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[3]
CALIBRATION = Path(__file__).with_name("calibrate-loadgen.py")

SETTINGS = (
    "server_version", "fsync", "synchronous_commit", "wal_level",
    "max_connections", "shared_buffers", "work_mem", "max_wal_size",
    "checkpoint_timeout", "full_page_writes", "track_io_timing",
    "effective_cache_size", "random_page_cost", "effective_io_concurrency",
)


def postgres_fingerprint(dsn: str) -> dict[str, Any]:
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT system_identifier::text AS system_identifier FROM pg_control_system()")
            identity = cursor.fetchone()
            cursor.execute(
                "SELECT version() AS version, inet_server_addr()::text AS server_addr, "
                "inet_server_port() AS server_port, current_database() AS database, "
                "pg_postmaster_start_time()::text AS postmaster_start_time"
            )
            instance = cursor.fetchone()
            settings = {}
            for name in SETTINGS:
                cursor.execute("SELECT current_setting(%s) AS value", (name,))
                settings[name] = cursor.fetchone()["value"]
    return {
        "system_identifier": identity["system_identifier"],
        **instance,
        "settings": settings,
    }


def cgroup_evidence(expected_cpu_max: str | None, expected_memory_max: int | None) -> dict[str, Any]:
    root = Path("/sys/fs/cgroup")
    if not (root / "cgroup.controllers").is_file():
        raise RuntimeError("loadgen_container_not_in_unified_cgroup_v2")
    cpu_max = (root / "cpu.max").read_text(encoding="utf-8").strip()
    memory_max = int((root / "memory.max").read_text(encoding="utf-8").strip())
    memory_swap_max = int((root / "memory.swap.max").read_text(encoding="utf-8").strip())
    memory_peak = int((root / "memory.peak").read_text(encoding="utf-8").strip())
    events = {}
    for line in (root / "memory.events").read_text(encoding="utf-8").splitlines():
        key, value = line.split()
        events[key] = int(value)
    cpu_stat = {}
    for line in (root / "cpu.stat").read_text(encoding="utf-8").splitlines():
        key, value = line.split()
        cpu_stat[key] = int(value)
    if expected_cpu_max and cpu_max != expected_cpu_max:
        raise RuntimeError(f"loadgen_cpu_quota_mismatch:{cpu_max}:{expected_cpu_max}")
    if expected_memory_max is not None and memory_max != expected_memory_max:
        raise RuntimeError(f"loadgen_memory_limit_mismatch:{memory_max}:{expected_memory_max}")
    if memory_swap_max != 0:
        raise RuntimeError(f"loadgen_swap_not_disabled:{memory_swap_max}")
    if events.get("oom", 0) or events.get("oom_kill", 0):
        raise RuntimeError(f"loadgen_cgroup_oom_events:{events}")
    return {"cpu_max": cpu_max, "memory_max": memory_max, "memory_swap_max": memory_swap_max,
            "memory_peak": memory_peak, "memory_events": events, "cpu_stat": cpu_stat}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rust-dsn", default=os.environ.get("T02_RUST_DSN"))
    parser.add_argument("--go-dsn", default=os.environ.get("T02_GO_DSN"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--rust-port", type=int, default=5433)
    parser.add_argument("--go-port", type=int, default=5434)
    parser.add_argument("--expected-cpu-max")
    parser.add_argument("--expected-memory-max", type=int)
    args = parser.parse_args()
    if not args.rust_dsn or not args.go_dsn:
        raise RuntimeError("T02_RUST_DSN_and_T02_GO_DSN_environment_variables_required")
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    rust = postgres_fingerprint(args.rust_dsn)
    go = postgres_fingerprint(args.go_dsn)
    if rust["system_identifier"] == go["system_identifier"]:
        raise RuntimeError("postgres_instances_are_the_same_cluster")
    if rust["version"] != go["version"] or rust["settings"] != go["settings"]:
        raise RuntimeError("postgres_build_or_configuration_not_equivalent")
    if rust["server_port"] != args.rust_port or go["server_port"] != args.go_port:
        raise RuntimeError("postgres_instance_port_mismatch")
    required = {
        "fsync": "on", "synchronous_commit": "on", "wal_level": "replica",
        "max_connections": "100", "shared_buffers": "512MB", "work_mem": "4MB",
        "max_wal_size": "1GB", "checkpoint_timeout": "5min",
        "full_page_writes": "on", "track_io_timing": "on",
        "effective_cache_size": "2GB", "random_page_cost": "4",
        "effective_io_concurrency": "1",
    }
    for candidate, fingerprint in (("rust", rust), ("go", go)):
        for name, value in required.items():
            if fingerprint["settings"].get(name) != value:
                raise RuntimeError(f"{candidate}_postgres_setting_mismatch:{name}:{fingerprint['settings'].get(name)}:{value}")
    calibration_dir = output / "loadgen-calibration"
    command = [sys.executable, str(CALIBRATION), "--binary", "/opt/t02/bin/t02-openloop",
               "--output-dir", str(calibration_dir)]
    calibration = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=240)
    (output / "calibration.log").write_text(calibration.stdout, encoding="utf-8")
    if calibration.returncode != 0:
        raise RuntimeError(f"loadgen_calibration_failed:{calibration.returncode}:{calibration.stdout[-1200:]}")
    calibration_result = json.loads((calibration_dir / "calibration.json").read_text(encoding="utf-8"))
    loadgen_cgroup = cgroup_evidence(args.expected_cpu_max, args.expected_memory_max)
    quota, period = (int(value) for value in loadgen_cgroup["cpu_max"].split())
    quota_cores = quota / period
    duration = float(calibration_result["wall_seconds"])
    cpu_seconds = loadgen_cgroup["cpu_stat"].get("usage_usec", 0) / 1_000_000
    cpu_utilization = cpu_seconds / max(duration * quota_cores, 0.000001)
    throttle_ratio = loadgen_cgroup["cpu_stat"].get("nr_throttled", 0) / max(loadgen_cgroup["cpu_stat"].get("nr_periods", 0), 1)
    memory_peak_ratio = loadgen_cgroup["memory_peak"] / loadgen_cgroup["memory_max"]
    loadgen_capacity = {
        "quota_cores": quota_cores,
        "duration_seconds": duration,
        "cpu_seconds": cpu_seconds,
        "cpu_utilization_ratio": cpu_utilization,
        "throttled_period_ratio": throttle_ratio,
        "memory_peak_ratio": memory_peak_ratio,
    }
    if cpu_utilization >= 0.80 or throttle_ratio >= 0.10 or memory_peak_ratio >= 0.80:
        raise RuntimeError(f"loadgen_saturation_or_throttling:{loadgen_capacity}")
    source_marker = json.loads((ROOT / "source.json").read_text(encoding="utf-8"))
    image_ref = os.environ.get("T02_IMAGE_REF")
    fingerprint_path = Path("/evidence/host-fingerprint.txt")
    if not fingerprint_path.is_file():
        raise RuntimeError("host_fingerprint_file_missing")
    host_fingerprint_sha256 = hashlib.sha256(fingerprint_path.read_bytes()).hexdigest()
    if not image_ref:
        raise RuntimeError("T02_IMAGE_REF_environment_variable_required")
    report = {
        "schema_version": 1,
        "image_ref": image_ref,
        "source_sha": source_marker.get("source_sha"),
        "accepted_integration_sha": source_marker.get("accepted_integration_sha"),
        "candidate_source_shas": {"rust": source_marker.get("accepted_rust_sha"), "go": source_marker.get("accepted_go_sha")},
        "host_fingerprint_sha256": host_fingerprint_sha256,
        "token_hmac_key_sha256": os.environ.get("T02_TOKEN_HMAC_KEY_SHA256"),
        "status": "pass",
        "measurement_class": "host_preflight_only_not_candidate_capacity",
        "postgres": {"rust": rust, "go": go, "distinct_clusters": True, "equivalent_build_and_settings": True},
        "load_generator": calibration_result,
        "load_generator_cgroup": loadgen_cgroup,
        "load_generator_capacity": loadgen_capacity,
        "candidate_benchmark_dispatched": False,
        "preregistration_frozen": False,
        "capacity_decision_authorized": False,
    }
    report_path = output / "host-probe.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:  # noqa: BLE001
        print(f"T02 host probe failed: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(1)
