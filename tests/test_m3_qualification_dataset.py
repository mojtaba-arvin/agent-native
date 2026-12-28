from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "m3_qualification_dataset.py"
SPEC = importlib.util.spec_from_file_location("m3_qualification_dataset", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def build_source_archive(path: Path) -> None:
    headers = [
        "InvoiceNo", "StockCode", "Description", "Quantity",
        "InvoiceDate", "UnitPrice", "CustomerID", "Country",
    ]
    rows = [
        ["536365", "SKU1", "Red Widget", 2, "2010-12-01 08:26", 1.25, 10001, "United Kingdom"],
        ["536366", "SKU2", "Blue Widget", 3, "2010-12-01 08:27", 2.50, 10001, "United Kingdom"],
        ["536367", "SKU3", "Green Widget", 4, "2010-12-01 08:28", 3.75, 10001, "United Kingdom"],
        ["536368", "SKU1", "Red Widget", 5, "2010-12-02 08:26", 1.25, 20002, "Germany"],
        ["536369", "SKU2", "Blue Widget", 6, "2010-12-02 08:27", 2.50, 20002, "Germany"],
        ["536370", "SKU3", "Green Widget", 7, "2010-12-02 08:28", 3.75, 20002, "Germany"],
        ["C536371", "SKU4", "Cancelled Widget", 1, "2010-12-02 08:29", 4.00, 10001, "United Kingdom"],
        ["536372", "SKU5", "Zero Price Widget", 1, "2010-12-02 08:30", 0.00, 20002, "Germany"],
    ]
    strings: list[str] = []
    string_index: dict[str, int] = {}

    def add_string(value: str) -> int:
        if value not in string_index:
            string_index[value] = len(strings)
            strings.append(value)
        return string_index[value]

    all_rows = [headers, *rows]
    sheet_rows = []
    for row_number, values in enumerate(all_rows, start=1):
        cells = []
        for column_number, value in enumerate(values, start=1):
            column = ""
            current = column_number
            while current:
                current, remainder = divmod(current - 1, 26)
                column = chr(ord("A") + remainder) + column
            ref = f"{column}{row_number}"
            if isinstance(value, (int, float)):
                cells.append(f'<c r="{ref}" t="n"><v>{value}</v></c>')
            else:
                index = add_string(str(value))
                cells.append(f'<c r="{ref}" t="s"><v>{index}</v></c>')
        sheet_rows.append(f'<row r="{row_number}">{"".join(cells)}</row>')

    shared = (
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'count="{len(strings)}" uniqueCount="{len(strings)}">'
        + "".join(f"<si><t>{escape(value)}</t></si>" for value in strings)
        + "</sst>"
    )
    sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData></worksheet>'
    )
    workbook_xml = (
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Online Retail" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    relationships = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/></Relationships>'
    )
    workbook_buffer = tempfile.SpooledTemporaryFile()
    with zipfile.ZipFile(workbook_buffer, "w", compression=zipfile.ZIP_DEFLATED) as workbook:
        workbook.writestr("xl/workbook.xml", workbook_xml)
        workbook.writestr("xl/_rels/workbook.xml.rels", relationships)
        workbook.writestr("xl/sharedStrings.xml", shared)
        workbook.writestr("xl/worksheets/sheet1.xml", sheet)
    workbook_buffer.seek(0)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Online Retail.xlsx", workbook_buffer.read())


def source_manifest() -> dict:
    return {
        "schema_version": 1,
        "dataset_revision": "m3-uci-online-retail-qualification-v1",
        "qualification_eligible": True,
        "purpose": "test fixture",
        "source_dataset_id": "uci-352",
        "source_title": "Online Retail",
        "source_url": "https://archive.ics.uci.edu/dataset/352/online+retail",
        "download_url": "https://archive.ics.uci.edu/static/public/352/online+retail.zip",
        "doi": "10.24432/C5BW33",
        "license": "CC BY 4.0",
        "citation": "Chen, D. (2015). Online Retail [Dataset]. UCI Machine Learning Repository.",
        "source_archive_sha256": None,
        "expected_dataset_sha256": None,
        "transformation_version": "m3-uci-online-retail-transform-v1",
        "sampling_seed": 42,
        "max_tenants": 2,
        "records_per_tenant": 3,
        "min_shared_skus": 3,
        "excluded_source_columns": ["InvoiceNo", "InvoiceDate", "CustomerID"],
        "tenant_mapping": "opaque test tenant mapping",
        "privacy_note": "raw customer IDs and invoices are discarded",
    }


