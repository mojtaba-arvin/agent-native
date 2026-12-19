from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "docs" / "operations" / "verified-command-execution.md"
T02_README = ROOT / "experiments" / "e002" / "t02" / "README.md"


class VerifiedCommandExecutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = POLICY.read_text(encoding="utf-8")
        cls.t02_readme = T02_README.read_text(encoding="utf-8")

    def test_policy_requires_live_exact_revision_path_verification(self):
        for phrase in (
            "exact repository, path, and revision",
            "full commit SHA",
            "verify the exact",
            "complete script",
            "Do not infer a filename",
        ):
            self.assertIn(phrase, self.policy)

    def test_policy_requires_effect_classification_and_fail_closed_404(self):
        for phrase in (
            "Classify effects",
            "preflight-only",
            "On HTTP 404, stop",
            "do not provide an executable command",
            "checksum proves byte identity",
        ):
            self.assertIn(phrase, self.policy)

    def test_t02_launcher_path_exists_and_is_pinned_to_full_sha(self):
        launcher = ROOT / "experiments" / "e002" / "t02" / "install-t02-host.sh"
        self.assertTrue(launcher.is_file())
        urls = re.findall(
            r"https://raw\.githubusercontent\.com/mojtaba-arvin/agent-native/([0-9a-f]{40})/([^\s)]+)",
            self.t02_readme,
        )
        self.assertTrue(urls, "T02 README must contain a full-SHA raw GitHub URL")
        self.assertIn(
            ("621c22a1a552203d4505f57dbb7269aec975ee82", "experiments/e002/t02/install-t02-host.sh"),
            urls,
        )
        self.assertNotIn("install-host-preflight.sh", self.t02_readme)

    def test_t02_documentation_does_not_mislabel_full_launcher_as_preflight_only(self):
        self.assertIn("run-t02-complete.sh", self.t02_readme)
        self.assertIn("measured ten-pair cohort", self.t02_readme)
        self.assertIn("exact preregistration SHA", self.t02_readme)


if __name__ == "__main__":
    unittest.main(verbosity=2)
