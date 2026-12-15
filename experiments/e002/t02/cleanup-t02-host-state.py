#!/usr/bin/env python3
"""Verify and remove only the exact protected T02 host state created by preflight."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

EXPECTED_FILES = {
    "pg-credentials.env",
    "postgres-containers.env",
    "host-fingerprint.txt",
    "host-fingerprint.sha256",
    "image-source.json",
    "cgroup-candidate-rust.txt",
    "cgroup-candidate-go.txt",
    "cgroup-postgres-rust.txt",
    "cgroup-postgres-go.txt",
    "postgres-storage-profile.txt",
    "preregistration.json",
    "preregistration.sha256",
    "host-probe/host-probe.json",
    "host-probe/loadgen-calibration/calibration.json",
}
RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}\Z")
IMAGE_REF = re.compile(r"ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}\Z")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_resources(path: Path) -> dict[str, str]:
    required = {"PG_RUST", "PG_GO", "VOL_RUST", "VOL_GO"}
    values = {}
    for line in path.read_text(encoding="ascii").splitlines():
        key, sep, value = line.partition("=")
        if not sep or key not in required or key in values:
            raise ValueError("invalid_postgres_runtime_state")
        if not re.fullmatch(r"t02-pg-(?:rust|go)-[A-Za-z0-9-]{8,80}", value):
            raise ValueError("unsafe_postgres_resource_name")
        values[key] = value
    if set(values) != required or values["PG_RUST"] != values["VOL_RUST"] or values["PG_GO"] != values["VOL_GO"] or values["PG_RUST"] == values["PG_GO"]:
        raise ValueError("postgres_runtime_state_identity_mismatch")
    if not values["PG_RUST"].startswith("t02-pg-rust-") or not values["PG_GO"].startswith("t02-pg-go-"):
        raise ValueError("postgres_runtime_state_role_mismatch")
    return values


def inspect(container: str, template: str) -> str:
    result = subprocess.run(
        ["docker", "inspect", "--format", template, container],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return result.stdout.strip()


def cleanup(runtime_dir: Path, preregistration: Path, host_probe_dir: Path, image_ref: str) -> None:
    if not IMAGE_REF.fullmatch(image_ref):
        raise ValueError("invalid_immutable_image_ref")
    if runtime_dir.is_symlink() or not runtime_dir.is_dir():
        raise ValueError("protected_runtime_state_directory_missing")
    runtime_dir = runtime_dir.resolve(strict=True)
    if not RUN_ID.fullmatch(runtime_dir.name):
        raise ValueError("runtime_state_directory_name_mismatch")
    if preregistration.resolve(strict=True) != runtime_dir / "preregistration.json" or host_probe_dir.resolve(strict=True) != runtime_dir:
        raise ValueError("preflight_cleanup_paths_mismatch")
    if stat.S_IMODE(runtime_dir.stat().st_mode) != 0o700:
        raise ValueError("runtime_state_directory_permissions_mismatch")
    host_probe = runtime_dir / "host-probe"
    calibration_dir = host_probe / "loadgen-calibration"
    if not host_probe.is_dir() or host_probe.is_symlink() or stat.S_IMODE(host_probe.stat().st_mode) != 0o700:
        raise ValueError("host_probe_directory_permissions_mismatch")
    if not calibration_dir.is_dir() or calibration_dir.is_symlink() or stat.S_IMODE(calibration_dir.stat().st_mode) != 0o700:
        raise ValueError("loadgen_calibration_directory_permissions_mismatch")
    actual = {p.relative_to(runtime_dir).as_posix() for p in runtime_dir.rglob("*") if p.is_file()}
    directories = {p.relative_to(runtime_dir).as_posix() for p in runtime_dir.rglob("*") if p.is_dir()}
    if directories != {"host-probe", "host-probe/loadgen-calibration"}:
        raise ValueError("runtime_state_directory_allow_list_mismatch")
    if actual != EXPECTED_FILES:
        raise ValueError("runtime_state_allow_list_mismatch")
    for relative in EXPECTED_FILES:
        path = runtime_dir / relative
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise ValueError("runtime_state_file_permissions_or_type_mismatch")
    prereg = json.loads(preregistration.read_text(encoding="utf-8"))
    probe = json.loads((host_probe / "host-probe.json").read_text(encoding="utf-8"))
    if prereg.get("status") != "frozen" or prereg.get("image_ref") != image_ref or probe.get("image_ref") != image_ref or prereg.get("source_sha") != probe.get("source_sha"):
        raise ValueError("frozen_preregistration_identity_mismatch")
    if probe.get("status") != "pass" or probe.get("candidate_benchmark_dispatched") is not False or probe.get("preregistration_frozen") is not False:
        raise ValueError("host_preflight_status_mismatch")
    if probe.get("host_fingerprint_sha256") != prereg.get("host_fingerprint_sha256"):
        raise ValueError("host_fingerprint_identity_mismatch")
    if probe.get("candidate_source_shas") != prereg.get("candidate_source_shas"):
        raise ValueError("candidate_source_pin_mismatch")
    if probe.get("postgres", {}).get("distinct_clusters") is not True or probe.get("postgres", {}).get("equivalent_build_and_settings") is not True:
        raise ValueError("postgres_cluster_preflight_mismatch")
    prereg_sidecar = (runtime_dir / "preregistration.sha256").read_text(encoding="ascii").strip().split()
    if len(prereg_sidecar) != 2 or Path(prereg_sidecar[1]).name != "preregistration.json" or sha256(preregistration) != prereg_sidecar[0]:
        raise ValueError("frozen_preregistration_checksum_mismatch")
    if sha256(host_probe / "host-probe.json") != prereg.get("host_probe_sha256"):
        raise ValueError("host_probe_checksum_mismatch")
    fingerprint = runtime_dir / "host-fingerprint.txt"
    fingerprint_sidecar = (runtime_dir / "host-fingerprint.sha256").read_text(encoding="ascii").strip().split()
    if len(fingerprint_sidecar) != 2 or Path(fingerprint_sidecar[1]).name != "host-fingerprint.txt" or fingerprint_sidecar[0] != sha256(fingerprint) or sha256(fingerprint) != prereg.get("host_fingerprint_sha256"):
        raise ValueError("host_fingerprint_checksum_mismatch")
    image_source = json.loads((runtime_dir / "image-source.json").read_text(encoding="utf-8"))
    if image_source.get("source_sha") != prereg.get("source_sha") or image_source.get("image_ref") != image_ref:
        raise ValueError("image_source_identity_mismatch")
    if probe.get("token_hmac_key_sha256") != prereg.get("token_hmac_key_sha256"):
        raise ValueError("token_key_fingerprint_mismatch")
    if sha256(runtime_dir / "postgres-storage-profile.txt") != prereg.get("postgres_storage_profile_sha256"):
        raise ValueError("postgres_storage_profile_checksum_mismatch")
    calibration = calibration_dir / "calibration.json"
    calibration_data = json.loads(calibration.read_text(encoding="utf-8"))
    if sha256(calibration) != prereg.get("load_generator_calibration_sha256") or calibration_data.get("status") != "pass":
        raise ValueError("load_generator_calibration_checksum_mismatch")
    fingerprint_values = {}
    for line in (runtime_dir / "host-fingerprint.txt").read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fingerprint_values[key] = value
    resources = read_resources(runtime_dir / "postgres-containers.env")
    if fingerprint_values.get("image_ref") != image_ref or fingerprint_values.get("source_sha") != prereg.get("source_sha"):
        raise ValueError("host_fingerprint_source_mismatch")
    if fingerprint_values.get("postgres_rust_container") != resources["PG_RUST"] or fingerprint_values.get("postgres_go_container") != resources["PG_GO"] or fingerprint_values.get("postgres_rust_volume") != resources["VOL_RUST"] or fingerprint_values.get("postgres_go_volume") != resources["VOL_GO"]:
        raise ValueError("postgres_container_ownership_mismatch")
    pairs = (
        (resources["PG_RUST"], resources["VOL_RUST"]),
        (resources["PG_GO"], resources["VOL_GO"]),
    )
    for container, volume in pairs:
        if inspect(container, "{{.Config.Image}}") != image_ref:
            raise ValueError("postgres_container_image_mismatch")
        mount = inspect(container, '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}')
        if mount != volume:
            raise ValueError("postgres_container_volume_mismatch")
    subprocess.run(["docker", "rm", "-f", resources["PG_RUST"], resources["PG_GO"]],
                   check=True, capture_output=True, text=True, timeout=120)
    subprocess.run(["docker", "volume", "rm", resources["VOL_RUST"], resources["VOL_GO"]],
                   check=True, capture_output=True, text=True, timeout=120)
    shutil.rmtree(runtime_dir)
    if runtime_dir.exists():
        raise RuntimeError("protected_runtime_state_cleanup_incomplete")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-state-dir", required=True, type=Path)
    parser.add_argument("--preregistration", required=True, type=Path)
    parser.add_argument("--host-probe-dir", required=True, type=Path)
    parser.add_argument("--image-ref", required=True)
    args = parser.parse_args()
    try:
        cleanup(args.runtime_state_dir, args.preregistration, args.host_probe_dir, args.image_ref)
    except Exception as error:  # noqa: BLE001
        print(f"T02 protected host cleanup failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print("PASS: verified T02 containers, volumes, preregistration, and protected host state removed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
