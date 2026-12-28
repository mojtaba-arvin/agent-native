#!/usr/bin/env python3
"""Run the protected evaluator entrypoint without forwarding raw logs to the host.

The wrapper lives inside the evaluator container. Child stdout/stderr are kept
on the private tmpfs; only a bounded failure code may be written to the public
output mount when the child exits before producing its own failure attestation.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Sequence

ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = ROOT / "scripts" / "m3_evaluator_container_entrypoint.py"
PUBLIC_OUTPUT = Path("/public-output")
PRIVATE_LOGS = Path("/private-logs")
ERROR_CODE = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")


def _valid_failure(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    return (
        isinstance(payload, dict)
        and payload.get("schema_version") == 1
        and payload.get("status") == "failed"
        and isinstance(payload.get("error_code"), str)
        and bool(ERROR_CODE.fullmatch(payload["error_code"]))
    )


def _safe_failure_code(stderr_path: Path) -> str:
    """Expose only a bounded module identifier or exception class, never messages or tracebacks."""
    try:
        lines = stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "container_entrypoint_failed_before_attestation"
    for line in reversed(lines):
        candidate = line.strip()
        if not candidate:
            continue
        missing = re.match(
            r"^ModuleNotFoundError: No module named '([A-Za-z_][A-Za-z0-9_.]*)'\\Z",
            candidate,
        ) or re.match(
            r'^ModuleNotFoundError: No module named "([A-Za-z_][A-Za-z0-9_.]*)"\\Z',
            candidate,
        )
        if missing:
            return f"container_missing_dependency:{missing.group(1)}"
        match = re.match(r"^([A-Za-z][A-Za-z0-9_]{0,63}):", candidate)
        if match and match.group(1).endswith(("Error", "Exception")):
            return f"container_python_exception:{match.group(1)}"
        if candidate.startswith("SystemExit:"):
            return "container_python_system_exit"
        break
    return "container_entrypoint_failed_before_attestation"


def _write_failure(output_dir: Path, error_code: str) -> bool:
    if output_dir.is_symlink() or not output_dir.is_dir():
        return False
    failure_path = output_dir / "failure.json"
    if failure_path.is_symlink():
        return False
    if _valid_failure(failure_path):
        return True
    if not ERROR_CODE.fullmatch(error_code):
        error_code = "container_failure_attestation_invalid"
    payload = {
        "schema_version": 1,
        "status": "failed",
        "error_code": error_code,
    }
    try:
        failure_path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        failure_path.chmod(0o600)
    except OSError:
        return False
    return True


def run_entrypoint(
    argv: Sequence[str],
    *,
    root: Path = ROOT,
    output_dir: Path = PUBLIC_OUTPUT,
    private_log_dir: Path = PRIVATE_LOGS,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int:
    if (
        output_dir.is_symlink() or not output_dir.is_dir()
        or private_log_dir.is_symlink() or not private_log_dir.is_dir()
    ):
        _write_failure(output_dir, "container_mount_invalid")
        return 125

    stdout_path = private_log_dir / "entrypoint.stdout"
    stderr_path = private_log_dir / "entrypoint.stderr"
    if any(path.exists() or path.is_symlink() for path in (stdout_path, stderr_path)):
        _write_failure(output_dir, "container_private_log_collision")
        return 125

    try:
        with stdout_path.open("xb") as stdout_file, stderr_path.open("xb") as stderr_file:
            stdout_path.chmod(0o600)
            stderr_path.chmod(0o600)
            result = runner(
                [sys.executable, str(root / "scripts" / "m3_evaluator_container_entrypoint.py"), *argv],
                cwd=root,
                stdout=stdout_file,
                stderr=stderr_file,
                check=False,
            )
    except OSError:
        _write_failure(output_dir, "container_entrypoint_spawn_failed")
        return 125

    if result.returncode != 0 and not _valid_failure(output_dir / "failure.json"):
        _write_failure(output_dir, _safe_failure_code(stderr_path))
    return int(result.returncode)


def main(argv: Sequence[str] | None = None) -> int:
    return run_entrypoint(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
,
            candidate,
        )
        if missing:
            return f"container_missing_dependency:{missing.group(1)}"
        match = re.match(r"^([A-Za-z][A-Za-z0-9_]{0,63}):", candidate)
        if match and match.group(1).endswith(("Error", "Exception")):
            return f"container_python_exception:{match.group(1)}"
        if candidate.startswith("SystemExit:"):
            return "container_python_system_exit"
        break
    return "container_entrypoint_failed_before_attestation"


def _write_failure(output_dir: Path, error_code: str) -> bool:
    if output_dir.is_symlink() or not output_dir.is_dir():
        return False
    failure_path = output_dir / "failure.json"
    if failure_path.is_symlink():
        return False
    if _valid_failure(failure_path):
        return True
    if not ERROR_CODE.fullmatch(error_code):
        error_code = "container_failure_attestation_invalid"
    payload = {
        "schema_version": 1,
        "status": "failed",
        "error_code": error_code,
    }
    try:
        failure_path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        failure_path.chmod(0o600)
    except OSError:
        return False
    return True


def run_entrypoint(
    argv: Sequence[str],
    *,
    root: Path = ROOT,
    output_dir: Path = PUBLIC_OUTPUT,
    private_log_dir: Path = PRIVATE_LOGS,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int:
    if (
        output_dir.is_symlink() or not output_dir.is_dir()
        or private_log_dir.is_symlink() or not private_log_dir.is_dir()
    ):
        _write_failure(output_dir, "container_mount_invalid")
        return 125

    stdout_path = private_log_dir / "entrypoint.stdout"
    stderr_path = private_log_dir / "entrypoint.stderr"
    if any(path.exists() or path.is_symlink() for path in (stdout_path, stderr_path)):
        _write_failure(output_dir, "container_private_log_collision")
        return 125

    try:
        with stdout_path.open("xb") as stdout_file, stderr_path.open("xb") as stderr_file:
            stdout_path.chmod(0o600)
            stderr_path.chmod(0o600)
            result = runner(
                [sys.executable, str(root / "scripts" / "m3_evaluator_container_entrypoint.py"), *argv],
                cwd=root,
                stdout=stdout_file,
                stderr=stderr_file,
                check=False,
            )
    except OSError:
        _write_failure(output_dir, "container_entrypoint_spawn_failed")
        return 125

    if result.returncode != 0 and not _valid_failure(output_dir / "failure.json"):
        _write_failure(output_dir, _safe_failure_code(stderr_path))
    return int(result.returncode)


def main(argv: Sequence[str] | None = None) -> int:
    return run_entrypoint(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
