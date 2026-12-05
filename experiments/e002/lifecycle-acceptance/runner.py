#!/usr/bin/env python3
"""Run the source-pinned E-002 Go/Rust PostgreSQL lifecycle acceptance suite."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

REPO = "mojtaba-arvin/agent-native"
API = "https://api.github.com"
ROOT = Path("/opt/e002-lifecycle")
TOKEN = os.environ.get("GH_TOKEN", "")
SOURCE_SHA = os.environ.get("E002_SOURCE_SHA", "")
IMAGE_REF = os.environ.get("E002_IMAGE_REF", "")
EVIDENCE = Path(os.environ.get("E002_EVIDENCE_DIR", "/tmp/e002-lifecycle-evidence"))
TEST_HMAC_KEY = "3031323334353637383961626364656630313233343536373839616263646566"


def log(message: str) -> None:
    print("[%s] %s" % (dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), message), flush=True)


def redact_sensitive_text(value: str) -> str:
    safe = re.sub(r"(?i)(GH_TOKEN|AGENT_NATIVE_TOKEN_HMAC_KEY_HEX)=([^\\s]+)", r"\\1=[REDACTED]", value)
    safe = re.sub(r"(?i)(token|password|secret)=([^\\s]+)", r"\\1=[REDACTED]", safe)
    return re.sub(r"postgres(?:ql)?://[^\\s]+", "postgresql://[REDACTED]", safe)


def run(args: list[str], *, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    shown = [redact_sensitive_text(item) for item in args]
    log("EXEC: " + " ".join(shown))
    result = subprocess.run(args, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.stdout:
        print(redact_sensitive_text(result.stdout), end="", flush=True)
    log("EXIT: %d" % result.returncode)
    if check and result.returncode:
        raise RuntimeError("command failed: " + args[0])
    return result

def github_api(method: str, path: str, payload: dict | None = None, data: bytes | None = None) -> dict:
    if not TOKEN:
        raise RuntimeError("GH_TOKEN is required for physical evidence publication")
    body = data if data is not None else (json.dumps(payload).encode() if payload is not None else None)
    headers = {
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "agent-native-e002-lifecycle-acceptance",
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"
    for attempt in range(1, 6):
        url = path if path.startswith("https://") else API + path
        if data is not None:
            headers["Content-Type"] = "application/octet-stream"
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                raw = response.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read(2000).decode("utf-8", "replace")
            retryable = exc.code in {408, 425, 429, 500, 502, 503, 504}
            if not retryable or attempt == 5:
                raise RuntimeError("GitHub API %s failed (%d): %s" % (path, exc.code, detail))
            time.sleep(min(30, attempt * 5))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            if attempt == 5:
                raise RuntimeError("GitHub API %s failed: %s" % (path, exc))
            time.sleep(min(30, attempt * 5))
    raise RuntimeError("GitHub API retry loop exhausted")


def validate_image_identity(source_sha: str, image_ref: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", source_sha):
        raise ValueError("invalid baked source SHA")
    if not re.fullmatch(r"ghcr\.io/mojtaba-arvin/agent-native-e002-lifecycle@sha256:[0-9a-f]{64}", image_ref):
        raise ValueError("E002_IMAGE_REF must be the published immutable image digest")


def verify_image_and_build() -> tuple[int, str]:
    validate_image_identity(SOURCE_SHA, IMAGE_REF)
    if not TOKEN:
        raise RuntimeError("GH_TOKEN is required; use a fine-grained token with repository Contents: write")
    if not (ROOT / "source-sha").is_file() or (ROOT / "source-sha").read_text().strip() != SOURCE_SHA:
        raise RuntimeError("baked source marker does not match E002_SOURCE_SHA")
    runs = github_api(
        "GET",
        "/repos/%s/actions/workflows/e002-lifecycle-image.yml/runs?branch=research/reboot-core&event=push&per_page=50" % REPO,
    )
    match = next((item for item in runs.get("workflow_runs", [])
                  if item.get("head_sha") == SOURCE_SHA and item.get("status") == "completed"
                  and item.get("conclusion") == "success"), None)
    if not match:
        raise RuntimeError("no successful immutable-image workflow for the baked source SHA")
    run(["gh", "attestation", "verify", "oci://" + IMAGE_REF, "-R", REPO])
    return int(match["id"]), str(match["html_url"])


def start_postgres() -> subprocess.Popen[str]:
    env = os.environ.copy()
    env.update({
        "POSTGRES_HOST_AUTH_METHOD": "trust",
        "POSTGRES_DB": "agent_native",
        "PGDATA": "/tmp/e002-postgres-data",
    })
    log_path = EVIDENCE / "postgres.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    output = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        ["/usr/local/bin/docker-entrypoint.sh", "postgres", "-c", "listen_addresses=127.0.0.1",
         "-c", "fsync=on", "-c", "synchronous_commit=on"],
        env=env, stdout=output, stderr=subprocess.STDOUT, text=True,
    )
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("embedded PostgreSQL exited during startup; inspect postgres.log")
        ready = subprocess.run(["pg_isready", "-h", "127.0.0.1", "-p", "5432"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if ready.returncode == 0:
            return process
        time.sleep(1)
    process.terminate()
    raise TimeoutError("embedded PostgreSQL did not become ready in 120 seconds")


def select_rust_test_binary(candidates: list[tuple[int, Path]]) -> Path:
    if not candidates:
        raise RuntimeError("precompiled Rust supervisor lifecycle test is missing")
    highest = max(count for count, _ in candidates)
    winners = [path for count, path in candidates if count == highest]
    if len(winners) != 1:
        raise RuntimeError("Rust supervisor lifecycle test harness selection is ambiguous")
    return winners[0]


def run_lifecycle_tests(run_id: str) -> None:
    env = os.environ.copy()
    env.update({
        "AGENT_NATIVE_E002_POSTGRES_DSN": "postgresql://postgres@127.0.0.1:5432/agent_native?sslmode=disable",
        "AGENT_NATIVE_TOKEN_HMAC_KEY_HEX": TEST_HMAC_KEY,
        "E002_LIFECYCLE_EVIDENCE_DIR": str(EVIDENCE),
        "E002_SOURCE_SHA": SOURCE_SHA,
        "GITHUB_RUN_ID": run_id,
        "GITHUB_WORKFLOW": "E002 physical lifecycle acceptance",
    })
    rust_bins = sorted((ROOT / "rust-tests").glob("agent_native_e002_rust-*"))
    candidates: list[tuple[int, Path]] = []
    for binary in rust_bins:
        listing = run([str(binary), "--list"], env=env).stdout or ""
        if "rust_supervisor_postgres_lifecycle:" in listing:
            count = re.search(r"([0-9]+)\s+tests?,", listing)
            if not count:
                raise RuntimeError("could not determine Rust test harness size")
            candidates.append((int(count.group(1)), binary))
    rust_test_binary = select_rust_test_binary(candidates)
    run([str(rust_test_binary), "rust_supervisor_postgres_lifecycle", "--nocapture"], env=env)
    go_test = ROOT / "e002-go.test"
    run([str(go_test), "-test.run", "^TestGoSupervisorPostgresLifecycleEvidence$", "-test.v"], env=env)
    parity = run([
        "python3", str(ROOT / "test_supervisor_lifecycle_parity.py"),
        "--directory", str(EVIDENCE), "--source-sha", SOURCE_SHA,
    ], env=env)
    if parity.returncode:
        raise RuntimeError("Go/Rust lifecycle evidence parity validation failed")


def publish_evidence(run_id: str, build_run_id: int, build_url: str, status: str) -> str:
    files: dict[str, str] = {}
    for item in sorted(EVIDENCE.rglob("*")):
        if item.is_file() and item.name not in {"checksums.sha256", "evidence-manifest.json"}:
            files[str(item.relative_to(EVIDENCE))] = hashlib.sha256(item.read_bytes()).hexdigest()
    checksums = []
    for name, digest in files.items():
        checksums.append("%s  %s" % (digest, name))
    (EVIDENCE / "checksums.sha256").write_text("\n".join(checksums) + "\n", encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "task": "E002 lifecycle physical acceptance",
        "status": status,
        "source_sha": SOURCE_SHA,
        "image_ref": IMAGE_REF,
        "build_run_id": build_run_id,
        "build_run_url": build_url,
        "run_id": run_id,
        "host": {"platform": platform.platform(), "machine": platform.machine(), "processor": platform.processor()},
        "files": files,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    (EVIDENCE / "evidence-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    archive = Path(tempfile.mkstemp(prefix="e002-lifecycle-", suffix=".tar.gz")[1])
    try:
        with tarfile.open(archive, "w:gz", compresslevel=6) as tar:
            tar.add(EVIDENCE, arcname="E002-lifecycle/" + run_id)
        tag = "e002-lifecycle-run-" + run_id
        release = github_api("POST", "/repos/%s/releases" % REPO, {
            "tag_name": tag,
            "target_commitish": SOURCE_SHA,
            "name": "E-002 physical lifecycle acceptance " + run_id,
            "body": "Status: %s\nSource SHA: %s\nImage: %s\nBuild: %s\nThe attached archive contains the raw Go/Rust PostgreSQL lifecycle traces, logs, checksums, and manifest." % (status, SOURCE_SHA, IMAGE_REF, build_url),
            "draft": False,
            "prerelease": False,
        })
        upload_url = release["upload_url"].split("{", 1)[0] + "?name=e002-lifecycle-evidence-" + run_id + ".tar.gz"
        payload = archive.read_bytes()
        asset = github_api("POST", upload_url.removeprefix(API), data=payload)
        if asset.get("state") != "uploaded" or int(asset.get("size", -1)) != len(payload):
            raise RuntimeError("GitHub release asset upload metadata did not verify")
        return str(asset.get("browser_download_url") or release.get("html_url"))
    finally:
        archive.unlink(missing_ok=True)


def main() -> int:
    ci_mode = os.environ.get("E002_CI_TEST") == "1"
    if not ci_mode and (os.name != "posix" or platform.system() != "Linux"):
        raise RuntimeError("physical acceptance requires a Linux host")
    if not ci_mode and platform.machine().lower() not in {"x86_64", "amd64"}:
        raise RuntimeError("published image currently targets linux/amd64")
    if not ci_mode:
        build_run_id, build_url = verify_image_and_build()
    else:
        if not re.fullmatch(r"[0-9a-f]{40}", SOURCE_SHA):
            raise RuntimeError("CI image must contain a 40-character source SHA")
        build_run_id, build_url = 0, "GitHub Actions validation job"
    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    pg = None
    status = "failed"
    try:
        log("Starting embedded PostgreSQL; no Docker socket or secondary image pull is required.")
        pg = start_postgres()
        log("Running the precompiled Rust and Go lifecycle tests against PostgreSQL.")
        run_lifecycle_tests(run_id)
        status = "completed"
        log("PASS: Go and Rust lifecycle traces match for the exact baked source SHA.")
    finally:
        if pg is not None and pg.poll() is None:
            pg.terminate()
            try:
                pg.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pg.kill()
                pg.wait(timeout=5)
        if not ci_mode:
            url = publish_evidence(run_id, build_run_id, build_url, status)
            log("Evidence uploaded and verified: " + url)
        else:
            log("CI evidence directory: " + str(EVIDENCE))
    return 0 if status == "completed" else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        log("FAIL: " + str(exc))
        raise SystemExit(1)
