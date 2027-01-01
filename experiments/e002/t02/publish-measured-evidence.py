#!/usr/bin/env python3
"""Publish sanitized T02 measured-run evidence to a unique public GitHub Release."""
from __future__ import annotations

import argparse
import http.client
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from failure_assertions import SUITE_EXECUTOR_READY

API = "https://api.github.com"
REPO = "mojtaba-arvin/agent-native"
CANDIDATES = ("rust", "go")
PAIR_RE = re.compile(r"pair-[0-9]{2}\Z")
SOURCE_RE = re.compile(r"[0-9a-f]{40}\Z")
IMAGE_RE = re.compile(r"ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}\Z")
REDACTED_LEASE_KEY = re.compile(r"(?:^|_)lease_token$", re.I)
REJECT_KEY = re.compile(r"(?:dsn|password|passwd|secret|credential|private.?key|token(?!_hmac_key_sha256)|docker.?config|username)", re.I)
SENSITIVE_KEY = re.compile(
    r"(?:host.?fingerprint|host.?probe.?sha|candidate.?binary.?path|token.?hmac.?key|system.?identifier|server.?addr|server.?port|postmaster|^host$|"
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
FAILURE_ASSERTION_FILES = {
    "failure_assertion_suite.json",
    "failure-assertions/cancel-paused.marker",
    "failure-assertions/cancel-paused.marker.count",
    "failure-assertions/cancellation_acknowledgement.json",
    "failure-assertions/crash-paused.marker",
    "failure-assertions/crash-paused.marker.count",
    "failure-assertions/deadline-paused.marker",
    "failure-assertions/deadline-paused.marker.count",
    "failure-assertions/deadline_expiry.json",
    "failure-assertions/idempotent_replay.json",
    "failure-assertions/inbox_deduplication.json",
    "failure-assertions/outbox_publish_before_ack.json",
    "failure-assertions/overload-worker-paused.marker",
    "failure-assertions/overload-worker-paused.marker.count",
    "failure-assertions/overload_backpressure.json",
    "failure-assertions/retry-paused.marker",
    "failure-assertions/retry-paused.marker.count",
    "failure-assertions/retry_exhaustion.json",
    "failure-assertions/tenant_data_integrity.json",
    "failure-assertions/worker_crash_lease_reclaim.json",
}



def resolve_release_tag(env_key: str, prefix_key: str, default_prefix: str, run_id: str, phase: str) -> str:
    exact_tag = os.environ.get(env_key, "").strip()
    if exact_tag:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", exact_tag):
            raise ValueError(f"invalid T02 {phase} Release tag")
        return exact_tag
    prefix = os.environ.get(prefix_key, default_prefix)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", prefix):
        raise ValueError(f"invalid T02 {phase} Release tag prefix")
    return prefix + "-" + run_id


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
            # Ephemeral lease bearer tokens are expected in runtime manifests,
            # but are never part of publishable evidence. Drop only this
            # explicitly recognized field; keep rejecting every other
            # credential-bearing key.
            if REDACTED_LEASE_KEY.search(str(key)):
                continue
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
            for suffix in FAILURE_ASSERTION_FILES:
                expected.add(f"{pair_id}/{candidate}/{suffix}")
                expected.add(f"{pair_id}/{candidate}-warmup/{suffix}")
    return expected


def require_suite_executor_ready() -> None:
    if SUITE_EXECUTOR_READY is not True:
        raise ValueError("suite_executor_not_ready")


def build_bundle(evidence: Path, source_sha: str, image_ref: str, prereg_sha: str,
                 status: str, diagnostic_code: str, run_id: str, archive: Path) -> dict:
    require_suite_executor_ready()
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
            if method == "POST" and content_type == "application/octet-stream":
                raise
            retryable = error.code in {408, 425, 429, 500, 502, 503, 504} or (
                error.code == 403 and error.headers.get("X-RateLimit-Remaining") == "0"
            )
            if not retryable or attempt == 5:
                raise
            delay = min(60, int(error.headers.get("Retry-After", "0") or 0) or attempt * 5)
            time.sleep(delay)
        except (urllib.error.URLError, http.client.RemoteDisconnected, ConnectionError, TimeoutError, OSError):
            # Binary Release uploads are retried by upload_release_asset(), which
            # first reconciles the remote asset list after an ambiguous response.
            if method == "POST" and content_type == "application/octet-stream":
                raise
            if attempt == 5:
                raise
            time.sleep(min(60, attempt * 5))
    raise RuntimeError("GitHub API retry loop exhausted")


def api_json(method, path, token, payload=None):
    raw, _ = request(method, API + path, token, payload)
    return json.loads(raw) if raw else {}


def upload_release_asset(release: dict, asset_name: str, data: bytes, token: str) -> tuple[dict, dict]:
    expected_sha = sha256_bytes(data)
    upload_url = release["upload_url"].split("{", 1)[0] + "?name=" + urllib.parse.quote(asset_name)

    def verify_asset(current_release: dict):
        asset = next((item for item in current_release.get("assets", []) if item.get("name") == asset_name), None)
        if asset is None:
            return None
        downloaded, _ = request(
            "GET", f"{API}/repos/{REPO}/releases/assets/{int(asset['id'])}",
            token, None, "application/octet-stream",
        )
        if int(asset.get("size", -1)) != len(data) or len(downloaded) != len(data) or sha256_bytes(downloaded) != expected_sha:
            raise RuntimeError(f"existing Release asset differs from retry payload: {asset_name}")
        return asset

    for attempt in range(1, 6):
        existing = verify_asset(release)
        if existing is not None:
            return existing, release
        try:
            raw, _ = request("POST", upload_url, token, data, "application/octet-stream")
            asset = json.loads(raw)
            if asset.get("name") != asset_name or asset.get("state") != "uploaded" or int(asset.get("size", -1)) != len(data):
                raise RuntimeError(f"GitHub upload metadata mismatch: {asset_name}")
            downloaded, _ = request(
                "GET", f"{API}/repos/{REPO}/releases/assets/{int(asset['id'])}",
                token, None, "application/octet-stream",
            )
            if len(downloaded) != len(data) or sha256_bytes(downloaded) != expected_sha:
                raise RuntimeError(f"GitHub read-back size/SHA-256 verification failed: {asset_name}")
            return asset, release
        except (urllib.error.URLError, http.client.RemoteDisconnected, ConnectionError, TimeoutError, OSError, urllib.error.HTTPError) as error:
            if isinstance(error, urllib.error.HTTPError) and error.code not in {408, 425, 429, 500, 502, 503, 504} and not (error.code == 403 and error.headers.get("X-RateLimit-Remaining") == "0"):
                raise
            # A POST may have succeeded even when its response was lost. Always
            # refresh the Release before deciding whether another POST is safe.
            release = api_json("GET", f"/repos/{REPO}/releases/{int(release['id'])}", token)
            existing = verify_asset(release)
            if existing is not None:
                return existing, release
            if attempt == 5:
                raise
            delay = min(60, attempt * 5)
            if isinstance(error, urllib.error.HTTPError):
                delay = min(60, int(error.headers.get("Retry-After", "0") or 0) or delay)
            time.sleep(delay)
    raise RuntimeError(f"Release asset upload retries exhausted: {asset_name}")



def claim_preregistration(preregistration: Path, source_sha: str, image_ref: str,
                          prereg_sha: str, cohort_run_id: str) -> dict:
    token = os.environ.get("GH_TOKEN", "")
    if not token:
        raise RuntimeError("GH_TOKEN is required to reserve a T02 preregistration")
    if not SOURCE_RE.fullmatch(source_sha) or not IMAGE_RE.fullmatch(image_ref):
        raise ValueError("invalid immutable source/image identity")
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}", cohort_run_id):
        raise ValueError("invalid T02 cohort claim ID")
    if preregistration.is_symlink() or not preregistration.is_file():
        raise ValueError("frozen preregistration is missing or is not a regular file")
    if sha256_file(preregistration) != prereg_sha:
        raise ValueError("frozen preregistration SHA-256 mismatch")
    prereg = json.loads(preregistration.read_text(encoding="utf-8"))
    if prereg.get("status") != "frozen" or prereg.get("source_sha") != source_sha or prereg.get("image_ref") != image_ref:
        raise ValueError("frozen preregistration source/image identity mismatch")

    claim = {
        "schema_version": 1,
        "status": "claimed",
        "cohort_run_id": cohort_run_id,
        "source_sha": source_sha,
        "image_ref": image_ref,
        "preregistration_sha256": prereg_sha,
        "capacity_evidence_authorized": False,
        "selection_authorized": False,
        "decision": "not_selected",
    }
    claim_bytes = canonical_json(claim)
    tag = "t02-cohort-claim-" + prereg_sha
    marker = "t02-cohort-claim:v1\n"
    body = (
        "Global one-time T02 cohort preregistration claim.\n\n"
        + marker
        + claim_bytes.decode("utf-8")
    )

    try:
        release = api_json("GET", f"/repos/{REPO}/releases/tags/{tag}", token)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        if os.environ.get("T02_REQUIRE_GATEWAY_PRECREATED") == "1":
            gateway_request = {
                "tag": tag,
                "target_sha": source_sha,
                "name": "T02 cohort claim " + prereg_sha[:12],
                "body": body,
            }
            print("GATEWAY_CLAIM_REQUIRED:v1", file=sys.stderr, flush=True)
            print(json.dumps(gateway_request, sort_keys=True), file=sys.stderr, flush=True)
            deadline = time.monotonic() + 900
            while time.monotonic() < deadline:
                time.sleep(5)
                try:
                    release = api_json("GET", f"/repos/{REPO}/releases/tags/{tag}", token)
                    break
                except urllib.error.HTTPError as retry_error:
                    if retry_error.code != 404:
                        raise
            else:
                raise RuntimeError("timed out waiting for Gateway-precreated T02 cohort claim Release")
        else:
            try:
                release = api_json("POST", f"/repos/{REPO}/releases", token, {
                    "tag_name": tag,
                    "target_commitish": source_sha,
                    "name": "T02 cohort claim " + prereg_sha[:12],
                    "body": body,
                    "draft": False,
                    "prerelease": False,
                })
            except urllib.error.HTTPError as create_error:
                if create_error.code not in {409, 422}:
                    raise
                release = api_json("GET", f"/repos/{REPO}/releases/tags/{tag}", token)


    if release.get("tag_name") != tag or release.get("draft") or release.get("prerelease"):
        raise RuntimeError("T02 preregistration claim Release metadata is invalid")
    existing_body = release.get("body", "")
    if marker not in existing_body:
        raise RuntimeError("T02 preregistration already has a claim without verifiable metadata")
    existing_claim_text = existing_body.split(marker, 1)[1].split("\\n\\nAsset:", 1)[0].strip()
    try:
        existing_claim = json.loads(existing_claim_text)
    except json.JSONDecodeError as error:
        raise RuntimeError("T02 preregistration claim metadata is malformed") from error
    if existing_claim != claim:
        raise RuntimeError("preregistration_already_consumed: the global claim belongs to another cohort attempt")

    asset, release = upload_release_asset(release, "t02-cohort-claim.json", claim_bytes, token)
    asset_sha = sha256_bytes(claim_bytes)
    asset_size = len(claim_bytes)
    verified_body = (
        body
        + "\\n\\nAsset: t02-cohort-claim.json"
        + "\\nAsset size: " + str(asset_size)
        + "\\nAsset SHA-256: " + asset_sha
        + "\\nRead-back: verified"
    )
    release = api_json("PATCH", f"/repos/{REPO}/releases/{int(release['id'])}", token, {"body": verified_body})
    return {
        "status": "claimed",
        "cohort_run_id": cohort_run_id,
        "preregistration_sha256": prereg_sha,
        "release_url": release.get("html_url"),
        "asset_url": asset.get("browser_download_url"),
        "asset_size": asset_size,
        "asset_sha256": asset_sha,
        "readback_verified": True,
    }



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
    tag = resolve_release_tag(
        "T02_MEASURED_RELEASE_TAG",
        "T02_MEASURED_RELEASE_TAG_PREFIX",
        "t02-measured",
        run_id,
        "measured",
    )
    asset_name = "t02-measured-evidence-" + run_id + ".tar.gz"
    archive = evidence.parent / asset_name
    built = build_bundle(evidence, source_sha, image_ref, prereg_sha, status, diagnostic_code, run_id, archive)
    data = archive.read_bytes()
    archive_sha = sha256_bytes(data)
    require_gateway = os.environ.get("T02_REQUIRE_GATEWAY_PRECREATED") == "1"
    try:
        release = api_json("GET", f"/repos/{REPO}/releases/tags/{tag}", token)
    except urllib.error.HTTPError as error:
        if error.code != 404 or require_gateway:
            raise RuntimeError("Gateway-precreated T02 measured Release is missing or unreadable") from error
        release = api_json("POST", f"/repos/{REPO}/releases", token, {
            "tag_name": tag, "target_commitish": source_sha, "name": "T02 measured attempt " + run_id,
            "body": (
                "PUBLIC, sanitized T02 measured-run attempt evidence.\n\n"
                f"Status: {status}\nSource SHA: {source_sha}\nImage: {image_ref}\n"
                f"Preregistration SHA-256: {prereg_sha}\n"
                "This is an evidence publication, not a runtime selection or capacity approval."
            ), "draft": False, "prerelease": False,
        })
    if release.get("tag_name") != tag or release.get("draft") or release.get("prerelease"):
        raise RuntimeError("T02 measured Release metadata is invalid")
    gateway_binding = ""
    if require_gateway:
        body = release.get("body", "")
        workflow_run_id = os.environ.get("GITHUB_RUN_ID", "")
        workflow_run_attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
        required_markers = (
            "gateway-evidence-release:v1",
            "t02-gateway-precreated:v1",
            "role:measured",
            f"tag_name:{tag}",
            f"source_sha:{source_sha}",
            "workflow_path:.github/workflows/t02-image.yml",
            f"workflow_run_id:{workflow_run_id}",
            f"workflow_run_attempt:{workflow_run_attempt}",
        )
        if (
            not isinstance(body, str)
            or not re.fullmatch(r"[1-9][0-9]*", workflow_run_id)
            or not re.fullmatch(r"[1-9][0-9]*", workflow_run_attempt)
            or not set(required_markers).issubset(set(body.splitlines()))
        ):
            raise RuntimeError("T02 measured Release does not match the exact Gateway run binding")
        gateway_binding = "\n".join(line for line in body.splitlines() if line in required_markers)
    asset, release = upload_release_asset(release, asset_name, data, token)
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
    receipt_asset, release = upload_release_asset(release, receipt_name, receipt_bytes, token)
    summary = (
        f"Public, sanitized T02 measured-run attempt evidence.\nStatus: {status}\n"
        f"Source SHA: {source_sha}\nImage: {image_ref}\nPreregistration SHA-256: {prereg_sha}\n"
        f"Evidence asset: {asset_name}\nEvidence SHA-256: {archive_sha}\n"
        f"Receipt asset: {receipt_name}\nReceipt SHA-256: {receipt_sha}\n"
        "This is an evidence publication, not a runtime selection or capacity approval."
    )
    release_body = f"{gateway_binding}\n\n{summary}" if require_gateway else summary
    api_json("PATCH", f"/repos/{REPO}/releases/{int(release['id'])}", token, {"body": release_body})
    if require_gateway:
        final_release = api_json("GET", f"/repos/{REPO}/releases/{int(release['id'])}", token)
        final_body = final_release.get("body") if isinstance(final_release, dict) else None
        if (
            not isinstance(final_body, str)
            or final_body != release_body
            or not set(required_markers).issubset(set(final_body.splitlines()))
        ):
            raise RuntimeError("T02 measured Release failed final Gateway binding read-back")
    receipt = {
        **receipt_document,
        "receipt_url": receipt_asset.get("browser_download_url"),
        "receipt_sha256": receipt_sha,
        "manifest": built["manifest"],
    }
    archive.unlink(missing_ok=True)
    print(json.dumps(receipt, sort_keys=True))
    return receipt



