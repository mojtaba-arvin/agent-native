from __future__ import annotations

import json
import os
import re
from pathlib import Path


DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
ENV_NAMES = {
    "postgres": "POSTGRES_IMAGE",
    "python": "PYTHON_BASE_IMAGE",
    "ruby": "RUBY_BASE_IMAGE",
    "node": "NODE_BASE_IMAGE",
    "dotnet-sdk": "DOTNET_SDK_IMAGE",
    "dotnet-aspnet": "DOTNET_RUNTIME_IMAGE",
}


def main() -> int:
    lock_path = Path("experiments/e012/reference-apps/images.lock.json")
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    if lock.get("schema_version") != 1 or lock.get("platform") != "linux/amd64":
        raise SystemExit("unsupported E-012 image lock schema or platform")
    env_file = os.environ.get("GITHUB_ENV")
    if not env_file:
        raise SystemExit("GITHUB_ENV is required")
    with Path(env_file).open("a", encoding="utf-8") as handle:
        for image_name, env_name in ENV_NAMES.items():
            image = lock["images"].get(image_name)
            if not image or not DIGEST_RE.fullmatch(image.get("digest", "")):
                raise SystemExit(f"missing immutable digest for image {image_name}")
            expected_ref = f"{image['tag']}@{image['digest']}"
            if image.get("ref") != expected_ref:
                raise SystemExit(f"image ref/digest mismatch for {image_name}")
            handle.write(f"{env_name}={expected_ref}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
