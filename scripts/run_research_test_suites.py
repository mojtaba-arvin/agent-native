#!/usr/bin/env python3
"""Run Python research tests without misclassifying native Go/Rust tests."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def classify_changed_paths(paths: list[str]) -> tuple[list[str], list[str]]:
    """Return Python unittest roots and native-language files handled by native CI."""
    python_paths = []
    native_paths = []
    for value in paths:
        path = Path(value)
        name = path.name
        if path.suffix == ".py" and (
            name.startswith("test_")
            or name.endswith("_test.py")
            or value.startswith("tests/")
            or "/tests/" in value
        ):
            python_paths.append(value)
        elif (
            name.endswith(("_test.go", "_test.rs"))
            or ("/go/" in value and path.suffix == ".go")
            or ("/rust/" in value and path.suffix == ".rs")
            or ("/beam/" in value and path.suffix in {".ex", ".exs"})
        ):
            native_paths.append(value)

    roots = sorted({str(Path(value).parent) for value in python_paths})
    native = sorted(set(native_paths))
    if not roots and not native:
        raise ValueError("No changed Python test or native-language source/test files are present at the PR head.")
    return roots, native


def run(context_path: Path, repository_root: Path = Path.cwd()) -> int:
    context = json.loads(context_path.read_text(encoding="utf-8"))
    roots, native = classify_changed_paths(context.get("changed_paths", []))
    if native:
        print("Native-language files are covered by the repository's native build/test workflows:")
        for value in native:
            print(f"  {value}")
    result = 0
    for root in roots:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "unittest",
                "discover",
                "-s",
                str(repository_root / root),
                "-p",
                "test*.py",
                "-v",
            ],
            check=False,
            cwd=repository_root,
        )
        result = max(result, completed.returncode)
    if not roots:
        print("No Python test roots; native CI owns the changed language-specific tests.")
    return result


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: run_research_test_suites.py CONTEXT.json", file=sys.stderr)
        return 2
    try:
        return run(Path(sys.argv[1]))
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