HOST_STATE_FILES = {
    "pg-credentials.env", "postgres-containers.env", "host-fingerprint.txt",
    "host-fingerprint.sha256", "image-source.json", "image-lock.json", "preflight-publication-receipt.json", "cgroup-candidate-rust.txt",
    "cgroup-candidate-go.txt", "cgroup-postgres-rust.txt", "cgroup-postgres-go.txt",
    "postgres-storage-profile.txt", "preregistration.json", "preregistration.sha256",
    "host-probe/host-probe.json", "host-probe/loadgen-calibration/calibration.json",
    "cohort-claim/claim.json",
}
HOST_STATE_RUN_ID_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}\Z")


def read_postgres_resources(path: Path) -> dict[str, str]:
    required = {"PG_RUST", "PG_GO", "VOL_RUST", "VOL_GO"}
    values = {}
    for line in path.read_text(encoding="ascii").splitlines():
        key, sep, value = line.partition("=")
        if not sep or key not in required or key in values:
            raise ValueError("invalid_postgres_runtime_state")
        if not re.fullmatch(r"t02-pg-(?:rust|go)-[A-Za-z0-9-]{8,80}", value):
            raise ValueError("unsafe_postgres_resource_name")
        values[key] = value
    if set(values) != required or values["PG_RUST"] != values["VOL_RUST"] or values["PG_GO"] != values["VOL_GO"] or values["PG_RUST"] == values["PG_GO"]:
        raise ValueError("postgres_runtime_state_identity_mismatch")
    if not values["PG_RUST"].startswith("t02-pg-rust-") or not values["PG_GO"].startswith("t02-pg-go-"):
        raise ValueError("postgres_runtime_state_role_mismatch")
    return values


