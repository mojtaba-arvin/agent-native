#!/usr/bin/env python3
"""Publish sanitized T02 measured-run evidence to a unique public GitHub Release."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "https://api.github.com"
REPO = "mojtaba-arvin/agent-native"
CANDIDATES = ("rust", "go")
PAIR_RE = re.compile(r"pair-[0-9]{2}\Z")
SOURCE_RE = re.compile(r"[0-9a-f]{40}\Z")
IMAGE_RE = re.compile(r"ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}\Z")
REJECT_KEY = re.compile(r"(?:dsn|password|passwd|secret|credential|private.?key|token(?!_hmac_key_sha256)|docker.?config|username)", re.I)
SENSITIVE_KEY = re.compile(
    r"(?:host.?fingerprint|host.?probe.?sha|token.?hmac.?key|system.?identifier|server.?addr|server.?port|postmaster|^host$|"
    r"data.?directory|config.?file|hba.?file|ident.?file|ssl.*file|primary.?conninfo|restore.?command|"
    r"unix.?socket|log.?directory|temp.?directory|archive.?command|hostname|machine.?id|"
    r"mac.?address|ip.?address|database$)", re.I
)
SECRET_VALUE = re.compile(
    r"(?:postgres(?:ql)?://|Bearer\s+[A-Za-z0-9._~-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----)", re.I
)
BASE_FILES = {
    "run_manifest.json", "candidate_cgroup.json", "postgres_cgroup.json",
    "request_schedule.json", "fixtures.json", "run_manifest.sha256",
}
LOAD_FILES = {"load/summary.json", "load/raw_trace.jsonl"}
WARM_FILES = {
    "phase_manifest.json", "request_schedule.json", "fixtures.json",
    "load/summary.json", "load/raw_trace.jsonl", "phase_manifest.sha256",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json(value) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def safe_json(value, path="$"):
    if isinstance(value, dict):
        clean = {}
        for key, child in value.items():
            if REJECT_KEY.search(str(key)):
                raise ValueError(f"disallowed credential field: {key}")
            if SENSITIVE_KEY.search(str(key)):
                continue
            clean[key] = safe_json(child, f"{path}.{key}")
        return clean
    if isinstance(value, list):
        return [safe_json(child, f"{path}[{i}]") for i, child in enumerate(value)]
    if isinstance(value, str):
        if SECRET_VALUE.search(value) or re.search(r"(?:^|\s)(?:/home/|/root/|/Users/|/var/|/etc/|/tmp/|/opt/|/mnt/|/srv/|/run/|/data/|/workspace/)", value) or re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", value):
            raise ValueError(f"credential or private host path detected in {path}")
        return value
    return value


def expected_paths(evidence: Path, pairs: list[dict]) -> set[str]:
    expected = {"preregistration.json", "pairs.tsv", "attempt.json", "cohort_manifest.json", "cohort_manifest.sha256"}
    for pair in pairs:
        pair_id = pair.get("pair_id")
        if not isinstance(pair_id, str) or not PAIR_RE.fullmatch(pair_id):
            raise ValueError("invalid preregistered pair identifier")
        for candidate in CANDIDATES:
            for suffix in BASE_FILES:
                expected.add(f"{pair_id}/{candidate}/{suffix}")
            for suffix in LOAD_FILES:
                expected.add(f"{pair_id}/{candidate}/{suffix}")
            for suffix in WARM_FILES:
                expected.add(f"{pair_id}/{candidate}-warmup/{suffix}")
    return expected


def build_bundle(evidence: Path, source_sha: str, image_ref: str, prereg_sha: str,
                 status: str, diagnostic_code: str, run_id: str, archive: Path) -> dict:
    if status not in {"completed", "failed", "interrupted"}:
        raise ValueError("invalid attempt status")
    if not SOURCE_RE.fullmatch(source_sha) or not IMAGE_RE.fullmatch(image_ref):
        raise ValueError("invalid immutable source/image identity")
    prereg_path = evidence / "preregistration.json"
    if not prereg_path.is_file() or sha256_file(prereg_path) != prereg_sha:
        raise ValueError("preregistration is missing or its SHA-256 changed")
    prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
    if prereg.get("status") != "frozen" or prereg.get("source_sha") != source_sha or prereg.get("image_ref") != image_ref:
        raise ValueError("preregistration identity/status mismatch")
    pairs = prereg.get("pairs")
    if not isinstance(pairs, list) or len(pairs) != 10:
        raise ValueError("preregistration must contain exactly ten matched pairs")
    expected = expected_paths(evidence, pairs)
    present = {p.relative_to(evidence).as_posix() for p in evidence.rglob("*") if p.is_file()}
    unexpected = present - expected
    if unexpected:
        raise ValueError("refusing non-allow-listed files: " + ", ".join(sorted(unexpected)))
    if status == "completed":
        required = expected - {"preregistration.json", "pairs.tsv", "attempt.json"}
        missing = required - present
        if missing:
            raise ValueError("completed cohort is missing required evidence: " + ", ".join(sorted(missing)))
    for rel in sorted(p for p in present if p.endswith(".sha256")):
        sidecar = evidence / rel
        target_name = sidecar.read_text(encoding="ascii").strip().split()[-1]
        target = sidecar.parent / target_name
        if not target.is_file() or sha256_file(target) != sidecar.read_text(encoding="ascii").strip().split()[0]:
            raise ValueError(f"checksum sidecar mismatch: {rel}")
    staged = {}
    for pair in pairs:
        pair_id = pair["pair_id"]
        for candidate in CANDIDATES:
            rel = f"{pair_id}/{candidate}/run_manifest.json"
            path = evidence / rel
            if path.is_file():
                data = safe_json(json.loads(path.read_text(encoding="utf-8")))
                staged[rel] = canonical_json(data)
            warm_rel = f"{pair_id}/{candidate}-warmup/phase_manifest.json"
            warm_path = evidence / warm_rel
            if warm_path.is_file():
                staged[warm_rel] = canonical_json(safe_json(json.loads(warm_path.read_text(encoding="utf-8"))))
    for rel in sorted(present - {"preregistration.json", "pairs.tsv", "attempt.json"}):
        path = evidence / rel
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"non-regular evidence path: {rel}")
        if rel.endswith(".sha256"):
            continue
        if rel.endswith(".json") and rel not in staged:
            staged[rel] = canonical_json(safe_json(json.loads(path.read_text(encoding="utf-8"))))
        elif rel.endswith(".jsonl"):
            raw = path.read_bytes()
            for line_number, line in enumerate(raw.splitlines(), 1):
                safe_json(json.loads(line), f"{rel}:{line_number}")
            staged[rel] = raw
    # Rebuild the cohort manifest against the sanitized run-manifest bytes.
    cohort_path = evidence / "cohort_manifest.json"
    if cohort_path.is_file():
        cohort = safe_json(json.loads(cohort_path.read_text(encoding="utf-8")))
        for pair in cohort.get("pairs", []):
            pair_id = pair.get("pair_id")
            for candidate in CANDIDATES:
                run = (pair.get("runs") or {}).get(candidate)
                rel = f"{pair_id}/{candidate}/run_manifest.json"
                if isinstance(run, dict) and rel in staged:
                    run["run_manifest_sha256"] = sha256_bytes(staged[rel])
        staged["cohort_manifest.json"] = canonical_json(cohort)
    elif status == "completed":
        raise ValueError("completed cohort is missing cohort_manifest.json")
    attempt_path = evidence / "attempt.json"
    if attempt_path.is_file():
        attempt = json.loads(attempt_path.read_text(encoding="utf-8"))
        if attempt.get("run_id") != run_id or attempt.get("source_sha") != source_sha or attempt.get("image_ref") != image_ref or attempt.get("preregistration_sha256") != prereg_sha or attempt.get("status") != status:
            raise ValueError("persisted attempt identity does not match publication")
        attempt = safe_json(attempt)
        attempt["diagnostic_code"] = diagnostic_code if status != "completed" else None
    else:
        attempt = {
            "schema_version": 1, "task": "T02-measured-cohort", "run_id": run_id,
            "status": status, "diagnostic_code": diagnostic_code if status != "completed" else None,
            "source_sha": source_sha, "image_ref": image_ref,
            "preregistration_sha256": prereg_sha,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "capacity_evidence_authorized": False, "selection_authorized": False,
            "decision": "not_selected",
        }
    staged["attempt.json"] = canonical_json(attempt)
    manifest = {
        "schema_version": 1, "run_id": run_id, "task": "T02-measured-cohort",
        "status": status, "source_sha": source_sha, "image_ref": image_ref,
        "preregistration_sha256": prereg_sha,
        "files": {name: sha256_bytes(data) for name, data in sorted(staged.items())},
    }
    staged["evidence-manifest.json"] = canonical_json(manifest)
    checksums = "".join(f"{manifest['files'][name]}  {name}\n" for name in sorted(manifest["files"]))
    checksums += f"{sha256_bytes(staged['evidence-manifest.json'])}  evidence-manifest.json\n"
    staged["checksums.sha256"] = checksums.encode("ascii")
    import gzip
    import io
    with archive.open("wb") as raw_archive:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_archive, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as tar:
                for name, data in sorted(staged.items()):
                    info = tarfile.TarInfo(f"T02/{run_id}/{name}")
                    info.size = len(data)
                    info.mode = 0o644
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    info.mtime = 0
                    tar.addfile(info, io.BytesIO(data))
    with tarfile.open(archive, "r:gz") as tar:
        names = {m.name for m in tar.getmembers()}
        expected_names = {f"T02/{run_id}/{name}" for name in staged}
        if names != expected_names or any(not m.isfile() for m in tar.getmembers()):
            raise ValueError("archive failed exact allow-list verification")
    return {"attempt": attempt, "manifest": manifest}


def request(method: str, url: str, token: str, payload=None, content_type="application/vnd.github+json"):
    body = payload if content_type == "application/octet-stream" else (json.dumps(payload).encode() if payload is not None else None)
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/octet-stream" if method == "GET" and content_type == "application/octet-stream" else "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "agent-native-t02-measured-publisher",
        "Content-Type": content_type,
    }
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    for attempt in range(1, 6):
        try:
            with urllib.request.urlopen(req, timeout=300) as response:
                return response.read(), dict(response.headers)
        except urllib.error.HTTPError as error:
            retryable = error.code in {408, 425, 429, 500, 502, 503, 504} or (
                error.code == 403 and error.headers.get("X-RateLimit-Remaining") == "0"
            )
            if not retryable or attempt == 5:
                raise
            delay = min(60, int(error.headers.get("Retry-After", "0") or 0) or attempt * 5)
            time.sleep(delay)
        except urllib.error.URLError:
            if attempt == 5:
                raise
            time.sleep(min(60, attempt * 5))
    raise RuntimeError("GitHub API retry loop exhausted")


def api_json(method, path, token, payload=None):
    raw, _ = request(method, API + path, token, payload)
    return json.loads(raw) if raw else {}


def publish(evidence: Path, source_sha: str, image_ref: str, prereg_sha: str,
            status: str, diagnostic_code: str = "none") -> dict:
    token = os.environ.get("GH_TOKEN", "")
    if not token:
        raise RuntimeError("GH_TOKEN is required through a protected environment")
    attempt_path = evidence / "attempt.json"
    if attempt_path.is_file():
        prior = json.loads(attempt_path.read_text(encoding="utf-8"))
        run_id = prior.get("run_id")
        if not isinstance(run_id, str) or not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}", run_id):
            raise ValueError("invalid persisted T02 run ID")
        if prior.get("source_sha") != source_sha or prior.get("image_ref") != image_ref or prior.get("preregistration_sha256") != prereg_sha or prior.get("status") != status:
            raise ValueError("persisted attempt differs from retry inputs")
    else:
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(6)
        attempt_path.write_bytes(canonical_json({
            "schema_version": 1, "task": "T02-measured-cohort", "run_id": run_id,
            "status": status, "diagnostic_code": diagnostic_code if status != "completed" else None,
            "source_sha": source_sha, "image_ref": image_ref, "preregistration_sha256": prereg_sha,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "capacity_evidence_authorized": False, "selection_authorized": False, "decision": "not_selected",
        }))
    tag = "t02-measured-" + run_id
    asset_name = "t02-measured-evidence-" + run_id + ".tar.gz"
    archive = evidence.parent / asset_name
    built = build_bundle(evidence, source_sha, image_ref, prereg_sha, status, diagnostic_code, run_id, archive)
    data = archive.read_bytes()
    archive_sha = sha256_bytes(data)
    try:
        release = api_json("GET", f"/repos/{REPO}/releases/tags/{tag}", token)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        release = api_json("POST", f"/repos/{REPO}/releases", token, {
            "tag_name": tag, "target_commitish": source_sha, "name": "T02 measured attempt " + run_id,
            "body": (
                "PUBLIC, sanitized T02 measured-run attempt evidence.\n\n"
                f"Status: {status}\nSource SHA: {source_sha}\nImage: {image_ref}\n"
                f"Preregistration SHA-256: {prereg_sha}\n"
                "This is an evidence publication, not a runtime selection or capacity approval."
            ), "draft": False, "prerelease": False,
        })
    asset = next((item for item in release.get("assets", []) if item.get("name") == asset_name), None)
    if asset is not None:
        downloaded, _ = request("GET", f"{API}/repos/{REPO}/releases/assets/{int(asset['id'])}", token, None, "application/octet-stream")
        if int(asset.get("size", -1)) != len(data) or len(downloaded) != len(data) or sha256_bytes(downloaded) != archive_sha:
            raise RuntimeError("existing run asset differs from the retry payload")
    else:
        upload_url = release["upload_url"].split("{", 1)[0] + "?name=" + urllib.parse.quote(asset_name)
        raw, _ = request("POST", upload_url, token, data, "application/octet-stream")
        asset = json.loads(raw)
        if asset.get("name") != asset_name or asset.get("state") != "uploaded" or int(asset.get("size", -1)) != len(data):
            raise RuntimeError("GitHub upload metadata mismatch")
        downloaded, _ = request("GET", f"{API}/repos/{REPO}/releases/assets/{int(asset['id'])}", token, None, "application/octet-stream")
        if len(downloaded) != len(data) or sha256_bytes(downloaded) != archive_sha:
            raise RuntimeError("GitHub read-back size/SHA-256 verification failed")
    manifest_sha = sha256_bytes(canonical_json(built["manifest"]))
    receipt_name = "t02-measured-receipt-" + run_id + ".json"
    receipt_document = {
        "schema_version": 1, "task": "T02-measured-cohort", "status": "verified",
        "run_id": run_id, "attempt_status": status,
        "diagnostic_code": diagnostic_code if status != "completed" else None,
        "release_url": release["html_url"], "asset_url": asset.get("browser_download_url"),
        "asset_name": asset_name, "asset_size": len(data), "asset_sha256": archive_sha,
        "source_sha": source_sha, "image_ref": image_ref,
        "preregistration_sha256": prereg_sha, "evidence_manifest_sha256": manifest_sha,
        "receipt_name": receipt_name,
    }
    receipt_bytes = canonical_json(receipt_document)
    receipt_sha = sha256_bytes(receipt_bytes)
    receipt_asset = next((item for item in release.get("assets", []) if item.get("name") == receipt_name), None)
    if receipt_asset is not None:
        receipt_downloaded, _ = request("GET", f"{API}/repos/{REPO}/releases/assets/{int(receipt_asset['id'])}", token, None, "application/octet-stream")
        if int(receipt_asset.get("size", -1)) != len(receipt_bytes) or len(receipt_downloaded) != len(receipt_bytes) or sha256_bytes(receipt_downloaded) != receipt_sha:
            raise RuntimeError("existing receipt asset differs from the retry payload")
    else:
        receipt_upload_url = release["upload_url"].split("{", 1)[0] + "?name=" + urllib.parse.quote(receipt_name)
        receipt_raw, _ = request("POST", receipt_upload_url, token, receipt_bytes, "application/octet-stream")
        receipt_asset = json.loads(receipt_raw)
        if receipt_asset.get("name") != receipt_name or receipt_asset.get("state") != "uploaded" or int(receipt_asset.get("size", -1)) != len(receipt_bytes):
            raise RuntimeError("GitHub receipt upload metadata mismatch")
        receipt_downloaded, _ = request("GET", f"{API}/repos/{REPO}/releases/assets/{int(receipt_asset['id'])}", token, None, "application/octet-stream")
        if len(receipt_downloaded) != len(receipt_bytes) or sha256_bytes(receipt_downloaded) != receipt_sha:
            raise RuntimeError("GitHub receipt read-back size/SHA-256 verification failed")
    release_body = (
        f"Public, sanitized T02 measured-run attempt evidence.\nStatus: {status}\n"
        f"Source SHA: {source_sha}\nImage: {image_ref}\nPreregistration SHA-256: {prereg_sha}\n"
        f"Evidence asset: {asset_name}\nEvidence SHA-256: {archive_sha}\n"
        f"Receipt asset: {receipt_name}\nReceipt SHA-256: {receipt_sha}\n"
        "This is an evidence publication, not a runtime selection or capacity approval."
    )
    api_json("PATCH", f"/repos/{REPO}/releases/{int(release['id'])}", token, {"body": release_body})
    receipt = {
        **receipt_document,
        "receipt_url": receipt_asset.get("browser_download_url"),
        "receipt_sha256": receipt_sha,
        "manifest": built["manifest"],
    }
    archive.unlink(missing_ok=True)
    print(json.dumps(receipt, sort_keys=True))
    return receipt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-dir", required=True, type=Path)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--image-ref", required=True)
    parser.add_argument("--prereg-sha256", required=True)
    parser.add_argument("--status", choices=("completed", "failed", "interrupted"), required=True)
    parser.add_argument("--diagnostic-code", default="none")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", args.diagnostic_code):
        raise SystemExit("diagnostic code must be a stable lowercase identifier")
    publish(args.evidence_dir.resolve(), args.source_sha, args.image_ref, args.prereg_sha256, args.status, args.diagnostic_code)


if __name__ == "__main__":
    main()
