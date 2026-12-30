from __future__ import annotations

import copy
import hashlib
import unittest

from scripts.m3_qualification_dataset import canonical_json_bytes
from scripts.m3_qualification_store import (
    _store_content_sha256,
    provision_qualification_schema,
    validate_qualification_payload,
)


DIGEST = "a" * 64
ARCHIVE_DIGEST = "b" * 64
WORKBOOK_DIGEST = "c" * 64


def valid_payload():
    tenants = [
        {"tenant_id": "tenant-0001", "country": "United Kingdom"},
        {"tenant_id": "tenant-0002", "country": "Germany"},
    ]
    records = []
    legacy_records = []
    for tenant_index, tenant in enumerate(tenants, start=1):
        for sku_index in range(1, 4):
            record_id = f"record-{tenant_index}-{sku_index}"
            record = {
                "record_id": record_id,
                "tenant_id": tenant["tenant_id"],
                "sku": f"SKU-{sku_index}",
                "normalized_name": f"product {sku_index}",
                "description": f"Product {sku_index}",
                "unit_price_gbp": "1.25",
                "quantity_sold": sku_index,
                "country": tenant["country"],
            }
            records.append(record)
            legacy_records.append({
                key: value for key, value in record.items() if key != "description"
            })

    dataset = {
        "schema_version": 1,
        "dataset_revision": "m3-qualification-test-v1",
        "dataset_sha256": DIGEST,
        "source": {
            "dataset_id": "uci-352",
            "doi": "10.24432/C5BW33",
            "license": "CC BY 4.0",
            "source_url": "https://archive.ics.uci.edu/dataset/352/online+retail",
            "download_url": "https://archive.ics.uci.edu/static/public/352/online+retail.zip",
            "archive_sha256": ARCHIVE_DIGEST,
            "workbook_sha256": WORKBOOK_DIGEST,
            "valid_source_rows": 100,
            "aggregated_customer_product_pairs": 6,
        },
        "tenants": tenants,
        "records": records,
        "legacy_records": legacy_records,
        "cross_tenant_shared_skus": ["SKU-1", "SKU-2", "SKU-3"],
    }
    dataset["dataset_sha256"] = hashlib.sha256(canonical_json_bytes({key: value for key, value in dataset.items() if key != "dataset_sha256"})).hexdigest()
    summary = {
        "dataset_revision": dataset["dataset_revision"],
        "qualification_eligible": True,
        "derived_dataset_sha256": dataset["dataset_sha256"],
        "source_archive_sha256": ARCHIVE_DIGEST,
        "source_workbook_sha256": WORKBOOK_DIGEST,
        "valid_source_rows": 100,
        "aggregated_customer_product_pairs": 6,
        "tenant_count": 2,
        "record_count": 6,
        "legacy_record_count": 6,
        "cross_tenant_shared_skus": ["SKU-1", "SKU-2", "SKU-3"],
    }
    return dataset, summary


def refresh_digest(dataset, summary):
    payload = {key: value for key, value in dataset.items() if key != "dataset_sha256"}
    digest = hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
    dataset["dataset_sha256"] = digest
    summary["derived_dataset_sha256"] = digest


class RecordingConnection:
    def __init__(self):
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append((" ".join(statement.split()), params))
        return self


