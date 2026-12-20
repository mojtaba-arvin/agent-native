#!/usr/bin/env python3
"""Measure complete candidate-attributable Linux amd64 payloads in the exact T02 image."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

IMAGE_REF = "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:f7ebf3a20221f53cc931a38dd243b7a8d4be52482d740b8e6bc12fdb451b0a45"
SOURCE_SHA = "c29572fc6e9588feed6fb6085d39a548a88e5938"
CANDIDATES = {
    "Rust/Tokio + Hyper": {
        "source_sha": "d84302138b1ac4fce2d971d2ea8a673d2432605e",
        "path": "/opt/t02/bin/agent-native-e002-rust",
        "builder_image": "rust:1.100.0-bookworm@sha256:75d26c23c24cc6ea1cdabf0714a6bff8fd7bf3248716043fd7ae86dac7f41b94",
    },
    "Go/net/http": {
        "source_sha": "1a9a41af5e55ba960329ed9cd5635024bf1f23b7",
        "path": "/opt/t02/bin/agent-native-e002-go",
        "builder_image": "golang:1.23.12-bookworm@sha256:167053a2bb901972bf2c1611f8f52c44d5fe7e762e5cab213708d82c421614db",
    },
}

PROBE = r"""
import hashlib, json, pathlib, re, stat, struct, subprocess

source = json.loads(pathlib.Path('/opt/t02/source.json').read_text(encoding='utf-8'))
files = {}

