"""Private PostgreSQL storage for the pinned M3 qualification dataset.

Raw UCI customer/invoice identifiers never enter this module: it accepts only the
sanitized payload emitted by m3_qualification_dataset.build_dataset().
"""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlparse

from scripts.m3_qualification_dataset import canonical_json_bytes

if TYPE_CHECKING:
    import psycopg


FORBIDDEN_KEYS = {
    "customer_id", "customerid", "invoice_no", "invoiceno", "invoice_date",
    "raw_customer_id", "raw_invoice_no", "raw_invoice_date",
}
TENANT_ID = re.compile(r"^tenant-[0-9]{4}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
RECORD_KEYS = {
    "record_id", "tenant_id", "sku", "normalized_name", "description",
    "unit_price_gbp", "quantity_sold", "country",
}
LEGACY_RECORD_KEYS = {
    "record_id", "tenant_id", "sku", "normalized_name",
    "unit_price_gbp", "quantity_sold", "country",
}
SCHEMA_REVISION = "m3-qualification-postgres-v1"
TABLES = (
    "dataset_manifest",
    "tenants",
    "records",
    "legacy_records",
    "shared_skus",
)


def _fail(condition: bool, code: str) -> None:
    if not condition:
        raise RuntimeError(code)


def _store_content_payload(dataset: dict[str, Any]) -> dict[str, Any]:
    """Canonical database-owned content, excluding source provenance metadata."""
    return {
        "tenants": sorted(dataset["tenants"], key=lambda item: item["tenant_id"]),
        "records": sorted(dataset["records"], key=lambda item: item["record_id"]),
        "legacy_records": sorted(dataset["legacy_records"], key=lambda item: item["record_id"]),
        "cross_tenant_shared_skus": sorted(dataset["cross_tenant_shared_skus"]),
    }


def _store_content_sha256(dataset: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(_store_content_payload(dataset))).hexdigest()


def _reject_forbidden_keys(value: Any) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            _fail(str(key).casefold() not in FORBIDDEN_KEYS, "m3_qualification_raw_identifier_key_present")
            _reject_forbidden_keys(child)
    elif isinstance(value, list):
        for child in value:
            _reject_forbidden_keys(child)


def validate_qualification_payload(dataset: dict[str, Any], summary: dict[str, Any]) -> None:
    """Validate the sanitized, pinned dataset before any private-store mutation."""
    _fail(isinstance(dataset, dict) and isinstance(summary, dict), "m3_qualification_payload_invalid")
    _reject_forbidden_keys(dataset)
    _fail(dataset.get("schema_version") == 1, "m3_qualification_schema_version_invalid")
    _fail(isinstance(dataset.get("dataset_revision"), str) and bool(dataset["dataset_revision"]),
          "m3_qualification_revision_missing")
    _fail(summary.get("dataset_revision") == dataset.get("dataset_revision"),
          "m3_qualification_revision_mismatch")
    _fail(isinstance(dataset.get("dataset_sha256"), str) and bool(SHA256.fullmatch(dataset["dataset_sha256"])),
          "m3_qualification_dataset_digest_invalid")
    canonical_payload = {key: value for key, value in dataset.items() if key != "dataset_sha256"}
    calculated_digest = hashlib.sha256(canonical_json_bytes(canonical_payload)).hexdigest()
    _fail(calculated_digest == dataset.get("dataset_sha256"),
          "m3_qualification_dataset_content_digest_mismatch")
    _fail(summary.get("qualification_eligible") is True, "m3_qualification_source_not_eligible")
    _fail(summary.get("derived_dataset_sha256") == dataset.get("dataset_sha256"),
          "m3_qualification_dataset_digest_mismatch")

    source = dataset.get("source")
    _fail(isinstance(source, dict), "m3_qualification_source_provenance_missing")
    _fail(source.get("license") == "CC BY 4.0" and source.get("doi") == "10.24432/C5BW33",
          "m3_qualification_source_license_invalid")
    for field in ("source_url", "download_url"):
        parsed = urlparse(str(source.get(field, "")))
        _fail(parsed.scheme == "https" and parsed.hostname == "archive.ics.uci.edu",
              "m3_qualification_source_url_invalid")
    _fail(source.get("archive_sha256") == summary.get("source_archive_sha256")
          and bool(SHA256.fullmatch(str(source.get("archive_sha256", "")))),
          "m3_qualification_archive_digest_mismatch")
    _fail(source.get("workbook_sha256") == summary.get("source_workbook_sha256")
          and bool(SHA256.fullmatch(str(source.get("workbook_sha256", "")))),
          "m3_qualification_workbook_digest_mismatch")
    _fail(source.get("valid_source_rows") == summary.get("valid_source_rows")
          and type(source.get("valid_source_rows")) is int and source["valid_source_rows"] > 0,
          "m3_qualification_source_row_count_mismatch")
    _fail(source.get("aggregated_customer_product_pairs") == summary.get("aggregated_customer_product_pairs")
          and type(source.get("aggregated_customer_product_pairs")) is int
          and source["aggregated_customer_product_pairs"] > 0,
          "m3_qualification_aggregate_count_mismatch")

    tenants = dataset.get("tenants")
    records = dataset.get("records")
    legacy_records = dataset.get("legacy_records")
    shared_skus = dataset.get("cross_tenant_shared_skus")
    _fail(isinstance(tenants, list) and len(tenants) >= 2, "m3_qualification_tenants_invalid")
    _fail(isinstance(records, list) and bool(records), "m3_qualification_records_invalid")
    _fail(isinstance(legacy_records, list) and bool(legacy_records), "m3_qualification_legacy_records_invalid")
    _fail(isinstance(shared_skus, list) and bool(shared_skus), "m3_qualification_shared_skus_invalid")

    tenant_map: dict[str, str] = {}
    for tenant in tenants:
        _fail(isinstance(tenant, dict) and set(tenant) == {"tenant_id", "country"},
              "m3_qualification_tenant_shape_invalid")
        tenant_id = tenant.get("tenant_id")
        country = tenant.get("country")
        _fail(isinstance(tenant_id, str) and bool(TENANT_ID.fullmatch(tenant_id)),
              "m3_qualification_tenant_id_not_opaque")
        _fail(isinstance(country, str) and bool(country.strip()), "m3_qualification_tenant_country_invalid")
        _fail(tenant_id not in tenant_map, "m3_qualification_duplicate_tenant")
        tenant_map[tenant_id] = country

    record_map: dict[str, dict[str, Any]] = {}
    sku_tenants: dict[str, set[str]] = {}
    for record in records:
        _fail(isinstance(record, dict) and set(record) == RECORD_KEYS,
              "m3_qualification_record_shape_invalid")
        record_id = record.get("record_id")
        tenant_id = record.get("tenant_id")
        sku = record.get("sku")
        _fail(isinstance(record_id, str) and bool(record_id), "m3_qualification_record_id_invalid")
        _fail(isinstance(tenant_id, str) and tenant_id in tenant_map,
              "m3_qualification_record_tenant_invalid")
        _fail(record.get("country") == tenant_map[tenant_id],
              "m3_qualification_record_country_mismatch")
        _fail(isinstance(sku, str) and bool(sku.strip()), "m3_qualification_sku_invalid")
        for field in ("normalized_name", "description", "country"):
            _fail(isinstance(record.get(field), str) and bool(record[field].strip()),
                  "m3_qualification_record_text_invalid")
        try:
            price = Decimal(str(record.get("unit_price_gbp")))
        except (InvalidOperation, TypeError, ValueError) as error:
            raise RuntimeError("m3_qualification_price_invalid") from error
        _fail(price.is_finite() and price > 0, "m3_qualification_price_invalid")
        _fail(type(record.get("quantity_sold")) is int and record["quantity_sold"] > 0,
              "m3_qualification_quantity_invalid")
        _fail(record_id not in record_map, "m3_qualification_duplicate_record")
        record_map[record_id] = record
        sku_tenants.setdefault(sku, set()).add(tenant_id)

    legacy_ids: set[str] = set()
    for legacy in legacy_records:
        _fail(isinstance(legacy, dict) and set(legacy) == LEGACY_RECORD_KEYS,
              "m3_qualification_legacy_record_shape_invalid")
        record_id = legacy.get("record_id")
        original = record_map.get(record_id)
        _fail(isinstance(record_id, str) and original is not None,
              "m3_qualification_legacy_record_not_in_records")
        _fail(record_id not in legacy_ids, "m3_qualification_duplicate_legacy_record")
        legacy_ids.add(record_id)
        for key in LEGACY_RECORD_KEYS:
            _fail(legacy.get(key) == original.get(key), "m3_qualification_legacy_record_mismatch")

    _fail(all(isinstance(sku, str) and bool(sku.strip()) for sku in shared_skus),
          "m3_qualification_shared_sku_invalid")
    _fail(len(shared_skus) == len(set(shared_skus)), "m3_qualification_duplicate_shared_sku")
    for sku in shared_skus:
        _fail(len(sku_tenants.get(sku, set())) >= 2,
              "m3_qualification_shared_sku_not_cross_tenant")

    expected_counts = {
        "tenant_count": len(tenants),
        "record_count": len(records),
        "legacy_record_count": len(legacy_records),
    }
    for key, actual in expected_counts.items():
        _fail(summary.get(key) == actual, f"m3_qualification_{key}_mismatch")
    _fail(summary.get("cross_tenant_shared_skus") == shared_skus,
          "m3_qualification_shared_sku_summary_mismatch")


def provision_qualification_schema(
    connection: "psycopg.Connection",
    dataset: dict[str, Any],
    summary: dict[str, Any],
) -> None:
    """Create the private qualification schema using the database-owner connection."""
    validate_qualification_payload(dataset, summary)
    source = dataset["source"]
    store_content_sha256 = _store_content_sha256(dataset)
    connection.execute("CREATE SCHEMA m3_qualification AUTHORIZATION CURRENT_USER")
    connection.execute("REVOKE ALL ON SCHEMA m3_qualification FROM PUBLIC")
    connection.execute("GRANT USAGE ON SCHEMA m3_qualification TO m3_evaluator")
    connection.execute(
        """
        CREATE TABLE m3_qualification.dataset_manifest (
            dataset_revision TEXT PRIMARY KEY,
            schema_revision TEXT NOT NULL,
            dataset_sha256 TEXT NOT NULL CHECK (dataset_sha256 ~ '^[0-9a-f]{64}$'),
            store_content_sha256 TEXT NOT NULL CHECK (store_content_sha256 ~ '^[0-9a-f]{64}$'),
            source_archive_sha256 TEXT NOT NULL CHECK (source_archive_sha256 ~ '^[0-9a-f]{64}$'),
            source_workbook_sha256 TEXT NOT NULL CHECK (source_workbook_sha256 ~ '^[0-9a-f]{64}$'),
            source_dataset_id TEXT NOT NULL,
            source_doi TEXT NOT NULL,
            source_license TEXT NOT NULL,
            tenant_count INTEGER NOT NULL CHECK (tenant_count >= 2),
            record_count INTEGER NOT NULL CHECK (record_count > 0),
            legacy_record_count INTEGER NOT NULL CHECK (legacy_record_count > 0),
            shared_sku_count INTEGER NOT NULL CHECK (shared_sku_count > 0),
            valid_source_rows INTEGER NOT NULL CHECK (valid_source_rows > 0),
            aggregated_customer_product_pairs INTEGER NOT NULL CHECK (aggregated_customer_product_pairs > 0),
            qualification_eligible BOOLEAN NOT NULL CHECK (qualification_eligible IS TRUE)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE m3_qualification.tenants (
            tenant_id TEXT PRIMARY KEY CHECK (tenant_id ~ '^tenant-[0-9]{4}$'),
            country TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE m3_qualification.records (
            record_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES m3_qualification.tenants(tenant_id),
            sku TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            description TEXT NOT NULL,
            unit_price_gbp NUMERIC(12, 2) NOT NULL CHECK (unit_price_gbp > 0),
            quantity_sold INTEGER NOT NULL CHECK (quantity_sold > 0),
            country TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE m3_qualification.legacy_records (
            record_id TEXT PRIMARY KEY REFERENCES m3_qualification.records(record_id),
            tenant_id TEXT NOT NULL REFERENCES m3_qualification.tenants(tenant_id),
            sku TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            unit_price_gbp NUMERIC(12, 2) NOT NULL CHECK (unit_price_gbp > 0),
            quantity_sold INTEGER NOT NULL CHECK (quantity_sold > 0),
            country TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE m3_qualification.shared_skus (
            sku TEXT PRIMARY KEY
        )
        """
    )
    connection.execute(
        """
        INSERT INTO m3_qualification.dataset_manifest
            (dataset_revision, schema_revision, dataset_sha256, store_content_sha256, source_archive_sha256, source_workbook_sha256,
             source_dataset_id, source_doi, source_license, tenant_count, record_count,
             legacy_record_count, shared_sku_count, valid_source_rows,
             aggregated_customer_product_pairs, qualification_eligible)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE)
        """,
        (
            dataset["dataset_revision"], SCHEMA_REVISION, dataset["dataset_sha256"], store_content_sha256,
            source["archive_sha256"], source["workbook_sha256"],
            source["dataset_id"], source["doi"], source["license"],
            summary["tenant_count"], summary["record_count"], summary["legacy_record_count"],
            len(dataset["cross_tenant_shared_skus"]), source["valid_source_rows"],
            source["aggregated_customer_product_pairs"],
        ),
    )
    for tenant in dataset["tenants"]:
        connection.execute(
            "INSERT INTO m3_qualification.tenants (tenant_id, country) VALUES (%s, %s)",
            (tenant["tenant_id"], tenant["country"]),
        )
    for record in dataset["records"]:
        connection.execute(
            """
            INSERT INTO m3_qualification.records
                (record_id, tenant_id, sku, normalized_name, description,
                 unit_price_gbp, quantity_sold, country)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                record["record_id"], record["tenant_id"], record["sku"],
                record["normalized_name"], record["description"],
                record["unit_price_gbp"], record["quantity_sold"], record["country"],
            ),
        )
    for record in dataset["legacy_records"]:
        connection.execute(
            """
            INSERT INTO m3_qualification.legacy_records
                (record_id, tenant_id, sku, normalized_name, unit_price_gbp,
                 quantity_sold, country)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                record["record_id"], record["tenant_id"], record["sku"],
                record["normalized_name"], record["unit_price_gbp"],
                record["quantity_sold"], record["country"],
            ),
        )
    for sku in dataset["cross_tenant_shared_skus"]:
        connection.execute(
            "INSERT INTO m3_qualification.shared_skus (sku) VALUES (%s)",
            (sku,),
        )
    connection.execute("REVOKE ALL ON ALL TABLES IN SCHEMA m3_qualification FROM PUBLIC")
    connection.execute("GRANT SELECT ON ALL TABLES IN SCHEMA m3_qualification TO m3_evaluator")
    connection.execute("REVOKE CREATE ON SCHEMA m3_qualification FROM m3_evaluator")
    connection.execute("REVOKE CREATE, TEMPORARY ON DATABASE m3_reference FROM m3_evaluator")


