from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent


class M4ControllerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads(
            (ROOT / "controller-request-v1.schema.json").read_text(encoding="utf-8")
        )
        cls.contract = (ROOT / "M4_CONTROLLER_CONTRACT.md").read_text(encoding="utf-8")

    def test_request_schema_is_strict_and_versioned(self):
        self.assertEqual(self.schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(self.schema["properties"]["schema_version"], {"const": 1})
        self.assertIs(self.schema["additionalProperties"], False)

    def test_request_binds_target_service_and_all_immutable_evidence(self):
        required = set(self.schema["required"])
        self.assertTrue({
            "request_id", "target_environment", "target_id", "service_id",
            "base_revision", "candidate_revision", "candidate_artifact_digest",
            "proposal_digest", "change_set_id", "validation_attestation",
            "plan_attestation", "effects", "policy_version",
        }.issubset(required))
        self.assertEqual(self.schema["properties"]["target_environment"], {"const": "development"})

    def test_digests_are_full_lowercase_sha256_values(self):
        pattern = self.schema["$defs"]["sha256"]["pattern"]
        self.assertEqual(pattern, "^[0-9a-f]{64}$")
        for field in ("base_revision", "candidate_revision", "candidate_artifact_digest", "proposal_digest", "change_set_id"):
            self.assertEqual(self.schema["properties"][field], {"$ref": "#/$defs/sha256"})

    def test_attestations_are_strict_and_time_bounded(self):
        attestation = self.schema["$defs"]["attestation"]
        self.assertIs(attestation["additionalProperties"], False)
        self.assertTrue({
            "issuer", "key_id", "reference", "digest", "policy_version",
            "issued_at", "expires_at", "signature",
        }.issubset(set(attestation["required"])))
        self.assertEqual(attestation["properties"]["digest"], {"$ref": "#/$defs/sha256"})

    def test_effects_are_unique_and_unknown_authority_fields_are_not_admitted(self):
        effects = self.schema["properties"]["effects"]
        self.assertIs(effects["uniqueItems"], True)
        properties = self.schema["properties"]
        for forbidden in ("approval", "credential", "token", "command", "callback", "publish_path"):
            self.assertNotIn(forbidden, properties)

    def test_design_contract_documents_the_enforcement_boundary(self):
        for phrase in (
            "Principal separation",
            "Development-only target",
            "Exact immutable binding",
            "Atomic durable publication",
            "Conditional rollback",
            "Tests must exercise at least two independent OS processes",
            "M4 remains blocked for acceptance",
        ):
            self.assertIn(phrase, self.contract)


if __name__ == "__main__":
    unittest.main()