def record(path):
    p = pathlib.Path(path).resolve(strict=True)
    if not p.is_file():
        raise SystemExit('runtime_dependency_not_regular_file:' + str(p))
    data = p.read_bytes()
    return {'path':str(p),'size_bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),'mode':format(stat.S_IMODE(p.stat().st_mode),'04o')}

def runtime_dependencies(binary):
    result = subprocess.run(['ldd', str(binary)], capture_output=True, text=True, check=False)
    output = (result.stdout or '') + (result.stderr or '')
    if 'not a dynamic executable' in output or 'statically linked' in output:
        return []
    if result.returncode != 0:
        raise SystemExit('ldd_failed:' + str(binary) + ':' + output.strip()[-1000:])
    paths = set()
    for line in output.splitlines():
        if 'not found' in line:
            raise SystemExit('unresolved_runtime_dependency:' + line.strip())
        match = re.search(r'=>\s+(/[^\s]+)', line)
        if match:
            paths.add(match.group(1))
            continue
        match = re.match(r'\s*(/[^\s]+)\s+\(', line)
        if match:
            paths.add(match.group(1))
    records = [record(path) for path in sorted(paths)]
    return records

for name, path in {
    'Rust/Tokio + Hyper': '/opt/t02/bin/agent-native-e002-rust',
    'Go/net/http': '/opt/t02/bin/agent-native-e002-go',
}.items():
    p = pathlib.Path(path)
    if p.is_symlink() or not p.is_file():
        raise SystemExit('candidate_binary_missing_or_not_regular:' + name)
    data = p.read_bytes()
    if len(data) < 20 or data[:4] != b'\x7fELF':
        raise SystemExit('candidate_binary_is_not_elf:' + name)
    if data[4] != 2 or data[5] != 1 or struct.unpack('<H', data[18:20])[0] != 62:
        raise SystemExit('candidate_binary_is_not_linux_amd64_elf:' + name)
    mode = stat.S_IMODE(p.stat().st_mode)
    if not (mode & 0o111):
        raise SystemExit('candidate_binary_not_executable:' + name)
    component = record(path)
    component.update({'elf_class':64,'elf_machine':'EM_X86_64'})
    dependencies = runtime_dependencies(p)
    inventory = [component] + dependencies
    aggregate = hashlib.sha256(json.dumps(inventory,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    files[name] = {
        'component':component,
        'runtime_dependencies':dependencies,
        'component_size_bytes':component['size_bytes'],
        'runtime_dependency_size_bytes':sum(item['size_bytes'] for item in dependencies),
        'payload_size_bytes':sum(item['size_bytes'] for item in inventory),
        'payload_sha256':aggregate,
    }
print(json.dumps({'source':source,'files':files},sort_keys=True))
"""


def run(command: list[str], capture: bool = True) -> str:
    result = subprocess.run(
        command,
        check=False,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        timeout=600,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"command_failed:{command[0]}:{result.returncode}:{detail[-2000:]}")
    return result.stdout.strip() if capture else ""


def valid_digest(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def validate_probe(probe: dict[str, Any], image: dict[str, Any]) -> None:
    if probe.get("source", {}).get("source_sha") != SOURCE_SHA:
        raise ValueError("image_source_sha_mismatch")
    expected = {name: item["source_sha"] for name, item in CANDIDATES.items()}
    source = probe["source"]
    actual = {
        "Rust/Tokio + Hyper": source.get("accepted_rust_sha"),
        "Go/net/http": source.get("accepted_go_sha"),
    }
    if actual != expected:
        raise ValueError("candidate_source_pins_mismatch")
    if image.get("Os") != "linux" or image.get("Architecture") != "amd64":
        raise ValueError("image_platform_must_be_linux_amd64")
    labels = ((image.get("Config") or {}).get("Labels") or {})
    if labels.get("org.opencontainers.image.revision") != SOURCE_SHA:
        raise ValueError("image_revision_label_mismatch")
    files = probe.get("files")
    if not isinstance(files, dict) or set(files) != set(CANDIDATES):
        raise ValueError("exact_rust_go_payload_inventory_required")
    for name, expected_item in CANDIDATES.items():
        item = files[name]
        component = item.get("component") or {}
        if component.get("path") != expected_item["path"]:
            raise ValueError(f"{name}:candidate_payload_path_mismatch")
        if not isinstance(component.get("size_bytes"), int) or isinstance(component.get("size_bytes"), bool) or component["size_bytes"] <= 0:
            raise ValueError(f"{name}:positive_component_size_required")
        if not valid_digest(component.get("sha256")):
            raise ValueError(f"{name}:component_sha256_required")
        if component.get("elf_class") != 64 or component.get("elf_machine") != "EM_X86_64":
            raise ValueError(f"{name}:linux_amd64_elf_required")
        dependencies = item.get("runtime_dependencies")
        if not isinstance(dependencies, list):
            raise ValueError(f"{name}:runtime_dependency_inventory_required")
        dependency_total = 0
        dependency_paths = set()
        for dependency in dependencies:
            dep_path = dependency.get("path")
            dep_size = dependency.get("size_bytes")
            if not isinstance(dep_path, str) or not dep_path.startswith("/") or dep_path in dependency_paths:
                raise ValueError(f"{name}:invalid_or_duplicate_runtime_dependency_path")
            dependency_paths.add(dep_path)
            if not isinstance(dep_size, int) or isinstance(dep_size, bool) or dep_size <= 0 or not valid_digest(dependency.get("sha256")):
                raise ValueError(f"{name}:invalid_runtime_dependency_record")
            dependency_total += dep_size
        if item.get("runtime_dependency_size_bytes") != dependency_total:
            raise ValueError(f"{name}:runtime_dependency_size_mismatch")
        if item.get("payload_size_bytes") != component["size_bytes"] + dependency_total:
            raise ValueError(f"{name}:complete_payload_size_mismatch")
        if not valid_digest(item.get("payload_sha256")):
            raise ValueError(f"{name}:payload_manifest_sha256_required")


def measure(image_ref: str) -> dict[str, Any]:
    if image_ref != IMAGE_REF:
        raise ValueError("only_the_exact_measured_cohort_image_is_accepted")
    run(["docker", "pull", image_ref], capture=False)
    image = json.loads(run(["docker", "image", "inspect", image_ref]))[0]
    probe = json.loads(run([
        "docker", "run", "--rm", "--entrypoint", "python3", image_ref, "-c", PROBE,
    ]))
    validate_probe(probe, image)
    candidates = {}
    for name, item in CANDIDATES.items():
        observed = probe["files"][name]
        component = observed["component"]
        inventory = [component] + observed["runtime_dependencies"]
        candidates[name] = {
            "source_sha": item["source_sha"],
            "toolchain_image": item["builder_image"],
            "artifact_scope": "complete_linux_amd64_deployable_payload",
            "component_size_bytes": observed["component_size_bytes"],
            "runtime_dependency_size_bytes": observed["runtime_dependency_size_bytes"],
            "payload_size_bytes": observed["payload_size_bytes"],
            "payload_sha256": observed["payload_sha256"],
            "payload_files": inventory,
            "runtime_dependencies": observed["runtime_dependencies"],
            "candidate_specific_runtime_assets": [],
            "boundary_note": "Includes the candidate executable and every resolved ELF shared-library dependency. Common PostgreSQL, Python, T02 runner, and load-generator components are excluded because they are not candidate runtime dependencies.",
        }
    return {
        "schema_version": 1,
        "measurement": "T02 complete candidate-attributable Linux amd64 deployable payload",
        "source_sha": SOURCE_SHA,
        "image_ref": image_ref,
        "platform": "linux/amd64",
        "image_size_bytes_informational_only": image.get("Size"),
        "boundary": {
            "candidate_specific_files": [
                "/opt/t02/bin/agent-native-e002-rust",
                "/opt/t02/bin/agent-native-e002-go",
            ],
            "included": "Candidate executable plus resolved ELF shared-library dependency closure.",
            "shared_excluded_components": [
                "PostgreSQL service and its database data",
                "Python virtual environment and psycopg",
                "T02 runner, workload specification, fixtures/migrations and gate helpers",
                "Go open-loop load generator",
                "T02 entrypoint and common host-control tooling",
            ],
            "rule": "Each candidate includes all ELF runtime dependencies it requires. Non-candidate service and measurement components are excluded. Whole-image size is informational only.",
        },
        "candidates": candidates,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-ref", default=IMAGE_REF)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = measure(args.image_ref)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"candidate payload measurement failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