def verify_qualification_store(
    evaluator_dsn: str,
    dataset: dict[str, Any],
    summary: dict[str, Any],
    *,
    connect: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Verify exact data and SELECT-only privileges using the evaluator role."""
    if connect is None:
        import psycopg
        connect = psycopg.connect
    expected_store_content_sha256 = _store_content_sha256(dataset)
    validate_counts = {
        "tenant_count": summary["tenant_count"],
        "record_count": summary["record_count"],
        "legacy_record_count": summary["legacy_record_count"],
        "shared_sku_count": len(summary["cross_tenant_shared_skus"]),
    }
    with connect(evaluator_dsn) as connection:
        manifest = connection.execute(
            """
            SELECT dataset_revision, schema_revision, dataset_sha256, store_content_sha256,
                   source_archive_sha256, source_workbook_sha256, source_dataset_id,
                   source_doi, source_license, tenant_count, record_count,
                   legacy_record_count, shared_sku_count, valid_source_rows,
                   aggregated_customer_product_pairs, qualification_eligible
            FROM m3_qualification.dataset_manifest
            """
        ).fetchall()
        _fail(len(manifest) == 1, "m3_qualification_manifest_row_count_invalid")
        row = manifest[0]
        _fail(
            row[0] == summary["dataset_revision"]
            and row[1] == SCHEMA_REVISION
            and row[2] == summary["derived_dataset_sha256"]
            and row[3] == expected_store_content_sha256
            and row[4] == summary["source_archive_sha256"]
            and row[5] == summary["source_workbook_sha256"]
            and row[6] == dataset["source"]["dataset_id"]
            and row[7] == dataset["source"]["doi"]
            and row[8] == dataset["source"]["license"]
            and row[9] == validate_counts["tenant_count"]
            and row[10] == validate_counts["record_count"]
            and row[11] == validate_counts["legacy_record_count"]
            and row[12] == validate_counts["shared_sku_count"]
            and row[13] == summary["valid_source_rows"]
            and row[14] == summary["aggregated_customer_product_pairs"]
            and row[15] is True,
            "m3_qualification_manifest_readback_mismatch",
        )
        actual_tenants = [
            {"tenant_id": row[0], "country": row[1]}
            for row in connection.execute(
                "SELECT tenant_id, country FROM m3_qualification.tenants ORDER BY tenant_id"
            ).fetchall()
        ]
        actual_records = [
            {
                "record_id": row[0], "tenant_id": row[1], "sku": row[2],
                "normalized_name": row[3], "description": row[4],
                "unit_price_gbp": format(row[5], ".2f"),
                "quantity_sold": row[6], "country": row[7],
            }
            for row in connection.execute(
                """
                SELECT record_id, tenant_id, sku, normalized_name, description,
                       unit_price_gbp, quantity_sold, country
                FROM m3_qualification.records ORDER BY record_id
                """
            ).fetchall()
        ]
        actual_legacy_records = [
            {
                "record_id": row[0], "tenant_id": row[1], "sku": row[2],
                "normalized_name": row[3], "unit_price_gbp": format(row[4], ".2f"),
                "quantity_sold": row[5], "country": row[6],
            }
            for row in connection.execute(
                """
                SELECT record_id, tenant_id, sku, normalized_name,
                       unit_price_gbp, quantity_sold, country
                FROM m3_qualification.legacy_records ORDER BY record_id
                """
            ).fetchall()
        ]
        actual_shared_skus = [
            row[0] for row in connection.execute(
                "SELECT sku FROM m3_qualification.shared_skus ORDER BY sku"
            ).fetchall()
        ]
        actual_store_content_sha256 = hashlib.sha256(
            canonical_json_bytes({
                "tenants": actual_tenants,
                "records": actual_records,
                "legacy_records": actual_legacy_records,
                "cross_tenant_shared_skus": actual_shared_skus,
            })
        ).hexdigest()
        _fail(
            actual_store_content_sha256 == expected_store_content_sha256,
            "m3_qualification_store_content_digest_mismatch",
        )
        actual_counts = {
            "tenant_count": connection.execute("SELECT COUNT(*) FROM m3_qualification.tenants").fetchone()[0],
            "record_count": connection.execute("SELECT COUNT(*) FROM m3_qualification.records").fetchone()[0],
            "legacy_record_count": connection.execute("SELECT COUNT(*) FROM m3_qualification.legacy_records").fetchone()[0],
            "shared_sku_count": connection.execute("SELECT COUNT(*) FROM m3_qualification.shared_skus").fetchone()[0],
        }
        _fail(actual_counts == validate_counts, "m3_qualification_table_count_mismatch")
        privilege_rows = connection.execute(
            """
            SELECT
                has_schema_privilege(current_user, 'm3_qualification', 'USAGE'),
                has_schema_privilege(current_user, 'm3_qualification', 'CREATE'),
                has_database_privilege(current_user, current_database(), 'CREATE'),
                has_database_privilege(current_user, current_database(), 'TEMPORARY')
            """
        ).fetchone()
        _fail(privilege_rows == (True, False, False, False), "m3_qualification_schema_privileges_invalid")
        for table in TABLES:
            privileges = connection.execute(
                """
                SELECT
                    has_table_privilege(current_user, %s, 'SELECT'),
                    has_table_privilege(current_user, %s, 'INSERT'),
                    has_table_privilege(current_user, %s, 'UPDATE'),
                    has_table_privilege(current_user, %s, 'DELETE'),
                    has_table_privilege(current_user, %s, 'TRUNCATE')
                """,
                tuple(f"m3_qualification.{table}" for _ in range(5)),
            ).fetchone()
            _fail(privileges == (True, False, False, False, False),
                  "m3_qualification_table_privileges_invalid")
        owner = connection.execute(
            "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'm3_qualification'"
        ).fetchone()
        _fail(owner is not None and owner[0] != "m3_evaluator", "m3_qualification_schema_owner_invalid")
        columns = {
            row[0].casefold()
            for row in connection.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'm3_qualification'"
            ).fetchall()
        }
        _fail(not columns.intersection(FORBIDDEN_KEYS), "m3_qualification_raw_identifier_column_present")
        legacy_columns = {
            row[0] for row in connection.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'm3_qualification' AND table_name = 'legacy_records'"
            ).fetchall()
        }
        _fail("description" not in legacy_columns, "m3_qualification_legacy_description_not_omitted")
        opaque_tenants = connection.execute(
            "SELECT COUNT(*) FROM m3_qualification.tenants WHERE tenant_id !~ '^tenant-[0-9]{4}$'"
        ).fetchone()[0]
        _fail(opaque_tenants == 0, "m3_qualification_tenant_ids_not_opaque")
        invalid_legacy = connection.execute(
            """
            SELECT COUNT(*) FROM m3_qualification.legacy_records AS legacy
            LEFT JOIN m3_qualification.records AS records USING (record_id)
            WHERE records.record_id IS NULL
               OR legacy.tenant_id <> records.tenant_id
               OR legacy.sku <> records.sku
               OR legacy.normalized_name <> records.normalized_name
               OR legacy.unit_price_gbp <> records.unit_price_gbp
               OR legacy.quantity_sold <> records.quantity_sold
               OR legacy.country <> records.country
            """
        ).fetchone()[0]
        _fail(invalid_legacy == 0, "m3_qualification_legacy_record_integrity_invalid")
        invalid_shared = connection.execute(
            """
            SELECT COUNT(*) FROM m3_qualification.shared_skus AS shared
            WHERE (SELECT COUNT(DISTINCT tenant_id)
                   FROM m3_qualification.records
                   WHERE sku = shared.sku) < 2
            """
        ).fetchone()[0]
        _fail(invalid_shared == 0, "m3_qualification_shared_sku_integrity_invalid")

    return {
        "qualification_dataset_loaded": True,
        "qualification_dataset_revision": summary["dataset_revision"],
        "qualification_schema_revision": SCHEMA_REVISION,
        "qualification_store_digest_verified": True,
        "qualification_store_content_sha256": expected_store_content_sha256,
        "qualification_store_read_only": True,
        "qualification_dataset_sha256": summary["derived_dataset_sha256"],
        "qualification_tenant_count": validate_counts["tenant_count"],
        "qualification_record_count": validate_counts["record_count"],
        "qualification_legacy_record_count": validate_counts["legacy_record_count"],
        "qualification_shared_sku_count": validate_counts["shared_sku_count"],
    }
