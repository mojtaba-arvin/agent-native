#!/usr/bin/env python3
"""Install the optional Agent Native commit-msg hook into this Git worktree."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--git-path", "hooks/commit-msg"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"ERROR: unable to locate Git hooks directory: {error}", file=sys.stderr)
        return 2
    destination = Path(result.stdout.strip())
    if not destination.is_absolute():
        destination = root / destination
    source = root / "scripts" / "commit-msg-hook.sh"
    if destination.exists():
        existing = destination.read_text(encoding="utf-8")
        if "agent-native-commit-message-hook" in existing:
            print(f"Agent Native commit-msg hook already installed: {destination}")
            return 0
        print(
            f"ERROR: existing hook will not be overwritten: {destination}. "
            "Integrate scripts/commit-msg-hook.sh manually.",
            file=sys.stderr,
        )
        return 1
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    destination.chmod(0o755)
    print(f"Installed commit-msg hook: {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
