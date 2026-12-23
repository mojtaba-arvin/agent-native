#!/usr/bin/env python3
"""Run Python research tests without misclassifying native Go/Rust tests.

Each test root runs in a fresh interpreter. If the repository has an installable
src/agent_native package, create an isolated venv that inherits preinstalled
system test tools, install the project editable without runtime dependencies,
and use that venv for every suite. The package is also preloaded before unittest
discovery adds a test directory to sys.path, preventing a same-named prototype
module from shadowing the package.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path


_BOOTSTRAP = r"""
import importlib
import sys
import unittest
from pathlib import Path

repository_root = Path(sys.argv[1]).resolve()
start_dir = (repository_root / sys.argv[2]).resolve()
source_root = repository_root / "src"
package_root = source_root / "agent_native"

if package_root.is_dir():
    sys.path.insert(0, str(source_root))
    package = importlib.import_module("agent_native")
    package_file = Path(package.__file__).resolve()
    if not package_file.is_relative_to(package_root.resolve()):
        raise ImportError(
            "agent_native resolved outside the installable src package: "
            + str(package_file)
        )

sys.path.insert(0, str(start_dir))
top_level_dir = repository_root if (start_dir / "__init__.py").is_file() else start_dir
suite = unittest.defaultTestLoader.discover(
    start_dir=str(start_dir),
    pattern="test*.py",
    top_level_dir=str(top_level_dir),
)
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
"""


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


def _run_roots(
    roots: list[str],
    repository_root: Path,
    python_executable: str,
) -> int:
    result = 0
    for root in roots:
        completed = subprocess.run(
            [
                python_executable,
                "-c",
                _BOOTSTRAP,
                str(repository_root),
                root,
            ],
            check=False,
            cwd=repository_root,
        )
        result = max(result, completed.returncode)
    if not roots:
        print("No Python test roots; native CI owns the changed language-specific tests.")
    return result


def run(context_path: Path, repository_root: Path = Path.cwd()) -> int:
    repository_root = repository_root.resolve()
    context = json.loads(context_path.read_text(encoding="utf-8"))
    roots, native = classify_changed_paths(context.get("changed_paths", []))
    if native:
        print("Native-language files are covered by the repository's native build/test workflows:")
        for value in native:
            print(f"  {value}")

    package_root = repository_root / "src" / "agent_native"
    if package_root.is_dir() and (repository_root / "pyproject.toml").is_file():
        with tempfile.TemporaryDirectory(prefix="agent-native-research-") as environment:
            venv.EnvBuilder(with_pip=True, system_site_packages=True).create(environment)
            python_executable = Path(environment) / (
                "Scripts/python.exe" if os.name == "nt" else "bin/python"
            )
            installed = subprocess.run(
                [
                    str(python_executable),
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--no-deps",
                    "-e",
                    str(repository_root),
                ],
                check=False,
                cwd=repository_root,
            )
            if installed.returncode:
                return installed.returncode
            return _run_roots(roots, repository_root, str(python_executable))

    return _run_roots(roots, repository_root, sys.executable)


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
