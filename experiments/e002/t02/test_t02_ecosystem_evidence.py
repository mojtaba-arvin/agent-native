import unittest

from validate_t02_ecosystem_evidence import validate
import json
from pathlib import Path

EVIDENCE_PATH = Path(__file__).with_name("ecosystem-evidence.json")


class EcosystemEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.document = json.loads(EVIDENCE_PATH.read_text(encoding="utf-8"))

    def test_committed_evidence_is_complete_and_provenance_bound(self):
        self.assertTrue(validate(self.document))

    def test_missing_dimension_is_rejected(self):
        del self.document["candidates"]["Go/net/http"]["dimensions"]["security_response"]
        with self.assertRaisesRegex(ValueError, "all_five_dimensions_required"):
            validate(self.document)

    def test_candidate_pin_mismatch_is_rejected(self):
        self.document["candidates"]["Rust/Tokio + Hyper"]["candidate_source_sha"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "candidate_source_pin_mismatch"):
            validate(self.document)

    def test_missing_evidence_is_not_converted_to_zero(self):
        self.document["candidates"]["Go/net/http"]["dimensions"]["security_response"]["evidence"] = []
        with self.assertRaisesRegex(ValueError, "evidence_required_not_missing_to_zero"):
            validate(self.document)

    def test_unsupported_score_is_rejected(self):
        self.document["candidates"]["Rust/Tokio + Hyper"]["dimensions"]["toolchain_maturity"]["score"] = 0.75
        with self.assertRaisesRegex(ValueError, "score_must_be_0_0.5_or_1"):
            validate(self.document)

    def test_total_score_mismatch_is_rejected(self):
        self.document["candidates"]["Go/net/http"]["total_score"] = 2.5
        with self.assertRaisesRegex(ValueError, "total_score_mismatch"):
            validate(self.document)


if __name__ == "__main__":
    unittest.main()