class M3QualificationDatasetTests(unittest.TestCase):
    def test_builds_deterministic_privacy_minimized_cross_tenant_dataset(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "online-retail.zip"
            manifest_path = root / "manifest.json"
            build_source_archive(archive)
            manifest_path.write_text(json.dumps(source_manifest()), encoding="utf-8")

            payload, summary = MODULE.build_dataset(
                archive, manifest_path, allow_unpinned_source=True
            )
            second_payload, second_summary = MODULE.build_dataset(
                archive, manifest_path, allow_unpinned_source=True
            )

            self.assertEqual(payload["dataset_sha256"], second_payload["dataset_sha256"])
            self.assertEqual(summary, second_summary)
            self.assertEqual(summary["valid_source_rows"], 6)
            self.assertEqual(summary["tenant_count"], 2)
            self.assertEqual(summary["record_count"], 6)
            self.assertEqual(len(summary["cross_tenant_shared_skus"]), 3)

            tenant_skus = {
                tenant_id: {
                    item["sku"] for item in payload["records"]
                    if item["tenant_id"] == tenant_id
                }
                for tenant_id in ("tenant-0001", "tenant-0002")
            }
            self.assertEqual(tenant_skus["tenant-0001"], tenant_skus["tenant-0002"])
            self.assertTrue(set(payload["cross_tenant_shared_skus"]).issubset(tenant_skus["tenant-0001"]))
            self.assertTrue(payload["legacy_records"])
            self.assertTrue(all("description" not in item for item in payload["legacy_records"]))
            self.assertTrue(all("description" in item for item in payload["records"]))

            serialized = MODULE.canonical_json_bytes(payload).decode("utf-8")
            for forbidden in ("10001", "20002", "536365", "2010-12-01"):
                self.assertNotIn(forbidden, serialized)
            self.assertIn("CC BY 4.0", serialized)
            self.assertIn("10.24432/C5BW33", serialized)

    def test_requires_pinned_source_and_derived_dataset_digests(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "online-retail.zip"
            manifest_path = root / "manifest.json"
            build_source_archive(archive)
            manifest = source_manifest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaisesRegex(MODULE.QualificationDatasetError, "archive SHA-256 is not pinned"):
                MODULE.build_dataset(archive, manifest_path)

            _, summary = MODULE.build_dataset(archive, manifest_path, allow_unpinned_source=True)
            manifest["source_archive_sha256"] = summary["source_archive_sha256"]
            manifest["expected_workbook_sha256"] = summary["source_workbook_sha256"]
            manifest["expected_dataset_sha256"] = summary["derived_dataset_sha256"]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            _, pinned_summary = MODULE.build_dataset(archive, manifest_path)
            self.assertEqual(pinned_summary, summary)

            manifest["source_archive_sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(MODULE.QualificationDatasetError, "archive SHA-256"):
                MODULE.build_dataset(archive, manifest_path)

            manifest["source_archive_sha256"] = summary["source_archive_sha256"]
            manifest["expected_workbook_sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(MODULE.QualificationDatasetError, "workbook SHA-256"):
                MODULE.build_dataset(archive, manifest_path)

            manifest["expected_workbook_sha256"] = summary["source_workbook_sha256"]
            manifest["expected_dataset_sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(MODULE.QualificationDatasetError, "derived qualification dataset SHA-256"):
                MODULE.build_dataset(archive, manifest_path)

    def test_rejects_unlicensed_or_nonqualification_source_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "online-retail.zip"
            manifest_path = root / "manifest.json"
            build_source_archive(archive)
            manifest = source_manifest()
            manifest["license"] = "Unknown"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(MODULE.QualificationDatasetError, "license or DOI"):
                MODULE.build_dataset(archive, manifest_path, allow_unpinned_source=True)

            manifest["license"] = "CC BY 4.0"
            manifest["qualification_eligible"] = False
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(MODULE.QualificationDatasetError, "not marked qualification-eligible"):
                MODULE.build_dataset(archive, manifest_path, allow_unpinned_source=True)


if __name__ == "__main__":
    unittest.main()
