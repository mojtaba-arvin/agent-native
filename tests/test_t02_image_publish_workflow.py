from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/t02-image.yml"


class T02ImagePublishWorkflowTests(unittest.TestCase):
    def setUp(self):
        lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
        start = lines.index("  publish-image:")
        self.publish_job = "\n".join(lines[start:])

    def test_publish_job_checks_out_exact_source_before_creating_release(self):
        checkout = self.publish_job.index("- name: Checkout exact source for immutable release")
        release = self.publish_job.index("gh release create")
        self.assertLess(checkout, release)
        self.assertIn("ref: ${{ github.sha }}", self.publish_job)
        self.assertIn("fetch-depth: 0", self.publish_job)
        self.assertIn('test "$(git rev-parse HEAD)" = "$GITHUB_SHA"', self.publish_job)

    def test_release_keeps_immutable_image_lock_sbom_and_benchmark_prohibition(self):
        self.assertIn("t02-image-lock.json", self.publish_job)
        self.assertIn("t02-sbom.spdx.json", self.publish_job)
        self.assertIn('gh release create "t02-image-$SOURCE_SHA" --target "$SOURCE_SHA"', self.publish_job)
        self.assertIn("does not authorize or contain capacity benchmark results", self.publish_job)


if __name__ == "__main__":
    unittest.main()
