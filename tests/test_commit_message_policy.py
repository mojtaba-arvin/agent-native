from __future__ import annotations

import copy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.check_commit_message import validate_message, validate_payload
from scripts.check_commit_identity import AUTO_LABEL, GATEWAY_LOGIN, GATEWAY_ACCOUNT_ID, MARKER
from scripts.install_commit_hook import install_hook


def record(sha: str, message: str, authored_at: str) -> dict:
    return {"sha": sha, "message": message, "authored_at": authored_at}



def gateway_commit(sha: str, first_parent: str, second_parent: str) -> dict:
    return {
        "sha": sha,
        "commit": {
            "message": "Merge branch 'research/reboot-core' into docs/issue-13-document-protocol-adapters",
            "author": {
                "name": GATEWAY_LOGIN,
                "email": "365439602+mojtaba-repository-automation[bot]@users.noreply.github.com",
                "date": "2026-12-16T02:00:00Z",
            },
            "committer": {
                "name": "GitHub",
                "email": "noreply@github.com",
                "date": "2026-12-16T02:00:00Z",
            },
        },
        "author": {"login": GATEWAY_LOGIN, "id": GATEWAY_ACCOUNT_ID, "type": "Bot"},
        "committer": {"login": "web-flow", "type": "User"},
        "parents": [{"sha": first_parent}, {"sha": second_parent}],
    }


def gateway_payload() -> dict:
    base_1, base_2, base_3 = "1" * 40, "2" * 40, "3" * 40
    human_sha, update_1, update_2, update_3 = "4" * 40, "5" * 40, "6" * 40, "7" * 40
    human = {
        "sha": human_sha,
        "commit": {
            "message": "docs: add protocol adapter notes",
            "author": {
                "name": "Mojtaba Arvin",
                "email": "m.arvin@live.com",
                "date": "2026-12-16T01:59:00Z",
            },
            "committer": {
                "name": "Mojtaba Arvin",
                "email": "m.arvin@live.com",
                "date": "2026-12-16T01:59:00Z",
            },
        },
        "author": {"login": "mojtaba-arvin", "type": "User"},
        "committer": {"login": "mojtaba-arvin", "type": "User"},
        "parents": [{"sha": "0" * 40}],
    }
    commits = [
        human,
        gateway_commit(update_1, human_sha, base_1),
        gateway_commit(update_2, update_1, base_2),
        gateway_commit(update_3, update_2, base_3),
    ]
    repo = {"id": 1459775151, "full_name": "mojtaba-arvin/agent-native"}
    return {
        "complete": True,
        "title": "docs: document protocol adapter contract",
        "head_sha": update_3,
        "pull_request": {
            "body": MARKER,
            "labels": [{"name": AUTO_LABEL}],
            "base": {"ref": "research/reboot-core", "sha": base_3, "repo": repo},
            "head": {
                "ref": "docs/issue-13-document-protocol-adapters",
                "sha": update_3,
                "repo": repo,
            },
        },
        "base_history_complete": True,
        "base_history_shas": [base_1, base_2, base_3],
        "commits": commits,
    }


