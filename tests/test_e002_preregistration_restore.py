from __future__ import annotations

import hashlib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "experiments" / "e002" / "decision-matrix.md"
AUDIT = ROOT / "docs" / "issue-114-t10-runtime-decision.md"
EXPECTED_BLOB_SHA1 = "d7dc0253bbf51c2e806d126775fd494c19f8079b"


class E002PreregistrationIntegrityTests(unittest.TestCase):
    def test_decision_matrix_retains_exact_historical_git_blob(self):
        content = MATRIX.read_bytes()
        header = f"blob {len(content)}\\0".encode("ascii")
        actual = hashlib.sha1(header + content).hexdigest()
        self.assertEqual(actual, EXPECTED_BLOB_SHA1)

    def test_t10_audit_links_to_frozen_matrix_without_editing_it(self):
        report = AUDIT.read_text(encoding="utf-8")
        self.assertIn("[E-002 decision matrix](../experiments/e002/decision-matrix.md)", report)
        self.assertIn("[canonical T10 runtime decision](T10_RUNTIME_DECISION.md)", report)
        self.assertIn("[retained T09 evidence](../experiments/e002/T09-evidence.md)", report)


if __name__ == "__main__":
    unittest.main()
