#!/usr/bin/env bash
# Resolve one verified T02 preflight state and invoke the measured launcher.
# Run as a standalone Bash process; never source this file.
set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
STATE_ROOT="${HOME:?HOME must be set}/.local/state/agent-native/t02"
EXPLICIT_STATE="${T02_RUNTIME_STATE_DIR:-}"

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 2
}

command -v python3 >/dev/null 2>&1 || fail "python3 is required"
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is required"
[[ -s "$SCRIPT_DIR/run-t02-external.sh" ]] || fail "bundled measured launcher is missing"

T02_RUNTIME_STATE_DIR="$(python3 - "$STATE_ROOT" "$EXPLICIT_STATE" <<'PY'
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from urllib.parse import urlparse

root = Path(sys.argv[1])
explicit = sys.argv[2]
uid = os.getuid()
run_id_re = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}$")
sha_re = re.compile(r"^[0-9a-f]{64}$")
image_re = re.compile(r"^ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}$")

def require_dir(path, mode):
    if path.is_symlink():
        raise ValueError(f"symlink directory is not accepted: {path.name}")
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
        raise ValueError(f"directory ownership/type check failed: {path.name}")
    if stat.S_IMODE(info.st_mode) != mode:
        raise ValueError(f"directory permissions must be {mode:04o}: {path.name}")

def require_file(path):
    if path.is_symlink():
        raise ValueError(f"symlink file is not accepted: {path.name}")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
        raise ValueError(f"file ownership/type check failed: {path.name}")
    if stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError(f"file permissions must be 0600: {path.name}")

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def validate(path):
    if path.parent.resolve(strict=True) != root.resolve(strict=True):
        raise ValueError("runtime state must be a direct child of the T02 state root")
    if not run_id_re.fullmatch(path.name):
        raise ValueError("runtime-state directory name is not a valid T02 run ID")
    require_dir(path, 0o700)
    claim_dir = path / "cohort-claim"
    if claim_dir.exists() or claim_dir.is_symlink():
        raise ValueError("frozen preregistration has already been consumed by a measured attempt")

    host_dir = path / "host-probe"
    calibration_dir = host_dir / "loadgen-calibration"
    require_dir(host_dir, 0o700)
    require_dir(calibration_dir, 0o700)

    files = [
        path / "pg-credentials.env",
        path / "postgres-containers.env",
        path / "image-source.json",
        path / "image-lock.json",
        path / "host-fingerprint.txt",
        path / "host-fingerprint.sha256",
        path / "cgroup-candidate-rust.txt",
        path / "cgroup-candidate-go.txt",
        path / "cgroup-postgres-rust.txt",
        path / "cgroup-postgres-go.txt",
        path / "postgres-storage-profile.txt",
        path / "preregistration.json",
        path / "preregistration.sha256",
        path / "preflight-publication-receipt.json",
        host_dir / "host-probe.json",
        calibration_dir / "calibration.json",
    ]
    for file in files:
        require_file(file)

    prereg_path = path / "preregistration.json"
    prereg_sha = hashlib.sha256(prereg_path.read_bytes()).hexdigest()
    checksum_line = (path / "preregistration.sha256").read_text(encoding="utf-8").strip()
    if checksum_line != f"{prereg_sha}  preregistration.json":
        raise ValueError("frozen preregistration SHA-256 verification failed")

    prereg = read_json(prereg_path)
    probe = read_json(host_dir / "host-probe.json")
    source = read_json(path / "image-source.json")
    lock = read_json(path / "image-lock.json")
    receipt = read_json(path / "preflight-publication-receipt.json")

    image_ref = prereg.get("image_ref")
    source_sha = prereg.get("source_sha")
    if prereg.get("status") != "frozen":
        raise ValueError("preregistration is not frozen")
    if not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", source_sha):
        raise ValueError("preregistration source SHA is invalid")
    if not isinstance(image_ref, str) or not image_re.fullmatch(image_ref):
        raise ValueError("preregistration image must be an immutable T02 digest")
    if probe.get("source_sha") != source_sha or probe.get("image_ref") != image_ref:
        raise ValueError("host probe source/image pins do not match preregistration")
    # The image-embedded source manifest intentionally has no image_ref: the
    # digest is produced after the image is built and is bound by image-lock.json.
    if source.get("source_sha") != source_sha:
        raise ValueError("image-source source SHA does not match preregistration")
    if lock.get("source_sha") != source_sha or lock.get("image_ref") != image_ref:
        raise ValueError("immutable image-lock pins do not match preregistration")
    if lock.get("platform") != "linux/amd64" or lock.get("provenance") != "GitHub artifact attestation":
        raise ValueError("immutable image lock lacks the required platform/provenance")
    if not sha_re.fullmatch(str(lock.get("sbom_sha256", ""))):
        raise ValueError("immutable image lock SBOM digest is invalid")

    probe_sha = hashlib.sha256((host_dir / "host-probe.json").read_bytes()).hexdigest()
    fingerprint_sha = hashlib.sha256((path / "host-fingerprint.txt").read_bytes()).hexdigest()
    token_key_sha = probe.get("token_hmac_key_sha256")
    if prereg.get("host_probe_sha256") != probe_sha:
        raise ValueError("host-probe digest does not match frozen preregistration")
    if prereg.get("host_fingerprint_sha256") != fingerprint_sha:
        raise ValueError("host fingerprint does not match frozen preregistration")
    if not sha_re.fullmatch(str(token_key_sha)) or prereg.get("token_hmac_key_sha256") != token_key_sha:
        raise ValueError("token-key fingerprint does not match frozen preregistration")

    if receipt.get("schema_version") != 1 or receipt.get("task") != "T02-preflight" or receipt.get("status") != "verified":
        raise ValueError("authenticated preflight publication receipt is missing or unverified")
    if receipt.get("source_sha") != source_sha or receipt.get("image_ref") != image_ref:
        raise ValueError("publication receipt source/image pins do not match preregistration")
    if receipt.get("preregistration_sha256") != prereg_sha:
        raise ValueError("publication receipt does not bind this frozen preregistration")
    if not sha_re.fullmatch(str(receipt.get("asset_sha256", ""))) or int(receipt.get("asset_size", 0)) <= 0:
        raise ValueError("publication receipt asset size/digest is invalid")
    for field in ("release_url", "asset_url", "receipt_url"):
        parsed = urlparse(str(receipt.get(field, "")))
        if parsed.scheme != "https" or parsed.hostname != "github.com":
            raise ValueError(f"publication receipt {field} is not a GitHub HTTPS URL")
    if not sha_re.fullmatch(str(receipt.get("receipt_sha256", ""))):
        raise ValueError("publication receipt read-back digest is invalid")
    return image_ref

