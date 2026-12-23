from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path


DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")


def resolve(tag: str, platform: str) -> dict[str, str]:
    subprocess.run(
        ["docker", "pull", "--platform", platform, tag],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    repository_digest = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{index .RepoDigests 0}}", tag],
        text=True,
    ).strip()
    if "@" not in repository_digest:
        raise RuntimeError(f"docker did not return an immutable digest for {tag}")
    digest = repository_digest.rsplit("@", 1)[1]
    if not DIGEST_RE.fullmatch(digest):
        raise RuntimeError(f"invalid image digest for {tag}: {digest}")
    return {"tag": tag, "digest": digest, "ref": f"{tag}@{digest}"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tags",
        default="experiments/e012/reference-apps/image-tags.json",
    )
    parser.add_argument(
        "--output",
        default="experiments/e012/reference-apps/images.lock.json",
    )
    args = parser.parse_args()

    tag_data = json.loads(Path(args.tags).read_text(encoding="utf-8"))
    platform = tag_data["platform"]
    images = {
        name: resolve(tag, platform)
        for name, tag in sorted(tag_data["images"].items())
    }
    lock = {
        "schema_version": 1,
        "platform": platform,
        "images": images,
    }
    Path(args.output).write_text(
        json.dumps(lock, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
