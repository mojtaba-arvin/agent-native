#!/usr/bin/env python3
"""Publish a strictly allow-listed T02 evidence bundle to a per-run GitHub Release."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

API = "https://api.github.com"
REPO = "mojtaba-arvin/agent-native"
ALLOWED = {
    "image-source.json",
    "image-lock.json",
    "host-probe/host-probe.json",
    "preregistration.json",
    "preregistration.sha256",
}
FORBIDDEN_KEY = re.compile(
    r"(?:dsn|password|passwd|secret|token(?!_hmac_key_sha256)|credential|private.?key|"
    r"machine.?id|hostname|host.?name|ip.?address|mac.?address|username)", re.I
)
SENSITIVE_KEY = re.compile(
    r"(?:host.?fingerprint|host.?probe.?sha|token.?hmac.?key|system.?identifier|"
    r"server.?addr|server.?port|postmaster|database$|data.?directory|config.?file|hba.?file|"
    r"ident.?file|ssl.*file|primary.?conninfo|restore.?command|unix.?socket|log.?directory|"
    r"temp.?directory|archive.?command|hostname|machine.?id|"
    r"ip.?address|mac.?address)", re.I
)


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


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def public_json(value, path="$"):
    if isinstance(value, dict):
        clean = {}
        for key, child in value.items():
            if SENSITIVE_KEY.search(str(key)):
                continue
            if FORBIDDEN_KEY.search(str(key)):
                raise ValueError(f"disallowed evidence field: {key}")
            clean[key] = public_json(child, f"{path}.{key}")
        return clean
    if isinstance(value, list):
        return [public_json(child, f"{path}[{index}]") for index, child in enumerate(value)]
    if isinstance(value, str):
        if re.search(r"(?:postgres(?:ql)?://|Bearer\s+[A-Za-z0-9._~-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)", value, re.I):
            raise ValueError(f"credential-like value detected in {path}")
        if re.search(r"(?:^|\s)(?:/home/|/root/|/Users/|/var/|/etc/|/tmp/|/opt/|/mnt/|/srv/|/run/|/data/|/workspace/)", value):
            raise ValueError(f"private host path detected in {path}")
        if re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", value):
            raise ValueError(f"host address detected in {path}")
    return value


def public_json_bytes(path: Path) -> bytes:
    data = public_json(json.loads(path.read_text(encoding="utf-8")))
    return (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")


def request(method: str, url: str, token: str, payload=None, content_type="application/vnd.github+json"):
    body = (payload if content_type == "application/octet-stream" else json.dumps(payload).encode()) if payload is not None else None
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/octet-stream" if method == "GET" and content_type == "application/octet-stream" else "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "agent-native-t02-evidence-publisher",
        "Content-Type": content_type,
    }
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    for attempt in range(1, 6):
        try:
            with urllib.request.urlopen(req, timeout=300) as response:
                return response.read(), dict(response.headers)
        except urllib.error.HTTPError as exc:
            detail = exc.read(2000).decode("utf-8", "replace")
            retryable = exc.code in {408, 425, 429, 500, 502, 503, 504} or (
                exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0"
            )
            if not retryable or attempt == 5:
                raise RuntimeError(f"GitHub API {method} failed ({exc.code}): {detail}") from exc
            delay = min(60, int(exc.headers.get("Retry-After", "0") or 0) or attempt * 5)
            time.sleep(delay)
        except urllib.error.URLError:
            if attempt == 5:
                raise
            time.sleep(min(60, attempt * 5))
    raise RuntimeError("GitHub API retry loop exhausted")


def api_json(method, path, token, payload=None):
    raw, _ = request(method, API + path, token, payload)
    return json.loads(raw) if raw else {}


def safe_bundle(evidence: Path, source_sha: str, image_ref: str, prereg_sha: str, run_id: str, archive: Path):
    present = {p.relative_to(evidence).as_posix() for p in evidence.rglob("*") if p.is_file()}
    if not ALLOWED.issubset(present):
        raise ValueError("required allow-listed evidence files are missing: " + ", ".join(sorted(ALLOWED - present)))
    unexpected = present - ALLOWED
    if unexpected:
        raise ValueError("refusing to publish non-allow-listed files: " + ", ".join(sorted(unexpected)))
    for name in sorted(ALLOWED):
        path = evidence / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"evidence path is not a regular file: {name}")
    prereg = evidence / "preregistration.json"
    if digest(prereg) != prereg_sha:
        raise ValueError("preregistration SHA-256 changed before publication")
    sidecar = (evidence / "preregistration.sha256").read_text(encoding="ascii").strip().split()
    if len(sidecar) != 2 or sidecar[0] != prereg_sha or sidecar[1] != "preregistration.json":
        raise ValueError("preregistration checksum sidecar mismatch")
    source = json.loads((evidence / "image-source.json").read_text(encoding="utf-8"))
    lock = json.loads((evidence / "image-lock.json").read_text(encoding="utf-8"))
    if source.get("source_sha") != source_sha or lock.get("source_sha") != source_sha:
        raise ValueError("image source/lock SHA does not match the requested source")
    if lock.get("image_ref") != image_ref or lock.get("platform") != "linux/amd64":
        raise ValueError("image lock does not match the immutable image reference/platform")
    if not re.fullmatch(r"[1-9][0-9]*", str(lock.get("build_run_id", ""))):
        raise ValueError("image lock is missing its GitHub Actions build run ID")
    if not re.fullmatch(r"[0-9a-f]{64}", str(lock.get("sbom_sha256", ""))):
        raise ValueError("image lock is missing its SBOM SHA-256")
    if lock.get("provenance") != "GitHub artifact attestation":
        raise ValueError("image lock does not identify the expected GitHub provenance attestation")

    files = {}
    for name in sorted(ALLOWED):
        path = evidence / name
        if name.endswith(".json"):
            files[name] = public_json_bytes(path)
        else:
            files[name] = path.read_bytes()
    published_prereg_sha = hashlib.sha256(files["preregistration.json"]).hexdigest()
    files["preregistration.sha256"] = f"{published_prereg_sha}  preregistration.json\n".encode("ascii")
    manifest = {
        "schema_version": 1,
        "task": "T02-preflight",
        "run_id": run_id,
        "source_sha": source_sha,
        "image_ref": image_ref,
        "build_run_id": lock["build_run_id"],
        "build_run_url": f"https://github.com/{REPO}/actions/runs/{lock['build_run_id']}",
        "sbom_sha256": lock["sbom_sha256"],
        "preregistration_sha256": prereg_sha,
        "published_preregistration_sha256": published_prereg_sha,
        "redaction_policy": "host and database identifiers removed; private original retained only in protected host state",
        "files": {name: hashlib.sha256(files[name]).hexdigest() for name in sorted(files)},
    }
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    checksums = "".join(f"{manifest['files'][name]}  {name}\n" for name in sorted(files))
    checksums += f"{hashlib.sha256(manifest_bytes).hexdigest()}  evidence-manifest.json\n"
    files["evidence-manifest.json"] = manifest_bytes
    files["checksums.sha256"] = checksums.encode("ascii")

    import gzip
    import io
    with archive.open("wb") as raw_archive:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_archive, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as tar:
                for name, data in sorted(files.items()):
                    info = tarfile.TarInfo("T02/" + run_id + "/" + name)
                    info.size = len(data)
                    info.mode = 0o644
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    info.mtime = 0
                    tar.addfile(info, io.BytesIO(data))
    with tarfile.open(archive, "r:gz") as tar:
        prefix = "T02/" + run_id + "/"
        names = {m.name[len(prefix):] if m.name.startswith(prefix) else m.name for m in tar.getmembers()}
        expected = ALLOWED | {"evidence-manifest.json", "checksums.sha256"}
        if names != expected or any(not m.isfile() for m in tar.getmembers()):
            raise ValueError("archive contents failed the strict allow-list check")
    return manifest


RUN_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}$")


def resolve_run_id(value: str | None = None) -> str:
    if value is None:
        return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:12]
    if not RUN_ID_RE.fullmatch(value):
        raise ValueError("invalid T02 preflight run ID")
    return value


def publish(evidence: Path, source_sha: str, image_ref: str, prereg_sha: str,
            run_id: str | None = None):
    token = os.environ.get("GH_TOKEN", "")
    if not token:
        raise RuntimeError("GH_TOKEN is required (supply it via a protected environment, not command arguments)")
    run_id = resolve_run_id(run_id)
    tag = resolve_release_tag(
        "T02_PREFLIGHT_RELEASE_TAG",
        "T02_PREFLIGHT_RELEASE_TAG_PREFIX",
        "t02-preflight",
        run_id,
        "preflight",
    )
    asset_name = "t02-preflight-evidence-" + run_id + ".tar.gz"
    with tempfile.TemporaryDirectory(prefix="t02-publish-") as temp:
        archive = Path(temp) / asset_name
        manifest = safe_bundle(evidence, source_sha, image_ref, prereg_sha, run_id, archive)
        require_gateway = os.environ.get("T02_REQUIRE_GATEWAY_PRECREATED") == "1"
        try:
            release = api_json("GET", f"/repos/{REPO}/releases/tags/{tag}", token)
        except urllib.error.HTTPError as error:
            if error.code != 404 or require_gateway:
                raise RuntimeError("Gateway-precreated T02 preflight Release is missing or unreadable") from error
            release = api_json("POST", f"/repos/{REPO}/releases", token, {
                "tag_name": tag,
                "target_commitish": source_sha,
                "name": "T02 preflight " + run_id,
                "body": (
                    "Public, allow-listed T02 preflight evidence.\n\n"
                    f"Source SHA: {source_sha}\nImage: {image_ref}\n"
                    f"Preregistration SHA-256: {prereg_sha}\n"
                    "This release contains preflight evidence only; it does not authorize or dispatch the measured cohort."
                ),
                "draft": False,
                "prerelease": False,
            })
        if release.get("tag_name") != tag or release.get("draft") or release.get("prerelease"):
            raise RuntimeError("T02 preflight Release metadata is invalid")
        gateway_binding = ""
        if require_gateway:
            body = release.get("body", "")
            workflow_run_id = os.environ.get("GITHUB_RUN_ID", "")
            workflow_run_attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
            required_markers = (
                "gateway-evidence-release:v1",
                "t02-gateway-precreated:v1",
                "role:preflight",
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
                raise RuntimeError("T02 preflight Release does not match the exact Gateway run binding")
            gateway_binding = "\n".join(line for line in body.splitlines() if line in required_markers)
        upload_url = release["upload_url"].split("{", 1)[0] + "?name=" + urllib.parse.quote(asset_name)
        data = archive.read_bytes()
        archive_sha = hashlib.sha256(data).hexdigest()
        raw, _ = request("POST", upload_url, token, data, "application/octet-stream")
        asset = json.loads(raw)
        if asset.get("state") != "uploaded" or asset.get("name") != asset_name or int(asset.get("size", -1)) != len(data):
            raise RuntimeError("GitHub upload metadata did not match the local archive")
        asset_id = int(asset["id"])
        downloaded, _ = request(
            "GET",
            f"https://api.github.com/repos/{REPO}/releases/assets/{asset_id}",
            token,
            None,
            "application/octet-stream",
        )
        if len(downloaded) != len(data) or hashlib.sha256(downloaded).hexdigest() != archive_sha:
            raise RuntimeError("GitHub read-back size/SHA-256 verification failed")
        receipt_name = "t02-preflight-receipt-" + run_id + ".json"
        manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
        receipt_document = {
            "schema_version": 1,
            "task": "T02-preflight",
            "status": "verified",
            "run_id": run_id,
            "release_url": release["html_url"],
            "asset_url": asset.get("browser_download_url"),
            "asset_name": asset_name,
            "asset_size": len(data),
            "asset_sha256": archive_sha,
            "source_sha": source_sha,
            "image_ref": image_ref,
            "preregistration_sha256": prereg_sha,
            "published_preregistration_sha256": manifest["published_preregistration_sha256"],
            "evidence_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "receipt_name": receipt_name,
        }
        receipt_bytes = (json.dumps(receipt_document, indent=2, sort_keys=True) + "\n").encode("utf-8")
        receipt_sha = hashlib.sha256(receipt_bytes).hexdigest()
        receipt_upload_url = release["upload_url"].split("{", 1)[0] + "?name=" + urllib.parse.quote(receipt_name)
        receipt_raw, _ = request("POST", receipt_upload_url, token, receipt_bytes, "application/octet-stream")
        receipt_asset = json.loads(receipt_raw)
        if receipt_asset.get("state") != "uploaded" or receipt_asset.get("name") != receipt_name or int(receipt_asset.get("size", -1)) != len(receipt_bytes):
            raise RuntimeError("GitHub receipt upload metadata did not match the local receipt")
        receipt_downloaded, _ = request(
            "GET", f"https://api.github.com/repos/{REPO}/releases/assets/{int(receipt_asset['id'])}",
            token, None, "application/octet-stream",
        )
        if len(receipt_downloaded) != len(receipt_bytes) or hashlib.sha256(receipt_downloaded).hexdigest() != receipt_sha:
            raise RuntimeError("GitHub receipt read-back size/SHA-256 verification failed")
        summary = (
            f"Public T02 preflight evidence.\nSource SHA: {source_sha}\nImage: {image_ref}\n"
            f"Private preregistration SHA-256: {prereg_sha}\n"
            f"Evidence asset: {asset_name}\nEvidence SHA-256: {archive_sha}\n"
            f"Receipt asset: {receipt_name}\nReceipt SHA-256: {receipt_sha}\n"
            "The public preregistration is redacted; the raw preregistration remains in protected host state."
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
                raise RuntimeError("T02 preflight Release failed final Gateway binding read-back")
        receipt = {
            **receipt_document,
            "receipt_url": receipt_asset.get("browser_download_url"),
            "receipt_sha256": receipt_sha,
            "manifest": manifest,
        }
        print(json.dumps(receipt, sort_keys=True))
        return receipt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-dir", required=True, type=Path)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--image-ref", required=True)
    parser.add_argument("--prereg-sha256", required=True)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.source_sha):
        raise SystemExit("invalid source SHA")
    if not re.fullmatch(r"ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}", args.image_ref):
        raise SystemExit("immutable T02 image digest is required")
    if not re.fullmatch(r"[0-9a-f]{64}", args.prereg_sha256):
        raise SystemExit("invalid preregistration SHA-256")
    publish(args.evidence_dir.resolve(), args.source_sha, args.image_ref, args.prereg_sha256, args.run_id)


if __name__ == "__main__":
    main()
