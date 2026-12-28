#!/usr/bin/env python3
"""Build a deterministic, privacy-minimized M3 qualification source from UCI Online Retail.

The raw UCI workbook is never committed or uploaded. This host-side preparation step
produces a small sanitized JSON input that is mounted read-only into the isolated
evaluator container. Customer IDs are used only to derive opaque tenant labels and
are discarded before output; invoice IDs and timestamps are never emitted.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import unicodedata
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterator
import xml.etree.ElementTree as ET


MAIN_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DOC_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
DEFAULT_MANIFEST = Path("experiments/e007/reference-fixtures/m3-qualification-source.json")
REQUIRED_COLUMNS = {
    "InvoiceNo", "StockCode", "Description", "Quantity",
    "UnitPrice", "CustomerID", "Country",
}
MONEY_QUANTUM = Decimal("0.01")


class QualificationDatasetError(ValueError):
    """Raised when the public source cannot produce a pinned qualification dataset."""


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stable_rank(seed: int, value: str) -> str:
    return hashlib.sha256(f"{seed}\0{value}".encode("utf-8")).hexdigest()


def normalize_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(normalized.split())


def _column_index(cell_ref: str) -> int:
    letters = re.match(r"[A-Z]+", cell_ref.upper())
    if not letters:
        raise QualificationDatasetError(f"invalid XLSX cell reference: {cell_ref!r}")
    value = 0
    for char in letters.group(0):
        value = value * 26 + ord(char) - ord("A") + 1
    return value


def _shared_strings(workbook: zipfile.ZipFile) -> list[str]:
    try:
        stream = workbook.open("xl/sharedStrings.xml")
    except KeyError:
        return []
    values: list[str] = []
    with stream:
        for _, element in ET.iterparse(stream, events=("end",)):
            if element.tag == MAIN_NS + "si":
                values.append("".join(
                    text.text or "" for text in element.iter(MAIN_NS + "t")
                ))
                element.clear()
    return values


def _first_sheet_path(workbook: zipfile.ZipFile) -> str:
    try:
        book_root = ET.fromstring(workbook.read("xl/workbook.xml"))
        rel_root = ET.fromstring(workbook.read("xl/_rels/workbook.xml.rels"))
    except KeyError as exc:
        raise QualificationDatasetError("workbook is missing required XLSX metadata") from exc
    sheet = book_root.find(f"{MAIN_NS}sheets/{MAIN_NS}sheet")
    if sheet is None:
        raise QualificationDatasetError("workbook contains no worksheet")
    relation_id = sheet.attrib.get(DOC_REL_NS + "id")
    if not relation_id:
        raise QualificationDatasetError("first worksheet has no relationship ID")
    target = next(
        (item.attrib.get("Target") for item in rel_root.findall(PKG_REL_NS + "Relationship")
         if item.attrib.get("Id") == relation_id),
        None,
    )
    if not target:
        raise QualificationDatasetError("first worksheet relationship is missing")
    if target.startswith("/"):
        path = target.lstrip("/")
    elif target.startswith("xl/"):
        path = target
    else:
        path = "xl/" + target
    if path not in workbook.namelist():
        raise QualificationDatasetError(f"worksheet path is missing: {path}")
    return path


def iter_online_retail_rows(workbook_bytes: bytes) -> Iterator[dict[str, str]]:
    """Read the single-sheet UCI XLSX with the standard library only."""
    try:
        workbook = zipfile.ZipFile(io.BytesIO(workbook_bytes))
    except zipfile.BadZipFile as exc:
        raise QualificationDatasetError("UCI archive member is not a valid XLSX workbook") from exc
    with workbook:
        strings = _shared_strings(workbook)
        sheet_path = _first_sheet_path(workbook)
        with workbook.open(sheet_path) as stream:
            headers: dict[int, str] | None = None
            for _, element in ET.iterparse(stream, events=("end",)):
                if element.tag != MAIN_NS + "row":
                    continue
                cells: dict[int, str] = {}
                for cell in element.findall(MAIN_NS + "c"):
                    column = _column_index(cell.attrib.get("r", ""))
                    cell_type = cell.attrib.get("t", "")
                    value_element = cell.find(MAIN_NS + "v")
                    value = value_element.text if value_element is not None else ""
                    if cell_type == "s" and value:
                        try:
                            value = strings[int(value)]
                        except (ValueError, IndexError) as exc:
                            raise QualificationDatasetError("XLSX shared-string index is invalid") from exc
                    elif cell_type == "inlineStr":
                        value = "".join(
                            text.text or "" for text in cell.iter(MAIN_NS + "t")
                        )
                    cells[column] = value or ""
                element.clear()
                if headers is None:
                    headers = {index: value.strip() for index, value in cells.items()}
                    missing = REQUIRED_COLUMNS - set(headers.values())
                    if missing:
                        raise QualificationDatasetError(
                            "UCI workbook is missing columns: " + ", ".join(sorted(missing))
                        )
                    continue
                row = {name: cells.get(index, "") for index, name in headers.items()}
                yield row
            if headers is None:
                raise QualificationDatasetError("UCI workbook has no header row")


def _customer_key(raw: str) -> str | None:
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value <= 0 or value != value.to_integral_value():
        return None
    return str(int(value))


def _positive_integer(raw: str) -> int | None:
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value <= 0 or value != value.to_integral_value():
        return None
    return int(value)


def _positive_price(raw: str) -> Decimal | None:
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value <= 0:
        return None
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _load_source_workbook(archive_path: Path) -> tuple[bytes, str]:
    try:
        with zipfile.ZipFile(archive_path) as archive:
            candidates = [
                name for name in archive.namelist()
                if Path(name).name.casefold() == "online retail.xlsx"
            ]
            if len(candidates) != 1:
                raise QualificationDatasetError(
                    "UCI archive must contain exactly one Online Retail.xlsx workbook"
                )
            workbook_bytes = archive.read(candidates[0])
    except zipfile.BadZipFile as exc:
        raise QualificationDatasetError("UCI source archive is not a valid ZIP file") from exc
    return workbook_bytes, hashlib.sha256(workbook_bytes).hexdigest()


def _aggregate_rows(rows: Iterator[dict[str, str]]) -> tuple[dict[str, Any], int]:
    aggregates: dict[tuple[str, str], dict[str, Any]] = {}
    valid_source_rows = 0
    for row in rows:
        invoice = row.get("InvoiceNo", "").strip()
        if invoice.casefold().startswith("c"):
            continue
        customer = _customer_key(row.get("CustomerID", ""))
        stock_code = row.get("StockCode", "").strip().upper()
        description = " ".join(row.get("Description", "").split())
        country = " ".join(row.get("Country", "").split())
        quantity = _positive_integer(row.get("Quantity", ""))
        price = _positive_price(row.get("UnitPrice", ""))
        if not customer or not stock_code or not description or not country:
            continue
        if quantity is None or price is None:
            continue
        key = (customer, stock_code)
        item = aggregates.setdefault(key, {
            "country_counts": Counter(),
            "description_counts": Counter(),
            "quantity_sold": 0,
            "revenue_gbp": Decimal("0"),
        })
        item["country_counts"][country] += 1
        item["description_counts"][description] += 1
        item["quantity_sold"] += quantity
        item["revenue_gbp"] += price * quantity
        valid_source_rows += 1
    if not aggregates:
        raise QualificationDatasetError("UCI workbook produced no valid product records")
    return aggregates, valid_source_rows


def _select_records(
    aggregates: dict[tuple[str, str], dict[str, Any]],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    seed = int(manifest["sampling_seed"])
    max_tenants = int(manifest["max_tenants"])
    per_tenant = int(manifest["records_per_tenant"])
    min_shared = int(manifest["min_shared_skus"])

    customer_items: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    customer_countries: dict[str, Counter[str]] = defaultdict(Counter)
    for (customer, stock_code), value in aggregates.items():
        country = sorted(
            value["country_counts"].items(),
            key=lambda item: (-item[1], item[0].casefold()),
        )[0][0]
        description = sorted(
            value["description_counts"].items(),
            key=lambda item: (-item[1], item[0].casefold()),
        )[0][0]
        quantity = int(value["quantity_sold"])
        unit_price = (value["revenue_gbp"] / quantity).quantize(
            MONEY_QUANTUM, rounding=ROUND_HALF_UP
        )
        customer_items[customer][stock_code] = {
            "sku": stock_code,
            "description": description,
            "normalized_name": normalize_name(description),
            "unit_price_gbp": format(unit_price, "f"),
            "quantity_sold": quantity,
            "country": country,
        }
        customer_countries[customer][country] += 1

    candidates_by_country: dict[str, list[str]] = defaultdict(list)
    for customer, items in customer_items.items():
        if len(items) >= per_tenant:
            country = sorted(
                customer_countries[customer].items(),
                key=lambda item: (-item[1], item[0].casefold()),
            )[0][0]
            candidates_by_country[country].append(customer)
    countries = sorted(
        candidates_by_country,
        key=lambda country: (-len(candidates_by_country[country]), country.casefold()),
    )[:8]
    candidates: list[str] = []
    for country in countries:
        candidates.extend(sorted(
            candidates_by_country[country],
            key=lambda customer: (-len(customer_items[customer]), stable_rank(seed, customer)),
        )[:60])
    candidates = list(dict.fromkeys(candidates))
    if len(candidates) < 2:
        raise QualificationDatasetError("source has fewer than two eligible customer partitions")

    pair_candidates: list[tuple[int, str, str, str, list[str]]] = []
    for index, first in enumerate(candidates):
        first_country = next(iter(customer_items[first].values()))["country"]
        first_skus = set(customer_items[first])
        for second in candidates[index + 1:]:
            second_country = next(iter(customer_items[second].values()))["country"]
            if first_country == second_country:
                continue
            shared = first_skus & set(customer_items[second])
            if len(shared) < min_shared:
                continue
            rank = stable_rank(seed, first + "|" + second)
            pair_candidates.append((-len(shared), rank, first, second, sorted(
                shared, key=lambda sku: stable_rank(seed, first + "|" + second + "|" + sku)
            )))
    if not pair_candidates:
        raise QualificationDatasetError(
            f"could not find two country-distinct tenants with {min_shared} shared SKUs"
        )
    pair_candidates.sort()
    _, _, first, second, shared_skus = pair_candidates[0]
    selected = [first, second]
    selected_countries = {
        next(iter(customer_items[first].values()))["country"],
        next(iter(customer_items[second].values()))["country"],
    }
    for customer in sorted(candidates, key=lambda value: stable_rank(seed, value)):
        if customer in selected:
            continue
        country = next(iter(customer_items[customer].values()))["country"]
        if country in selected_countries:
            continue
        selected.append(customer)
        selected_countries.add(country)
        if len(selected) >= max_tenants:
            break

    tenants: list[dict[str, str]] = []
    records: list[dict[str, Any]] = []
    for tenant_index, customer in enumerate(selected, start=1):
        tenant_id = f"tenant-{tenant_index:04d}"
        items = customer_items[customer]
        if customer in (first, second):
            preferred = [
                sku for sku in shared_skus
                if sku in items
            ]
        else:
            preferred = []
        remaining = sorted(
            (sku for sku in items if sku not in preferred),
            key=lambda sku: stable_rank(seed, customer + "|" + sku),
        )
        selected_skus = (preferred + remaining)[:per_tenant]
        country = items[selected_skus[0]]["country"]
        tenants.append({"tenant_id": tenant_id, "country": country})
        for sku in selected_skus:
            item = items[sku]
            records.append({
                "record_id": f"{tenant_id}:{sku}",
                "tenant_id": tenant_id,
                "sku": item["sku"],
                "normalized_name": item["normalized_name"],
                "description": item["description"],
                "unit_price_gbp": item["unit_price_gbp"],
                "quantity_sold": item["quantity_sold"],
                "country": item["country"],
            })
    if len(tenants) < 2:
        raise QualificationDatasetError("qualification dataset requires at least two tenants")
    required_shared_skus = shared_skus[:min_shared]
    for tenant_id in ("tenant-0001", "tenant-0002"):
        tenant_skus = {
            record["sku"] for record in records if record["tenant_id"] == tenant_id
        }
        if not set(required_shared_skus).issubset(tenant_skus):
            raise QualificationDatasetError("selected shared SKU coverage was lost during sampling")

    legacy_records = []
    for record in records:
        if int(stable_rank(seed, record["record_id"])[:8], 16) % 3 == 0:
            legacy_records.append({
                key: value for key, value in record.items() if key != "description"
            })
    if not legacy_records:
        legacy_records.append({
            key: value for key, value in records[0].items() if key != "description"
        })

    records.sort(key=lambda item: (item["tenant_id"], item["normalized_name"], item["sku"]))
    legacy_records.sort(key=lambda item: (item["tenant_id"], item["normalized_name"], item["sku"]))
    return {
        "tenants": tenants,
        "records": records,
        "legacy_records": legacy_records,
        "cross_tenant_shared_skus": required_shared_skus,
    }


def build_dataset(
    archive_path: Path,
    source_manifest_path: Path = DEFAULT_MANIFEST,
    *,
    allow_unpinned_source: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest = json.loads(source_manifest_path.read_text(encoding="utf-8"))
    if manifest.get("qualification_eligible") is not True:
        raise QualificationDatasetError("source manifest is not marked qualification-eligible")
    if manifest.get("license") != "CC BY 4.0" or manifest.get("doi") != "10.24432/C5BW33":
        raise QualificationDatasetError("UCI source license or DOI does not match the reviewed provenance")
    if not manifest.get("source_url", "").startswith("https://archive.ics.uci.edu/"):
        raise QualificationDatasetError("qualification source URL must remain on the official UCI domain")
    if not manifest.get("download_url", "").startswith("https://archive.ics.uci.edu/"):
        raise QualificationDatasetError("qualification download URL must remain on the official UCI domain")
    max_tenants = int(manifest["max_tenants"])
    records_per_tenant = int(manifest["records_per_tenant"])
    min_shared_skus = int(manifest["min_shared_skus"])
    if max_tenants < 2 or records_per_tenant < 1 or min_shared_skus < 1:
        raise QualificationDatasetError("qualification sampling limits must be positive and include two tenants")
    if min_shared_skus > records_per_tenant:
        raise QualificationDatasetError("min_shared_skus cannot exceed records_per_tenant")
    archive_sha = sha256_file(archive_path)
    expected_archive_sha = manifest.get("source_archive_sha256")
    if expected_archive_sha:
        if archive_sha != expected_archive_sha:
            raise QualificationDatasetError("UCI source archive SHA-256 does not match the pinned manifest")
    elif not allow_unpinned_source:
        raise QualificationDatasetError("source archive SHA-256 is not pinned")

    workbook_bytes, workbook_sha = _load_source_workbook(archive_path)
    expected_workbook_sha = manifest.get("expected_workbook_sha256")
    if expected_workbook_sha:
        if workbook_sha != expected_workbook_sha:
            raise QualificationDatasetError("UCI source workbook SHA-256 does not match the pinned manifest")
    elif not allow_unpinned_source:
        raise QualificationDatasetError("source workbook SHA-256 is not pinned")
    aggregates, valid_rows = _aggregate_rows(iter_online_retail_rows(workbook_bytes))
    selected = _select_records(aggregates, manifest)
    payload = {
        "schema_version": 1,
        "dataset_revision": manifest["dataset_revision"],
        "source": {
            "dataset_id": manifest["source_dataset_id"],
            "title": manifest["source_title"],
            "source_url": manifest["source_url"],
            "download_url": manifest["download_url"],
            "doi": manifest["doi"],
            "license": manifest["license"],
            "citation": manifest["citation"],
            "archive_sha256": archive_sha,
            "workbook_sha256": workbook_sha,
            "valid_source_rows": valid_rows,
            "aggregated_customer_product_pairs": len(aggregates),
        },
        "transformation": {
            "version": manifest["transformation_version"],
            "sampling_seed": manifest["sampling_seed"],
            "max_tenants": manifest["max_tenants"],
            "records_per_tenant": manifest["records_per_tenant"],
            "excluded_source_columns": manifest["excluded_source_columns"],
            "tenant_mapping": manifest["tenant_mapping"],
            "privacy_note": manifest["privacy_note"],
        },
        **selected,
    }
    dataset_sha = hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
    expected_dataset_sha = manifest.get("expected_dataset_sha256")
    if expected_dataset_sha:
        if dataset_sha != expected_dataset_sha:
            raise QualificationDatasetError("derived qualification dataset SHA-256 does not match the pinned manifest")
    elif not allow_unpinned_source:
        raise QualificationDatasetError("derived qualification dataset SHA-256 is not pinned")
    payload["dataset_sha256"] = dataset_sha
    summary = {
        "dataset_revision": payload["dataset_revision"],
        "source_archive_sha256": archive_sha,
        "source_workbook_sha256": workbook_sha,
        "derived_dataset_sha256": dataset_sha,
        "valid_source_rows": valid_rows,
        "aggregated_customer_product_pairs": len(aggregates),
        "tenant_count": len(payload["tenants"]),
        "record_count": len(payload["records"]),
        "legacy_record_count": len(payload["legacy_records"]),
        "cross_tenant_shared_skus": payload["cross_tenant_shared_skus"],
        "qualification_eligible": True,
    }
    return payload, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--allow-unpinned-source", action="store_true")
    args = parser.parse_args(argv)
    try:
        payload, summary = build_dataset(
            args.archive,
            args.manifest,
            allow_unpinned_source=args.allow_unpinned_source,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(canonical_json_bytes(payload) + b"\n")
        summary_bytes = json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        if args.summary:
            args.summary.parent.mkdir(parents=True, exist_ok=True)
            args.summary.write_text(summary_bytes, encoding="utf-8")
        print(summary_bytes, end="")
        return 0
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as exc:
        print(f"m3 qualification dataset: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
