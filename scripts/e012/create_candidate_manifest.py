from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path


ROOT = Path("experiments/e012/reference-apps")
CANDIDATES = {
    "django": {"lock": "django/requirements.lock", "base_image": "python"},
    "fastapi": {"lock": "fastapi/requirements.lock", "base_image": "python"},
    "rails": {"lock": "rails/Gemfile.lock", "base_image": "ruby"},
    "nestjs": {"lock": "nestjs/package-lock.json", "base_image": "node"},
    "aspnet-core": {
        "lock": "aspnet-core/packages.lock.json",
        "base_image": "dotnet-aspnet",
        "build_image": "dotnet-sdk",
    },
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True, choices=sorted(CANDIDATES))
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    candidate = args.candidate
    spec = CANDIDATES[candidate]
    versions = json.loads((ROOT / "versions.json").read_text(encoding="utf-8"))
    image_lock_path = ROOT / "images.lock.json"
    image_lock = json.loads(image_lock_path.read_text(encoding="utf-8"))
    record = versions["candidates"][candidate]
    lock_path = ROOT / spec["lock"]
    schema_paths = (
        ROOT / "schema/001_reference_contract.sql",
        ROOT / "schema/002_optional_description.sql",
    )
    base_image = image_lock["images"][spec["base_image"]]
    database_image = image_lock["images"]["postgres"]

    source_sha = os.environ.get("GITHUB_SHA")
    if not source_sha:
        raise SystemExit("GITHUB_SHA is required to produce a reproducibility manifest")

    manifest = {
        "schema_version": 1,
        "evidence_status": "prepared",
        "candidate": candidate,
        "source_sha": source_sha,
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "platform": image_lock["platform"],
        "runtime": record["runtime"],
        "framework": record["framework"],
        "dependency_lock": {
            "path": str(lock_path),
            "sha256": sha256(lock_path),
        },
        "schema_migrations": [
            {"path": str(path), "sha256": sha256(path)}
            for path in schema_paths
        ],
        "image_lock_sha256": sha256(image_lock_path),
        "images": {
            "application": {
                "tag": base_image["tag"],
                "digest": base_image["digest"],
                "ref": base_image["ref"],
            },
            "build": (
                {
                    "tag": image_lock["images"][spec["build_image"]]["tag"],
                    "digest": image_lock["images"][spec["build_image"]]["digest"],
                    "ref": image_lock["images"][spec["build_image"]]["ref"],
                }
                if "build_image" in spec else None
            ),
            "database": {
                "tag": database_image["tag"],
                "digest": database_image["digest"],
                "ref": database_image["ref"],
            },
        },
    }

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
