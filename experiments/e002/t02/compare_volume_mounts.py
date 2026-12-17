#!/usr/bin/env python3
"""Compare Docker-mediated PostgreSQL volume mount identities for T02."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


def _unescape_mountinfo(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)


def parse_mountinfo(content: str, mountpoint: str = "/probe") -> dict[str, Any]:
    """Return one mount record, failing closed when the requested mount is absent."""
    for line in content.splitlines():
        fields = line.split()
        try:
            separator = fields.index("-")
        except ValueError:
            continue
        if len(fields) <= separator + 3 or len(fields) < 6:
            continue
        decoded_mountpoint = _unescape_mountinfo(fields[4])
        if decoded_mountpoint != mountpoint:
            continue
        return {
            "major_minor": fields[2],
            "root": _unescape_mountinfo(fields[3]),
            "mountpoint": decoded_mountpoint,
            "mount_options": sorted(fields[5].split(",")),
            "filesystem_type": fields[separator + 1],
            "source": _unescape_mountinfo(fields[separator + 2]),
            "super_options": sorted(fields[separator + 3].split(",")),
        }
    raise ValueError("volume_mountpoint_missing_from_mountinfo")


def storage_identity(record: dict[str, Any]) -> dict[str, Any]:
    """Exclude per-volume source/root paths; compare device and effective options."""
    return {
        "major_minor": record["major_minor"],
        "filesystem_type": record["filesystem_type"],
        "mount_options": record["mount_options"],
        "super_options": record["super_options"],
    }


def compare_records(rust: dict[str, Any], go: dict[str, Any]) -> dict[str, Any]:
    rust_identity = storage_identity(rust)
    go_identity = storage_identity(go)
    return {
        "rust": rust,
        "go": go,
        "rust_identity": rust_identity,
        "go_identity": go_identity,
        "identity_match": rust_identity == go_identity,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rust", required=True, type=Path)
    parser.add_argument("--go", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    rust = parse_mountinfo(args.rust.read_text(encoding="utf-8"))
    go = parse_mountinfo(args.go.read_text(encoding="utf-8"))
    report = compare_records(rust, go)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if not report["identity_match"]:
        raise SystemExit("postgres_storage_identity_mismatch")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
