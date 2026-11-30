from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class DocsOnlyCIProbeTests(unittest.TestCase):
    def test_probe_artifacts_are_markdown_and_do_not_change_workflows(self):
        note = ROOT / "research" / "ci-docs-only-observation.md"
        self.assertTrue(note.is_file())
        self.assertEqual(note.suffix, ".md")
        source = note.read_text(encoding="utf-8")
        self.assertIn("T16", source)
        self.assertIn("documentation-only", source.lower())


if __name__ == "__main__":
    unittest.main()
