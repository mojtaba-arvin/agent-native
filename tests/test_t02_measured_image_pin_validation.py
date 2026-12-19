from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "experiments/e002/t02/Dockerfile"
MEASURED = ROOT / "experiments/e002/t02/run-t02-measured.sh"


class T02MeasuredImagePinValidationTests(unittest.TestCase):
    def test_image_source_manifest_is_checked_only_for_source_revision(self):
        dockerfile = DOCKERFILE.read_text(encoding="utf-8")
        measured = MEASURED.read_text(encoding="utf-8")
        match = re.search(
            r"printf '\\x27(\\{[^\\n]*source_sha[^\\n]*\\})\\\\n\\x27",
            dockerfile,
        )
        self.assertIsNotNone(match, "Dockerfile must generate the embedded source manifest")
        manifest_template = match.group(1)
        self.assertIn('"source_sha"', manifest_template)
        self.assertNotIn('"image_ref"', manifest_template)
        self.assertIn(
            'if source.get("source_sha") != source_sha:',
            measured,
        )
        self.assertNotIn('source.get("image_ref")', measured)

    def test_immutable_digest_remains_bound_by_independent_pins(self):
        measured = MEASURED.read_text(encoding="utf-8")
        for expected in (
            'if probe.get("source_sha") != source_sha or probe.get("image_ref") != image_ref:',
            'if lock.get("source_sha") != source_sha or lock.get("image_ref") != image_ref:',
            'if receipt.get("source_sha") != source_sha or receipt.get("image_ref") != image_ref:',
            'if prereg.get("host_probe_sha256") != probe_sha:',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, measured)


if __name__ == "__main__":
    unittest.main()
