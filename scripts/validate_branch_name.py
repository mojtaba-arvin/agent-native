#!/usr/bin/env python3
"""Validate the canonical human-authored Git branch naming contract."""

from __future__ import annotations

import argparse
import re
import sys

BRANCH_NAME_PATTERN = re.compile(
    r"^(main|(feat|fix|test|docs|refactor|perf|ci|build|chore|audit|quality)/"
    r"issue-[0-9]+-[a-z0-9]+(-[a-z0-9]+)*)$"
)
WORK_EXECUTION_BRANCH_PATTERN = re.compile(r"^work/issue-[1-9][0-9]*-execution$")


def is_valid_branch_name(branch_name: str) -> bool:
    """Return whether branch_name matches the issue-slug or canonical work contract."""
    return (
        BRANCH_NAME_PATTERN.fullmatch(branch_name) is not None
        or WORK_EXECUTION_BRANCH_PATTERN.fullmatch(branch_name) is not None
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("branch_name", help="full Git branch name to validate")
    args = parser.parse_args()
    if is_valid_branch_name(args.branch_name):
        print(f"valid branch name: {args.branch_name}")
        return 0
    print(
        "invalid branch name: expected 'main', "
        "'work/issue-<number>-execution', or "
        "'<feat|fix|test|docs|refactor|perf|ci|build|chore|audit|quality>/"
        "issue-<number>-<lowercase-kebab-slug>'",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
