from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.check_commit_message import validate_message, validate_payload
from scripts.install_commit_hook import install_hook


def record(sha: str, message: str, authored_at: str) -> dict:
    return {"sha": sha, "message": message, "authored_at": authored_at}


class CommitMessageValidationTests(unittest.TestCase):
    def test_valid_subjects_with_and_without_scope(self):
        for subject in (
            "feat(sdk): add adaptive route selection",
            "docs: clarify the evidence boundary",
            "test(m3-007): verify immutable model-lock metadata",
            "merge: synchronize a deliberately diverged integration base",
            "revert: restore the previous request contract",
            "style(cli): format output consistently",
        ):
            with self.subTest(subject=subject):
                self.assertEqual(validate_message(subject), [])

    def test_rejects_unknown_type_and_uppercase_scope(self):
        self.assertTrue(validate_message("update(api): add a field"))
        self.assertTrue(validate_message("fix(E009): preserve deadline"))

    def test_rejects_missing_separator_empty_summary_and_trailing_period(self):
        for subject in ("fix(api):", "fix(api) add a field", "fix(api): add a field."):
            with self.subTest(subject=subject):
                self.assertTrue(validate_message(subject))

    def test_rejects_subject_over_100_characters(self):
        self.assertTrue(validate_message("docs: " + "x" * 95))

    def test_breaking_change_requires_nonempty_footer_after_blank_line(self):
        self.assertEqual(
            validate_message("feat(api)!: remove old field\n\nBREAKING CHANGE: use new field"),
            [],
        )
        self.assertTrue(validate_message("feat(api)!: remove old field"))
        self.assertTrue(validate_message("feat(api): remove old field\n\nBREAKING CHANGE: use new field"))
        self.assertTrue(validate_message("feat(api)!: remove old field\n\nBREAKING CHANGE:"))

    def test_invalid_pr_title_fails_even_when_all_commit_subjects_are_valid(self):
        payload = {
            "complete": True,
            "head_sha": "a" * 40,
            "title": "WIP update",
            "commits": [
                record("a" * 40, "feat(api): add a stable contract", "2026-12-01T00:01:00Z"),
            ],
        }
        errors, checked, legacy = validate_payload(payload)
        self.assertEqual(checked, 1)
        self.assertEqual(legacy, 0)
        self.assertTrue(any("PR title" in error for error in errors))

    def test_valid_title_and_all_commit_subjects_pass(self):
        payload = {
            "complete": True,
            "head_sha": "b" * 40,
            "title": "fix(e009): preserve absolute request deadline",
            "commits": [
                record("a" * 40, "feat(e009): add deadline propagation", "2026-12-01T00:01:00Z"),
                record("b" * 40, "test(e009): cover exact expiry", "2026-12-01T00:02:00Z"),
            ],
        }
        errors, checked, legacy = validate_payload(payload)
        self.assertEqual(errors, [])
        self.assertEqual(checked, 2)
        self.assertEqual(legacy, 0)

    def test_payload_validates_title_and_every_new_commit_not_only_head(self):
        payload = {
            "complete": True,
            "head_sha": "b" * 40,
            "title": "fix(e009): preserve absolute request deadline",
            "commits": [
                record("a" * 40, "feat(e009): add deadline propagation", "2026-12-01T00:01:00Z"),
                record("b" * 40, "bad subject", "2026-12-01T00:02:00Z"),
            ],
        }
        errors, checked, legacy = validate_payload(payload)
        self.assertEqual(checked, 2)
        self.assertEqual(legacy, 0)
        self.assertTrue(any("a" * 12 in error for error in errors) is False)
        self.assertTrue(any("b" * 12 in error for error in errors))

    def test_payload_grandfathers_pre_cutoff_history_but_requires_metadata(self):
        payload = {
            "complete": True,
            "head_sha": "a" * 40,
            "title": "docs: preserve historical attribution",
            "commits": [
                record("a" * 40, "Historical free form subject", "2026-11-30T23:59:59Z"),
            ],
        }
        errors, checked, legacy = validate_payload(payload)
        self.assertEqual(errors, [])
        self.assertEqual(checked, 0)
        self.assertEqual(legacy, 1)
        payload["commits"][0]["authored_at"] = None
        errors, _, _ = validate_payload(payload)
        self.assertTrue(errors)

    def test_native_hook_installs_idempotently_and_rejects_existing_hooks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "scripts").mkdir()
            shutil.copy(ROOT / "scripts" / "commit-msg-hook.sh", root / "scripts" / "commit-msg-hook.sh")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)

            code, destination, message = install_hook(root)
            self.assertEqual(code, 0)
            self.assertEqual(message, "installed")
            self.assertTrue(destination.exists())
            self.assertEqual(destination.stat().st_mode & 0o777, 0o755)

            code, destination, message = install_hook(root)
            self.assertEqual((code, message), (0, "already installed"))

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "scripts").mkdir()
            shutil.copy(ROOT / "scripts" / "commit-msg-hook.sh", root / "scripts" / "commit-msg-hook.sh")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            hooks = root / ".git" / "hooks"
            hooks.mkdir(exist_ok=True)
            destination = hooks / "commit-msg"
            destination.write_text("# existing team hook\\n", encoding="utf-8")

            code, returned, message = install_hook(root)
            self.assertEqual(code, 1)
            self.assertEqual(returned, destination)
            self.assertIn("will not be overwritten", message)
            self.assertEqual(destination.read_text(encoding="utf-8"), "# existing team hook\\n")

    def test_native_hook_blocks_invalid_message_and_accepts_valid_message(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "scripts").mkdir()
            shutil.copy(ROOT / "scripts" / "commit-msg-hook.sh", root / "scripts" / "commit-msg-hook.sh")
            shutil.copy(ROOT / "scripts" / "check_commit_message.py", root / "scripts" / "check_commit_message.py")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
            code, _, _ = install_hook(root)
            self.assertEqual(code, 0)

            invalid = subprocess.run(
                ["git", "commit", "--allow-empty", "-m", "WIP"],
                cwd=root, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("must match", invalid.stdout + invalid.stderr)

            valid = subprocess.run(
                ["git", "commit", "--allow-empty", "-m", "feat(test): add valid hook probe"],
                cwd=root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(valid.returncode, 0, valid.stdout + valid.stderr)

    def test_payload_fails_closed_on_incomplete_pagination_or_head_mismatch(self):
        payload = {
            "complete": False,
            "head_sha": "a" * 40,
            "title": "docs: preserve history",
            "commits": [record("a" * 40, "docs: preserve history", "2026-12-01T00:00:00Z")],
        }
        self.assertTrue(validate_payload(payload)[0])
        payload["complete"] = True
        payload["commits"][-1]["sha"] = "b" * 40
        self.assertTrue(validate_payload(payload)[0])


if __name__ == "__main__":
    unittest.main()