if not root.exists():
    raise SystemExit("No T02 preflight state exists. Run the preflight command first; no cohort was started.")
require_dir(root, 0o700)

if explicit:
    selected = Path(explicit).expanduser()
    if not selected.is_absolute():
        selected = Path.cwd() / selected
    candidates = [selected]
else:
    candidates = [
        child for child in root.iterdir()
        if not child.is_symlink() and child.is_dir() and run_id_re.fullmatch(child.name)
    ]

valid = []
errors = []
for candidate in candidates:
    try:
        image_ref = validate(candidate)
        valid.append((candidate.resolve(strict=True), image_ref))
    except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
        errors.append(f"{candidate.name}: {exc}")

if explicit and not valid:
    raise SystemExit("Explicit T02 runtime state is invalid: " + (errors[0] if errors else "not found"))
if not explicit and not valid:
    raise SystemExit("No verified T02 preflight state found. Complete a successful preflight first; no cohort was started.")
if not explicit and len(valid) != 1:
    names = ", ".join(item[0].name for item in valid)
    raise SystemExit("Multiple verified T02 preflight states exist. Set T02_RUNTIME_STATE_DIR to one exact run directory: " + names)
if len(valid) != 1:
    raise SystemExit("Exactly one T02 runtime state must be selected.")

print(str(valid[0][0]))
PY
)" || fail "could not resolve a verified T02 preflight state"

export T02_RUNTIME_STATE_DIR
export T02_HOST_PROBE_DIR="$T02_RUNTIME_STATE_DIR"
export T02_PREREGISTRATION="$T02_RUNTIME_STATE_DIR/preregistration.json"
IMAGE_REF="$(python3 - "$T02_PREREGISTRATION" <<'PY'
import json,sys
print(json.load(open(sys.argv[1],encoding="utf-8"))["image_ref"])
PY
)"
export IMAGE_REF

(
  set -Eeuo pipefail
  umask 077
  source "$T02_RUNTIME_STATE_DIR/pg-credentials.env"
  [[ -n "${T02_RUST_DSN:-}" && -n "${T02_GO_DSN:-}" ]] || fail "protected PostgreSQL DSNs are missing"
  [[ "$T02_RUST_DSN" != "$T02_GO_DSN" ]] || fail "Rust and Go PostgreSQL DSNs must be distinct"
  printf 'Verified T02 preflight state: %s\n' "$(basename "$T02_RUNTIME_STATE_DIR")"
  printf 'Starting the measured cohort with the immutable preregistered image.\n'
  bash "$SCRIPT_DIR/run-t02-external.sh" "$IMAGE_REF"
)
