from __future__ import annotations

import subprocess
import unittest
from unittest.mock import Mock

from experiments.e002.t16.release_discovery import evidence_asset_url

SHA = "a" * 40
OTHER_SHA = "b" * 40
RUN = "20261125T103415Z-bb3261bf"


class EvidenceAssetDiscoveryTests(unittest.TestCase):
    def test_lightweight_tag_is_bound_to_exact_source_sha(self):
        run_git = Mock(return_value=subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout=f"{SHA}\trefs/tags/t16-run-{RUN}\n", stderr=""
        ))

        url = evidence_asset_url("mojtaba-arvin/agent-native", SHA, run_git)

        self.assertEqual(
            url,
            f"https://github.com/mojtaba-arvin/agent-native/releases/download/"
            f"t16-run-{RUN}/t16-evidence-{RUN}.tar.gz",
        )
        args, kwargs = run_git.call_args
        self.assertEqual(args[0][:3], ["git", "ls-remote", "--tags"])
        self.assertEqual(args[0][-1], "refs/tags/t16-run-*")
        self.assertTrue(kwargs["check"])
        self.assertTrue(kwargs["capture_output"])
        self.assertEqual(kwargs["timeout"], 60)

    def test_annotated_tag_uses_peeled_commit_not_tag_object(self):
        output = (
            f"{OTHER_SHA}\trefs/tags/t16-run-{RUN}\n"
            f"{SHA}\trefs/tags/t16-run-{RUN}^{{}}\n"
        )
        run_git = Mock(return_value=subprocess.CompletedProcess(
            args=[], returncode=0, stdout=output, stderr=""
        ))

        self.assertIn(f"/t16-run-{RUN}/", evidence_asset_url(
            "mojtaba-arvin/agent-native", SHA, run_git
        ))

    def test_mismatched_source_sha_is_rejected(self):
        run_git = Mock(return_value=subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout=f"{OTHER_SHA}\trefs/tags/t16-run-{RUN}\n", stderr=""
        ))
        with self.assertRaisesRegex(LookupError, "no T16 evidence tag"):
            evidence_asset_url("mojtaba-arvin/agent-native", SHA, run_git)

    def test_malformed_run_identifier_is_ignored(self):
        run_git = Mock(return_value=subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout=f"{SHA}\trefs/tags/t16-run-not-a-run-id\n", stderr=""
        ))
        with self.assertRaises(LookupError):
            evidence_asset_url("mojtaba-arvin/agent-native", SHA, run_git)

    def test_empty_or_malformed_ls_remote_output_fails_closed(self):
        for output in ("", "not-a-ref\n", f"bad-sha\trefs/tags/t16-run-{RUN}\n"):
            with self.subTest(output=output):
                run_git = Mock(return_value=subprocess.CompletedProcess(
                    args=[], returncode=0, stdout=output, stderr=""
                ))
                with self.assertRaises(LookupError):
                    evidence_asset_url("mojtaba-arvin/agent-native", SHA, run_git)

    def test_git_failure_is_reported_without_rest_fallback(self):
        run_git = Mock(side_effect=subprocess.CalledProcessError(128, ["git", "ls-remote"]))
        with self.assertRaisesRegex(RuntimeError, "could not list public T16 evidence tags"):
            evidence_asset_url("mojtaba-arvin/agent-native", SHA, run_git)

    def test_newest_matching_run_is_selected_deterministically(self):
        older = "20261124T103415Z-aaaaaaaa"
        newer = "20261125T103415Z-bbbbbbbb"
        output = (
            f"{SHA}\\trefs/tags/t16-run-{older}\\n"
            f"{SHA}\\trefs/tags/t16-run-{newer}\\n"
            f"{OTHER_SHA}\\trefs/tags/t16-run-20261126T103415Z-cccccccc\\n"
        )
        run_git = Mock(return_value=subprocess.CompletedProcess(
            args=[], returncode=0, stdout=output, stderr=""
        ))

        url = evidence_asset_url("mojtaba-arvin/agent-native", SHA, run_git)

        self.assertIn(f"/t16-run-{newer}/t16-evidence-{newer}.tar.gz", url)

    def test_invalid_repository_and_sha_are_rejected_before_network(self):
        run_git = Mock()
        with self.assertRaises(ValueError):
            evidence_asset_url("https://evil.example/owner/repo", SHA, run_git)
        with self.assertRaises(ValueError):
            evidence_asset_url("mojtaba-arvin/agent-native", "not-a-sha", run_git)
        run_git.assert_not_called()


if __name__ == "__main__":
    unittest.main()
