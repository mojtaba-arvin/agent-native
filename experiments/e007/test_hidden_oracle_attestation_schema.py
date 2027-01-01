from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.m3_schema_validation import SchemaValidationError, validate_schema


SCHEMA_PATH = ROOT / "experiments" / "e007" / "evaluator" / "hidden-oracle-attestation.schema.json"
SUMMARY_SCHEMA_PATH = ROOT / "experiments" / "e007" / "evaluator" / "hidden-oracle-run-summary.schema.json"


def valid_attestation() -> dict:
    digest = "a" * 64
    return {
        "schema_version": 1,
        "mode": "hidden_oracle_preflight",
        "status": "hidden_oracle_preflight_passed",
        "run_id": "123456789",
        "run_attempt": "1",
        "generator_version": "m3-hidden-oracle-generator-v1",
        "generator_git_sha": "b" * 40,
        "gateway_request_id": "agent-native-e007-hidden-preflight-test",
        "gateway_source_issue_number": "20008",
        "target_issue_number": "564",
        "evaluator_image_digest": f"ghcr.io/example/evaluator@sha256:{digest}",
        "postgres_service_image": f"amd64/postgres:16.16@sha256:{'c' * 64}",
        "schema_revision": "m3-reference-schema-v1",
        "dataset_revision": "m3-hidden-oracle-ci-123456789-1",
        "dataset_sha256": digest,
        "seed_sha256": "d" * 64,
        "raw_trace_sha256": "e" * 64,
        "case_count": 9,
        "private_fixture_exported": False,
        "private_seed_exported": False,
        "raw_trace_exported": False,
        "database_connected": True,
        "reference_digest_verified": True,
        "evaluator_role_read_only": True,
        "outbound_egress_blocked": True,
        "qualification_eligible": False,
        "execution_allowed": False,
        "model_or_cohort_dispatched": False,
        "no_apply": True,
        "qualification_dataset_loaded": True,
        "qualification_dataset_eligible": True,
        "qualification_dataset_revision": "m3-uci-online-retail-qualification-v1",
        "qualification_schema_revision": "m3-qualification-postgres-v1",
        "qualification_dataset_sha256": "f" * 64,
        "qualification_tenant_count": 8,
        "qualification_record_count": 160,
        "qualification_legacy_record_count": 56,
        "qualification_shared_sku_count": 3,
        "qualification_store_digest_verified": True,
        "qualification_store_content_sha256": "1" * 64,
        "qualification_store_read_only": True,
    }


def valid_summary() -> dict:
    attestation = valid_attestation()
    return {
        "schema_version": 1,
        "status": "hidden_oracle_preflight_passed",
        "run_id": attestation["run_id"],
        "run_attempt": attestation["run_attempt"],
        "target_issue_number": "564",
        "gateway_request_id": attestation["gateway_request_id"],
        "gateway_source_issue_number": attestation["gateway_source_issue_number"],
        "evaluator_image_digest": "ghcr.io/mojtaba-arvin/agent-native-m3-evaluator-hidden-preflight-v2@sha256:" + "a" * 64,
        "postgres_service_image": attestation["postgres_service_image"],
        "public_image_package": "ghcr.io/mojtaba-arvin/agent-native-m3-evaluator-hidden-preflight-v2",
        "public_image_package_digest": "ghcr.io/mojtaba-arvin/agent-native-m3-evaluator-hidden-preflight-v2@sha256:" + "a" * 64,
        "anonymous_pull_verified": True,
        "dataset_sha256": attestation["dataset_sha256"],
        "seed_sha256": attestation["seed_sha256"],
        "raw_trace_sha256": attestation["raw_trace_sha256"],
        "case_count": attestation["case_count"],
        "private_fixture_exported": False,
        "private_seed_exported": False,
        "raw_trace_exported": False,
        "qualification_dataset_loaded": True,
        "qualification_dataset_eligible": True,
        "qualification_schema_revision": "m3-qualification-postgres-v1",
        "qualification_dataset_revision": "m3-uci-online-retail-qualification-v1",
        "qualification_dataset_sha256": "f" * 64,
        "qualification_tenant_count": 8,
        "qualification_record_count": 160,
        "qualification_legacy_record_count": 56,
        "qualification_shared_sku_count": 3,
        "qualification_store_content_sha256": "1" * 64,
        "qualification_store_digest_verified": True,
        "qualification_store_read_only": True,
        "qualification_eligible": False,
        "execution_allowed": False,
        "model_or_cohort_dispatched": False,
        "no_apply": True,
    }

class HiddenOracleAttestationSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        cls.summary_schema = json.loads(SUMMARY_SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_current_m3_target_issue_attestation_is_accepted(self) -> None:
        validate_schema(valid_attestation(), self.schema)

    def test_synthetic_and_live_target_issue_numbers_are_accepted(self) -> None:
        for target_issue_number in ("1192", "564"):
            payload = valid_attestation()
            payload["target_issue_number"] = target_issue_number
            with self.subTest(target_issue_number=target_issue_number):
                validate_schema(payload, self.schema)

    def test_current_m3_target_issue_summary_is_accepted(self) -> None:
        validate_schema(valid_summary(), self.summary_schema)

    def test_stale_target_issue_number_is_rejected_in_summary(self) -> None:
        payload = valid_summary()
        payload["target_issue_number"] = "1192"
        with self.assertRaisesRegex(
            SchemaValidationError,
            r"schema_constant_mismatch:\$\.target_issue_number",
        ):
            validate_schema(payload, self.summary_schema)
    def test_malformed_target_issue_number_is_rejected(self) -> None:
        payload = valid_attestation()
        payload["target_issue_number"] = "0"
        with self.assertRaisesRegex(
            SchemaValidationError,
            r"schema_pattern_mismatch:\$\.target_issue_number",
        ):
            validate_schema(payload, self.schema)


if __name__ == "__main__":
    unittest.main()
