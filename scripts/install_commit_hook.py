#!/usr/bin/env python3
"""Install the optional Agent Native commit-msg hook into a Git worktree."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def install_hook(root: Path) -> tuple[int, Path, str]:
    root = root.resolve()
    source = root / "scripts" / "commit-msg-hook.sh"
    if not source.is_file():
        return 2, root / ".git/hooks/commit-msg", "hook source is missing"
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--git-path", "hooks/commit-msg"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        return 2, root / ".git/hooks/commit-msg", f"unable to locate Git hooks directory: {error}"
    destination = Path(result.stdout.strip())
    if not destination.is_absolute():
        destination = root / destination
    if destination.exists():
        try:
            existing = destination.read_text(encoding="utf-8")
        except OSError as error:
            return 2, destination, f"unable to inspect existing hook: {error}"
        if "agent-native-commit-message-hook" in existing:
            return 0, destination, "already installed"
        return 1, destination, "existing hook will not be overwritten; integrate scripts/commit-msg-hook.sh manually"
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        destination.chmod(0o755)
    except OSError as error:
        return 2, destination, f"unable to install hook: {error}"
    return 0, destination, "installed"


def main() -> int:
    code, destination, message = install_hook(Path(__file__).resolve().parents[1])
    if code == 0:
        print(f"{message}: {destination}")
    else:
        print(f"ERROR: {message}: {destination}", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