def inspect_postgres_container(container: str, template: str) -> str:
    result = subprocess.run(
        ["docker", "inspect", "--format", template, container],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return result.stdout.strip()


def validate_completed_cohort(evidence_dir: Path, source_sha: str, image_ref: str, prereg_sha256: str) -> None:
    if evidence_dir.is_symlink() or not evidence_dir.is_dir():
        raise ValueError("completed_cohort_evidence_directory_missing_or_unsafe")
    evidence_dir = evidence_dir.resolve(strict=True)
    manifest_path = evidence_dir / "cohort_manifest.json"
    sidecar_path = evidence_dir / "cohort_manifest.sha256"
    for path in (manifest_path, sidecar_path):
        if path.is_symlink() or not path.is_file():
            raise ValueError("completed_cohort_manifest_or_sidecar_missing")
    sidecar = sidecar_path.read_text(encoding="ascii").strip().split()
    if len(sidecar) != 2 or Path(sidecar[1]).name != "cohort_manifest.json" or sidecar[0] != sha256_file(manifest_path):
        raise ValueError("completed_cohort_manifest_checksum_mismatch")
    cohort = json.loads(manifest_path.read_text(encoding="utf-8"))
    if cohort.get("schema_version") != 1 or cohort.get("status") != "collected":
        raise ValueError("completed_cohort_status_mismatch")
    ci_rehearsal = os.environ.get("T02_CI_REHEARSAL") == "1"
    test_mode = os.environ.get("T02_TEST_MODE") == "1"
    expected_controlled_host = not (ci_rehearsal or test_mode)
    expected_measurement_class = (
        "ci_rehearsal_non_capacity" if ci_rehearsal
        else "test_mock_non_capacity" if test_mode
        else "controlled_host_candidate_measurement"
    )
    if cohort.get("controlled_host") is not expected_controlled_host:
        raise ValueError("completed_cohort_controlled_host_classification_mismatch")
    if cohort.get("measurement_class") != expected_measurement_class:
        raise ValueError("completed_cohort_measurement_class_mismatch")
    if cohort.get("source_sha") != source_sha or cohort.get("image_ref") != image_ref:
        raise ValueError("completed_cohort_source_or_image_mismatch")
    if cohort.get("preregistration_sha256") != prereg_sha256:
        raise ValueError("completed_cohort_preregistration_mismatch")
    if cohort.get("pair_count") != 10 or cohort.get("candidate_run_count") != 20:
        raise ValueError("completed_cohort_pair_or_run_count_mismatch")
    if cohort.get("capacity_evidence_authorized") is not False or cohort.get("selection_authorized") is not False or cohort.get("runtime_selection_authorized") is not False:
        raise ValueError("completed_cohort_authorization_flags_invalid")
    pairs = cohort.get("pairs")
    if not isinstance(pairs, list) or len(pairs) != 10:
        raise ValueError("completed_cohort_pair_list_invalid")
    seen_ids = set()
    seen_seeds = set()
    for index, pair in enumerate(pairs, 1):
        pair_id = f"pair-{index:02d}"
        if pair.get("pair_id") != pair_id or pair_id in seen_ids:
            raise ValueError("completed_cohort_pair_ids_invalid")
        seen_ids.add(pair_id)
        seed = pair.get("seed")
        if not isinstance(seed, str) or not seed or seed in seen_seeds:
            raise ValueError("completed_cohort_pair_seeds_invalid")
        seen_seeds.add(seed)
        order = pair.get("candidate_order")
        if not isinstance(order, list) or len(order) != 2 or set(order) != set(CANDIDATES):
            raise ValueError(f"completed_cohort_candidate_order_invalid:{pair_id}")
        runs = pair.get("runs")
        if not isinstance(runs, dict) or set(runs) != set(CANDIDATES):
            raise ValueError(f"completed_cohort_candidate_runs_missing:{pair_id}")
        for candidate in CANDIDATES:
            run_dir = evidence_dir / pair_id / candidate
            manifest_file = run_dir / "run_manifest.json"
            candidate_cgroup_file = run_dir / "candidate_cgroup.json"
            postgres_cgroup_file = run_dir / "postgres_cgroup.json"
            for path in (manifest_file, candidate_cgroup_file, postgres_cgroup_file):
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"completed_cohort_run_evidence_missing:{pair_id}:{candidate}:{path.name}")
            run_manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            record = runs[candidate]
            if run_manifest.get("status") != "pass" or run_manifest.get("pair_id") != pair_id or run_manifest.get("candidate") != candidate:
                raise ValueError(f"completed_cohort_run_manifest_invalid:{pair_id}:{candidate}")
            if record.get("run_manifest_sha256") != sha256_file(manifest_file):
                raise ValueError(f"completed_cohort_run_manifest_hash_mismatch:{pair_id}:{candidate}")
            if record.get("candidate_cgroup_sha256") != sha256_file(candidate_cgroup_file):
                raise ValueError(f"completed_cohort_candidate_cgroup_hash_mismatch:{pair_id}:{candidate}")
            if record.get("postgres_cgroup_sha256") != sha256_file(postgres_cgroup_file):
                raise ValueError(f"completed_cohort_postgres_cgroup_hash_mismatch:{pair_id}:{candidate}")
            if not re.fullmatch(r"[0-9a-f]{64}", str(record.get("raw_trace_sha256", ""))):
                raise ValueError(f"completed_cohort_raw_trace_digest_invalid:{pair_id}:{candidate}")