def github_merge_payload() -> dict:
    base_sha, head_sha, merge_sha = "8" * 40, "9" * 40, "a" * 40
    repo = {"id": 1459775151, "full_name": "mojtaba-arvin/agent-native"}
    subject = "Merge pull request #934 from mojtaba-arvin/docs/issue-572-main-branch-migration"
    commit = {
        "sha": merge_sha,
        "commit": {
            "message": subject,
            "author": {
                "name": "Mojtaba Arvin",
                "email": "m.arvin@live.com",
                "date": "2026-12-16T18:00:00Z",
            },
            "committer": {
                "name": "Mojtaba Arvin",
                "email": "m.arvin@live.com",
                "date": "2026-12-16T18:00:00Z",
            },
        },
        "author": {"login": "mojtaba-arvin", "type": "User"},
        "committer": {"login": "mojtaba-arvin", "type": "User"},
        "parents": [{"sha": base_sha}, {"sha": head_sha}],
    }
    return {
        "complete": True,
        "title": "docs: align active workflows with main",
        "head_sha": merge_sha,
        "pull_request": {
            "body": "",
            "labels": [],
            "base": {"ref": "main", "sha": base_sha, "repo": repo},
            "head": {
                "ref": "docs/issue-572-main-branch-migration",
                "sha": merge_sha,
                "repo": repo,
            },
        },
        "base_history_complete": True,
        "base_history_shas": [base_sha],
        "merge_commit_evidence": [{
            "commit_sha": merge_sha,
            "pull_number": 934,
            "merge_commit_sha": merge_sha,
            "merged_at": "2026-12-16T18:01:00Z",
            "head_repo_full_name": "mojtaba-arvin/agent-native",
            "head_ref": "docs/issue-572-main-branch-migration",
            "head_sha": head_sha,
            "parent_shas": [base_sha, head_sha],
        }],
        "commits": [commit],
    }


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

    def test_only_exact_gateway_update_chain_is_exempt_from_conventional_subjects(self):
        payload = gateway_payload()
        errors, checked, legacy = validate_payload(payload)
        self.assertEqual(errors, [])
        self.assertEqual(checked, 4)
        self.assertEqual(legacy, 0)

    def test_gateway_update_without_approval_label_is_not_exempt(self):
        payload = gateway_payload()
        payload["pull_request"]["labels"] = []
        errors, _, _ = validate_payload(payload)
        self.assertTrue(any("unverified provenance" in error for error in errors))

    def test_gateway_update_without_maintainer_marker_is_not_exempt(self):
        payload = gateway_payload()
        payload["pull_request"]["body"] = ""
        errors, _, _ = validate_payload(payload)
        self.assertTrue(any("unverified provenance" in error for error in errors))

    def test_gateway_update_with_unproven_base_parent_is_not_exempt(self):
        payload = gateway_payload()
        payload["base_history_shas"].remove("2" * 40)
        errors, _, _ = validate_payload(payload)
        self.assertTrue(any("unverified provenance" in error for error in errors))

    def test_gateway_update_with_incomplete_base_history_fails_closed(self):
        payload = gateway_payload()
        payload["base_history_complete"] = False
        errors, _, _ = validate_payload(payload)
        self.assertTrue(any("base ancestry is incomplete" in error for error in errors))

    def test_verified_github_merge_commit_is_exempt_only_with_exact_merged_pr_evidence(self):
        errors, checked, legacy = validate_payload(github_merge_payload())
        self.assertEqual(errors, [])
        self.assertEqual(checked, 1)
        self.assertEqual(legacy, 0)

    def test_github_merge_commit_without_associated_merged_pr_evidence_is_rejected(self):
        payload = github_merge_payload()
        payload.pop("merge_commit_evidence")
        errors, _, _ = validate_payload(payload)
        self.assertTrue(any("subject must match" in error for error in errors))

    def test_github_merge_commit_with_wrong_head_parent_or_pr_identity_is_rejected(self):
        for mutate in (
            lambda evidence: evidence.update(head_sha="b" * 40),
            lambda evidence: evidence.update(pull_number=935),
            lambda evidence: evidence.update(head_repo_full_name="other-owner/agent-native"),
            lambda evidence: evidence.update(head_ref="other/branch"),
            lambda evidence: evidence.update(merged_at=None),
            lambda evidence: evidence.update(parent_shas=["7" * 40, "9" * 40]),
        ):
            payload = github_merge_payload()
            mutate(payload["merge_commit_evidence"][0])
            errors, _, _ = validate_payload(payload)
            with self.subTest(evidence=payload["merge_commit_evidence"][0]):
                self.assertTrue(any("subject must match" in error for error in errors))

    def test_generic_bot_merge_subject_is_not_exempt(self):
        payload = gateway_payload()
        payload["commits"][1]["author"] = {
            "login": "github-actions[bot]", "id": 41898282, "type": "Bot"
        }
        errors, _, _ = validate_payload(payload)
        self.assertTrue(any("subject must match" in error for error in errors))

    def test_gateway_update_with_wrong_parent_order_is_not_exempt(self):
        payload = gateway_payload()
        payload["commits"][2]["parents"] = [
            payload["commits"][2]["parents"][1],
            payload["commits"][2]["parents"][0],
        ]
        errors, _, _ = validate_payload(payload)
        self.assertTrue(any("unverified provenance" in error for error in errors))

    def test_gateway_update_with_quoted_destination_ref_is_not_exempt(self):
        payload = gateway_payload()
        payload["commits"][2]["commit"]["message"] = (
            "Merge branch 'research/reboot-core' into 'docs/issue-13-document-protocol-adapters'"
        )
        errors, _, _ = validate_payload(payload)
        self.assertTrue(any("unverified provenance" in error for error in errors))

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
