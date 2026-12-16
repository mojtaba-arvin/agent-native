"""Tests for the canonical human-authored branch naming contract."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

from validate_branch_name import is_valid_branch_name

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_branch_name.py"


class BranchNamePolicyTests(unittest.TestCase):
    def test_main_is_the_only_human_exception(self) -> None:
        self.assertTrue(is_valid_branch_name("main"))
        self.assertFalse(is_valid_branch_name("master"))
        self.assertFalse(is_valid_branch_name("develop"))

    def test_every_allowed_type_accepts_issue_linked_kebab_slug(self) -> None:
        for prefix in (
            "feat", "fix", "test", "docs", "refactor", "perf",
            "ci", "build", "chore", "audit", "quality",
        ):
            with self.subTest(prefix=prefix):
                self.assertTrue(
                    is_valid_branch_name(f"{prefix}/issue-123-add-audio-ingestion")
                )

    def test_accepts_only_the_canonical_issue_execution_branch(self) -> None:
        self.assertTrue(is_valid_branch_name("work/issue-858-execution"))

    def test_accepts_canonical_execution_branch_for_multiple_issue_numbers(self) -> None:
        for number in (1, 858, 926, 100000):
            with self.subTest(number=number):
                self.assertTrue(is_valid_branch_name(f"work/issue-{number}-execution"))

    def test_rejects_malformed_work_execution_branches(self) -> None:
        for name in (
            "work/issue-0-execution",
            "work/issue-01-execution",
            "work/issue-858",
            "work/issue-858-bootstrap",
            "work/issue-x-execution",
            "work/issue-858-execution/extra",
            "work/issue-858-execution\n",
            "work/issue-858-new-feature",
        ):
            with self.subTest(name=repr(name)):
                self.assertFalse(is_valid_branch_name(name))

    def test_rejects_missing_issue_or_slug(self) -> None:
        for name in (
            "feat/add-audio-ingestion",
            "feat/issue-add-audio-ingestion",
            "feat/issue-123",
            "feat/issue-123-",
            "feat/issue--add-audio-ingestion",
        ):
            with self.subTest(name=name):
                self.assertFalse(is_valid_branch_name(name))

    def test_rejects_unsupported_and_legacy_prefixes(self) -> None:
        for name in (
            "feature/issue-123-new-feature",
            "agent/issue-123-new-feature",
            "task/issue-123-new-feature",
            "acceptance/issue-123-new-feature",
            "release/issue-123-new-feature",
            "dependabot/issue-123-bump-package",
        ):
            with self.subTest(name=name):
                self.assertFalse(is_valid_branch_name(name))

    def test_rejects_uppercase_underscores_spaces_and_bad_separators(self) -> None:
        for name in (
            "Feat/issue-123-new-feature",
            "feat/issue-123-New-Feature",
            "feat/issue-123-new_feature",
            "feat/issue-123-new feature",
            "feat/issue-123--new-feature",
            "feat/issue-123-new-feature-",
            "feat/issue-123--new",
        ):
            with self.subTest(name=name):
                self.assertFalse(is_valid_branch_name(name))

    def test_rejects_extra_segments_whitespace_and_newlines(self) -> None:
        for name in (
            "feat/issue-123-new-feature/extra",
            "feat//issue-123-new-feature",
            " feat/issue-123-new-feature",
            "feat/issue-123-new-feature ",
            "feat/issue-123-new-feature\n",
            "feat/issue-123-new-feature\nmain",
        ):
            with self.subTest(name=repr(name)):
                self.assertFalse(is_valid_branch_name(name))

    def test_cli_exit_codes_and_diagnostics(self) -> None:
        good = subprocess.run(
            [sys.executable, str(SCRIPT), "fix/issue-124-handle-empty-input"],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(good.returncode, 0)
        self.assertIn("valid branch name", good.stdout)

        work = subprocess.run(
            [sys.executable, str(SCRIPT), "work/issue-858-execution"],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(work.returncode, 0)
        self.assertIn("valid branch name", work.stdout)

        bad = subprocess.run(
            [sys.executable, str(SCRIPT), "fix/handle-empty-input"],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(bad.returncode, 1)
        self.assertIn("invalid branch name", bad.stderr)


if __name__ == "__main__":
    unittest.main()