class QualificationStoreTests(unittest.TestCase):
    def test_accepts_valid_pinned_sanitized_payload(self):
        dataset, summary = valid_payload()
        validate_qualification_payload(dataset, summary)

    def test_rejects_non_qualifying_source_before_database_mutation(self):
        dataset, summary = valid_payload()
        summary["qualification_eligible"] = False
        connection = RecordingConnection()
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_source_not_eligible"):
            provision_qualification_schema(connection, dataset, summary)
        self.assertEqual(connection.statements, [])

    def test_rejects_raw_identifiers_at_any_nested_depth(self):
        dataset, summary = valid_payload()
        dataset["source"]["raw_customer_id"] = "must-not-escape"
        refresh_digest(dataset, summary)
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_raw_identifier_key_present"):
            validate_qualification_payload(dataset, summary)

    def test_rejects_summary_digest_mismatch(self):
        dataset, summary = valid_payload()
        summary["derived_dataset_sha256"] = "d" * 64
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_dataset_digest_mismatch"):
            validate_qualification_payload(dataset, summary)

    def test_recomputes_dataset_digest_before_accepting_content(self):
        dataset, summary = valid_payload()
        dataset["records"][0]["description"] = "tampered product description"
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_dataset_content_digest_mismatch"):
            validate_qualification_payload(dataset, summary)

    def test_rejects_dataset_revision_and_source_count_drift(self):
        dataset, summary = valid_payload()
        summary["dataset_revision"] = "other-revision"
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_revision_mismatch"):
            validate_qualification_payload(dataset, summary)

        dataset, summary = valid_payload()
        summary["valid_source_rows"] += 1
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_source_row_count_mismatch"):
            validate_qualification_payload(dataset, summary)

    def test_rejects_record_country_outside_tenant_partition(self):
        dataset, summary = valid_payload()
        dataset["records"][0]["country"] = "Germany"
        refresh_digest(dataset, summary)
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_record_country_mismatch"):
            validate_qualification_payload(dataset, summary)

    def test_rejects_untrusted_source_host(self):
        dataset, summary = valid_payload()
        dataset["source"]["download_url"] = "https://example.com/online-retail.zip"
        refresh_digest(dataset, summary)
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_source_url_invalid"):
            validate_qualification_payload(dataset, summary)

    def test_rejects_wrong_license_or_doi(self):
        for field, value in (("license", "MIT"), ("doi", "10.0000/not-uci")):
            with self.subTest(field=field):
                dataset, summary = valid_payload()
                dataset["source"][field] = value
                refresh_digest(dataset, summary)
                with self.assertRaisesRegex(RuntimeError, "m3_qualification_source_license_invalid"):
                    validate_qualification_payload(dataset, summary)

    def test_rejects_non_opaque_or_duplicate_tenants(self):
        dataset, summary = valid_payload()
        dataset["tenants"][0]["tenant_id"] = "customer-10001"
        refresh_digest(dataset, summary)
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_tenant_id_not_opaque"):
            validate_qualification_payload(dataset, summary)

        dataset, summary = valid_payload()
        dataset["tenants"][1]["tenant_id"] = dataset["tenants"][0]["tenant_id"]
        refresh_digest(dataset, summary)
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_duplicate_tenant"):
            validate_qualification_payload(dataset, summary)

    def test_rejects_legacy_record_drift(self):
        dataset, summary = valid_payload()
        dataset["legacy_records"][0]["quantity_sold"] += 1
        refresh_digest(dataset, summary)
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_legacy_record_mismatch"):
            validate_qualification_payload(dataset, summary)

    def test_rejects_shared_sku_not_present_across_tenants(self):
        dataset, summary = valid_payload()
        dataset["cross_tenant_shared_skus"] = ["SKU-1", "SKU-2", "SKU-missing"]
        summary["cross_tenant_shared_skus"] = list(dataset["cross_tenant_shared_skus"])
        refresh_digest(dataset, summary)
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_shared_sku_not_cross_tenant"):
            validate_qualification_payload(dataset, summary)

    def test_rejects_summary_count_drift(self):
        dataset, summary = valid_payload()
        summary["record_count"] += 1
        with self.assertRaisesRegex(RuntimeError, "m3_qualification_record_count_mismatch"):
            validate_qualification_payload(dataset, summary)

    def test_valid_provisioning_uses_private_schema_and_select_only_grants(self):
        dataset, summary = valid_payload()
        connection = RecordingConnection()
        provision_qualification_schema(connection, dataset, summary)
        statements = [statement for statement, _ in connection.statements]
        self.assertIn("CREATE SCHEMA m3_qualification AUTHORIZATION CURRENT_USER", statements)
        self.assertIn("GRANT SELECT ON ALL TABLES IN SCHEMA m3_qualification TO m3_evaluator", statements)
        self.assertIn("REVOKE CREATE, TEMPORARY ON DATABASE m3_reference FROM m3_evaluator", statements)
        self.assertEqual(sum("INSERT INTO m3_qualification.records" in statement for statement in statements), 6)
        self.assertEqual(sum("INSERT INTO m3_qualification.legacy_records" in statement for statement in statements), 6)

    def test_persists_exact_database_content_digest_in_manifest(self):
        dataset, summary = valid_payload()
        connection = RecordingConnection()
        provision_qualification_schema(connection, dataset, summary)
        manifest_insert = next(
            (statement, params)
            for statement, params in connection.statements
            if "INSERT INTO m3_qualification.dataset_manifest" in statement
        )
        self.assertIn("store_content_sha256", manifest_insert[0])
        self.assertEqual(manifest_insert[1][3], _store_content_sha256(dataset))

    def test_store_content_digest_covers_all_reference_tables(self):
        dataset, _summary = valid_payload()
        original = _store_content_sha256(dataset)
        dataset["records"][0]["unit_price_gbp"] = "9.99"
        self.assertNotEqual(original, _store_content_sha256(dataset))
        dataset, _summary = valid_payload()
        original = _store_content_sha256(dataset)
        dataset["legacy_records"][0]["quantity_sold"] += 1
        self.assertNotEqual(original, _store_content_sha256(dataset))
        dataset, _summary = valid_payload()
        original = _store_content_sha256(dataset)
        dataset["tenants"][0]["country"] = "France"
        self.assertNotEqual(original, _store_content_sha256(dataset))

    def test_validation_does_not_mutate_caller_payload(self):
        dataset, summary = valid_payload()
        before_dataset = copy.deepcopy(dataset)
        before_summary = copy.deepcopy(summary)
        validate_qualification_payload(dataset, summary)
        self.assertEqual(dataset, before_dataset)
        self.assertEqual(summary, before_summary)


if __name__ == "__main__":
    unittest.main()