def cleanup_host_state(runtime_dir: Path, preregistration: Path, host_probe_dir: Path, image_ref: str, cohort_evidence: Path) -> None:
    if not IMAGE_RE.fullmatch(image_ref):
        raise ValueError("invalid_immutable_image_ref")
    if runtime_dir.is_symlink() or not runtime_dir.is_dir():
        raise ValueError("protected_runtime_state_directory_missing")
    runtime_dir = runtime_dir.resolve(strict=True)
    if not HOST_STATE_RUN_ID_RE.fullmatch(runtime_dir.name):
        raise ValueError("runtime_state_directory_name_mismatch")
    if preregistration.resolve(strict=True) != runtime_dir / "preregistration.json" or host_probe_dir.resolve(strict=True) != runtime_dir:
        raise ValueError("preflight_cleanup_paths_mismatch")
    if stat.S_IMODE(runtime_dir.stat().st_mode) != 0o700:
        raise ValueError("runtime_state_directory_permissions_mismatch")
    host_probe = runtime_dir / "host-probe"
    calibration_dir = host_probe / "loadgen-calibration"
    claim_dir = runtime_dir / "cohort-claim"
    if not host_probe.is_dir() or host_probe.is_symlink() or stat.S_IMODE(host_probe.stat().st_mode) != 0o700:
        raise ValueError("host_probe_directory_permissions_mismatch")
    if not claim_dir.is_dir() or claim_dir.is_symlink() or stat.S_IMODE(claim_dir.stat().st_mode) != 0o700:
        raise ValueError("cohort_claim_directory_permissions_mismatch")
    if not calibration_dir.is_dir() or calibration_dir.is_symlink() or stat.S_IMODE(calibration_dir.stat().st_mode) != 0o700:
        raise ValueError("loadgen_calibration_directory_permissions_mismatch")
    actual = {p.relative_to(runtime_dir).as_posix() for p in runtime_dir.rglob("*") if p.is_file()}
    directories = {p.relative_to(runtime_dir).as_posix() for p in runtime_dir.rglob("*") if p.is_dir()}
    if directories != {"host-probe", "host-probe/loadgen-calibration", "cohort-claim"}:
        raise ValueError("runtime_state_directory_allow_list_mismatch")
    if actual != HOST_STATE_FILES:
        raise ValueError("runtime_state_allow_list_mismatch")
    for relative in HOST_STATE_FILES:
        path = runtime_dir / relative
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise ValueError("runtime_state_file_permissions_or_type_mismatch")
    prereg = json.loads(preregistration.read_text(encoding="utf-8"))
    probe = json.loads((host_probe / "host-probe.json").read_text(encoding="utf-8"))
    claim_path = claim_dir / "claim.json"
    claim = json.loads(claim_path.read_text(encoding="utf-8"))
    prereg_sidecar = (runtime_dir / "preregistration.sha256").read_text(encoding="ascii").strip().split()
    if len(prereg_sidecar) != 2 or Path(prereg_sidecar[1]).name != "preregistration.json" or sha256_file(preregistration) != prereg_sidecar[0]:
        raise ValueError("frozen_preregistration_checksum_mismatch")
    if (
        claim.get("schema_version") != 1
        or claim.get("status") != "running"
        or not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}", str(claim.get("cohort_run_id", "")))
        or claim.get("preregistration_sha256") != prereg_sidecar[0]
        or claim.get("source_sha") != prereg.get("source_sha")
        or claim.get("image_ref") != image_ref
        or claim.get("global_claim_readback_verified") is not True
        or not re.fullmatch(r"[0-9a-f]{64}", str(claim.get("global_claim_asset_sha256", "")))
        or claim.get("global_claim_release_url") != f"https://github.com/{REPO}/releases/tag/t02-cohort-claim-{prereg_sidecar[0]}"
    ):
        raise ValueError("global_one_time_preregistration_claim_is_missing_or_unverified")
    validate_completed_cohort(cohort_evidence, str(prereg.get("source_sha", "")), image_ref, prereg_sidecar[0])
    if prereg.get("status") != "frozen" or prereg.get("image_ref") != image_ref or probe.get("image_ref") != image_ref or prereg.get("source_sha") != probe.get("source_sha"):
        raise ValueError("frozen_preregistration_identity_mismatch")
    if probe.get("status") != "pass" or probe.get("candidate_benchmark_dispatched") is not False or probe.get("preregistration_frozen") is not False:
        raise ValueError("host_preflight_status_mismatch")
    if probe.get("host_fingerprint_sha256") != prereg.get("host_fingerprint_sha256"):
        raise ValueError("host_fingerprint_identity_mismatch")
    if probe.get("candidate_source_shas") != prereg.get("candidate_source_shas"):
        raise ValueError("candidate_source_pin_mismatch")
    if probe.get("postgres", {}).get("distinct_clusters") is not True or probe.get("postgres", {}).get("equivalent_build_and_settings") is not True:
        raise ValueError("postgres_cluster_preflight_mismatch")
    if sha256_file(host_probe / "host-probe.json") != prereg.get("host_probe_sha256"):
        raise ValueError("host_probe_checksum_mismatch")
    fingerprint = runtime_dir / "host-fingerprint.txt"
    fingerprint_sidecar = (runtime_dir / "host-fingerprint.sha256").read_text(encoding="ascii").strip().split()
    if len(fingerprint_sidecar) != 2 or Path(fingerprint_sidecar[1]).name != "host-fingerprint.txt" or fingerprint_sidecar[0] != sha256_file(fingerprint) or sha256_file(fingerprint) != prereg.get("host_fingerprint_sha256"):
        raise ValueError("host_fingerprint_checksum_mismatch")
    # The image-embedded source manifest is created before the final OCI digest
    # exists. It intentionally contains source provenance, not image_ref. Bind the
    # immutable digest through the separately published image lock instead.
    image_source = json.loads((runtime_dir / "image-source.json").read_text(encoding="utf-8"))
    if image_source.get("source_sha") != prereg.get("source_sha"):
        raise ValueError("image_source_identity_mismatch")
    image_lock = json.loads((runtime_dir / "image-lock.json").read_text(encoding="utf-8"))
    if image_lock.get("source_sha") != prereg.get("source_sha") or image_lock.get("image_ref") != image_ref:
        raise ValueError("image_lock_identity_mismatch")
    if image_lock.get("platform") != "linux/amd64" or image_lock.get("provenance") != "GitHub artifact attestation":
        raise ValueError("image_lock_provenance_mismatch")
    if not re.fullmatch(r"[0-9a-f]{64}", str(image_lock.get("sbom_sha256", ""))):
        raise ValueError("image_lock_sbom_digest_invalid")
    if probe.get("token_hmac_key_sha256") != prereg.get("token_hmac_key_sha256"):
        raise ValueError("token_key_fingerprint_mismatch")
    if sha256_file(runtime_dir / "postgres-storage-profile.txt") != prereg.get("postgres_storage_profile_sha256"):
        raise ValueError("postgres_storage_profile_checksum_mismatch")
    calibration = calibration_dir / "calibration.json"
    calibration_data = json.loads(calibration.read_text(encoding="utf-8"))
    if sha256_file(calibration) != prereg.get("load_generator_calibration_sha256") or calibration_data.get("status") != "pass":
        raise ValueError("load_generator_calibration_checksum_mismatch")
    fingerprint_values = {}
    for line in fingerprint.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fingerprint_values[key] = value
    resources = read_postgres_resources(runtime_dir / "postgres-containers.env")
    if fingerprint_values.get("image_ref") != image_ref or fingerprint_values.get("source_sha") != prereg.get("source_sha"):
        raise ValueError("host_fingerprint_source_mismatch")
    if fingerprint_values.get("postgres_rust_container") != resources["PG_RUST"] or fingerprint_values.get("postgres_go_container") != resources["PG_GO"] or fingerprint_values.get("postgres_rust_volume") != resources["VOL_RUST"] or fingerprint_values.get("postgres_go_volume") != resources["VOL_GO"]:
        raise ValueError("postgres_container_ownership_mismatch")
    pairs = ((resources["PG_RUST"], resources["VOL_RUST"]), (resources["PG_GO"], resources["VOL_GO"]))
    for container, volume in pairs:
        if inspect_postgres_container(container, "{{.Config.Image}}") != image_ref:
            raise ValueError("postgres_container_image_mismatch")
        mount = inspect_postgres_container(container, '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}')
        if mount != volume:
            raise ValueError("postgres_container_volume_mismatch")
    subprocess.run(["docker", "rm", "-f", resources["PG_RUST"], resources["PG_GO"]],
                   check=True, capture_output=True, text=True, timeout=120)
    subprocess.run(["docker", "volume", "rm", resources["VOL_RUST"], resources["VOL_GO"]],
                   check=True, capture_output=True, text=True, timeout=120)
    shutil.rmtree(runtime_dir)
    if runtime_dir.exists():
        raise RuntimeError("protected_runtime_state_cleanup_incomplete")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup-host-state", action="store_true")
    parser.add_argument("--claim-preregistration", action="store_true")
    parser.add_argument("--cohort-run-id")
    parser.add_argument("--runtime-state-dir", type=Path)
    parser.add_argument("--preregistration", type=Path)
    parser.add_argument("--host-probe-dir", type=Path)
    parser.add_argument("--cohort-evidence-dir", type=Path)
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--source-sha")
    parser.add_argument("--image-ref")
    parser.add_argument("--prereg-sha256")
    parser.add_argument("--status", choices=("completed", "failed", "interrupted"))
    parser.add_argument("--diagnostic-code", default="none")
    args = parser.parse_args()
    if args.cleanup_host_state and args.claim_preregistration:
        parser.error("--cleanup-host-state and --claim-preregistration are mutually exclusive")
    if args.claim_preregistration:
        if not all((args.preregistration, args.source_sha, args.image_ref, args.prereg_sha256, args.cohort_run_id)):
            parser.error("--claim-preregistration requires preregistration, source-sha, image-ref, prereg-sha256, and cohort-run-id")
        try:
            receipt = claim_preregistration(
                args.preregistration.resolve(strict=True),
                args.source_sha,
                args.image_ref,
                args.prereg_sha256,
                args.cohort_run_id,
            )
        except Exception as error:  # noqa: BLE001
            print(f"T02 preregistration claim failed: {type(error).__name__}: {error}", file=sys.stderr)
            return 1
        print(json.dumps(receipt, sort_keys=True))
        return 0
    if args.cleanup_host_state:
        if not all((args.runtime_state_dir, args.preregistration, args.host_probe_dir, args.image_ref, args.cohort_evidence_dir)):
            parser.error("--cleanup-host-state requires runtime-state-dir, preregistration, host-probe-dir, image-ref, and cohort-evidence-dir")
        try:
            cleanup_host_state(args.runtime_state_dir, args.preregistration, args.host_probe_dir, args.image_ref, args.cohort_evidence_dir)
        except Exception as error:  # noqa: BLE001
            print(f"T02 protected host cleanup failed: {type(error).__name__}: {error}", file=sys.stderr)
            return 1
        print("PASS: verified T02 containers, volumes, preregistration, and protected host state removed")
        return 0
    if not all((args.evidence_dir, args.source_sha, args.image_ref, args.prereg_sha256, args.status)):
        parser.error("publishing requires evidence-dir, source-sha, image-ref, prereg-sha256, and status")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", args.diagnostic_code):
        parser.error("diagnostic code must be a stable lowercase identifier")
    publish(args.evidence_dir.resolve(), args.source_sha, args.image_ref, args.prereg_sha256, args.status, args.diagnostic_code)
    return 0


if __name__ == "__main__":
    main()
