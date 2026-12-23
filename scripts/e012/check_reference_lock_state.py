from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


ROOT = Path("experiments/e012/reference-apps")
LOCK_PATHS = (
    ROOT / "django/requirements.lock",
    ROOT / "fastapi/requirements.lock",
    ROOT / "rails/Gemfile.lock",
    ROOT / "nestjs/package-lock.json",
    ROOT / "aspnet-core/packages.lock.json",
    ROOT / "images.lock.json",
)


def tracked(path: Path) -> bool:
    return subprocess.run(
        ["git", "ls-files", "--error-unmatch", str(path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    ).returncode == 0


def main() -> int:
    missing = [str(path) for path in LOCK_PATHS if not path.is_file() or not tracked(path)]
    output = os.environ.get("GITHUB_OUTPUT")

    if missing:
        ready = "false"
        print("Lock generation completed, but these artifacts are not committed:")
        for path in missing:
            print(f"- {path}")
    else:
        lock = json.loads((ROOT / "images.lock.json").read_text(encoding="utf-8"))
        if lock.get("schema_version") != 1 or lock.get("platform") != "linux/amd64":
            raise SystemExit("unsupported image lock schema/platform")
        for name in ("postgres", "python", "ruby", "node", "dotnet-sdk", "dotnet-aspnet"):
            image = lock.get("images", {}).get(name, {})
            if "@sha256:" not in image.get("ref", ""):
                raise SystemExit(f"missing immutable image ref: {name}")
        for path in LOCK_PATHS:
            result = subprocess.run(["git", "diff", "--exit-code", "--", str(path)], check=False)
            if result.returncode:
                raise SystemExit(f"generated lock differs from committed file: {path}")
        ready = "true"
        print("All dependency lockfiles and immutable image digests are committed and unchanged.")

    if output:
        with Path(output).open("a", encoding="utf-8") as handle:
            handle.write(f"lock_ready={ready}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
