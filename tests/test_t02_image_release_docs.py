"""Contract tests for the published T02 release record in the operator guide."""

from pathlib import Path
import unittest


DOC = Path(__file__).resolve().parents[1] / "docs" / "T02_CONTROLLED_BENCHMARK.md"
CONTENT = DOC.read_text(encoding="utf-8")


class T02ImageReleaseDocumentationTests(unittest.TestCase):
    def test_exact_image_and_source_are_pinned(self):
        self.assertIn("cb899f3e1ceb6371141cedfa6b5848c1af62fb04", CONTENT)
        self.assertIn(
            "ghcr.io/mojtaba-arvin/agent-native-t02@sha256:"
            "fd1044f13f78d8ee6b6919dc632848fb1e356cf883b7f03296820a14f6cb6143",
            CONTENT,
        )
        self.assertIn("t02-image-cb899f3e1ceb6371141cedfa6b5848c1af62fb04", CONTENT)

    def test_matching_launcher_and_provenance_are_recorded(self):
        self.assertIn("t02-host-launcher-cb899f3e1ceb6371141cedfa6b5848c1af62fb04", CONTENT)
        self.assertIn("attestations/86892425", CONTENT)
        self.assertIn("actions/runs/51849137390", CONTENT)
        self.assertIn("actions/runs/51848875783", CONTENT)
        self.assertIn("github-agent-gateway/issues/16569", CONTENT)

    def test_publication_does_not_rewrite_or_authorize_a_cohort(self):
        self.assertIn("December 20 historical cohort", CONTENT)
        self.assertIn("does not", CONTENT)
        self.assertIn("authorize a new controlled-host run", CONTENT)
        self.assertIn("separate explicit authorization", CONTENT)

    def test_measured_launcher_remains_an_explicit_separate_action(self):
        self.assertIn("./run-t02-complete.sh", CONTENT)
        self.assertIn("Running this command is the explicit start of a new cohort", CONTENT)
        self.assertIn("separately authorized", CONTENT)


if __name__ == "__main__":
    unittest.main()
