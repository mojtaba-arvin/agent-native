#!/usr/bin/env bash
# Single-command T02 host acceptance run.
# Internal host/artifact checks and preregistration continue into the measured cohort in this invocation.
set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TMP_DIR=""
GH_TOKEN="${GH_TOKEN:-}"
REQUESTED_STATE="${T02_RUNTIME_STATE_DIR:-}"

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 2
}

cleanup() {
  local status=$?
  trap - EXIT
  unset GH_TOKEN GHCR_TOKEN GHCR_USER T02_RUST_DSN T02_GO_DSN
  [[ -z "$TMP_DIR" ]] || rm -rf "$TMP_DIR"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for utility in bash curl sha256sum python3 tee; do
  command -v "$utility" >/dev/null 2>&1 || fail "required utility missing: $utility"
done
[[ -s "$SCRIPT_DIR/run-t02-local-preflight.sh" ]] || fail "bundled T02 preflight launcher is missing"
[[ -s "$SCRIPT_DIR/run-t02-measured.sh" ]] || fail "bundled T02 measured launcher is missing"

# Do not inherit stale phase-specific values from an earlier shell attempt.
unset T02_RUNTIME_STATE_DIR T02_HOST_PROBE_DIR T02_PREREGISTRATION IMAGE_REF T02_EVIDENCE_DIR
unset T02_RUST_DSN T02_GO_DSN T02_TEST_MODE T02_TEST_BIN T02_PROC_ROOT T02_CGROUP_ROOT

if [[ -z "$GH_TOKEN" ]] && command -v gh >/dev/null 2>&1; then
  GH_TOKEN="$(gh auth token --hostname github.com 2>/dev/null || true)"
fi
if [[ -z "$GH_TOKEN" ]]; then
  printf 'GitHub token with repository Contents: write permission (input hidden): ' >/dev/tty
  IFS= read -r -s GH_TOKEN </dev/tty || fail "GitHub token input unavailable"
  printf '\n' >/dev/tty
fi
[[ -n "$GH_TOKEN" ]] || fail "GitHub Release upload token is required"
export GH_TOKEN

TMP_DIR="$(mktemp -d)"
chmod 700 "$TMP_DIR"
GITHUB_CURL_CONFIG="$TMP_DIR/github-curl.conf"
printf 'header = "Authorization: Bearer %s"\nheader = "Accept: application/vnd.github+json"\n' "$GH_TOKEN" > "$GITHUB_CURL_CONFIG"
chmod 600 "$GITHUB_CURL_CONFIG"
github_curl() { curl --config "$GITHUB_CURL_CONFIG" "$@"; }

PINNED_SOURCE_SHA="${T02_EXPECTED_SOURCE_SHA:-}"
if [[ -z "$PINNED_SOURCE_SHA" || ! "$PINNED_SOURCE_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  fail "T02_EXPECTED_SOURCE_SHA is required and must be a full 40-character commit SHA"
fi
LATEST_SOURCE_SHA="$(github_curl --fail --silent --show-error --retry 3 \
  "https://api.github.com/repos/mojtaba-arvin/agent-native/releases?per_page=100" | \
  python3 -c 'import json,re,sys; releases=json.load(sys.stdin); expected=sys.argv[1]; matches=[r for r in releases if re.fullmatch(r"t02-image-[0-9a-f]{40}",str(r.get("tag_name",""))) and r.get("target_commitish")==r.get("tag_name","")[len("t02-image-"):] and not r.get("draft") and not r.get("prerelease") and isinstance(r.get("published_at"),str)]; matches=[r for r in matches if r["tag_name"]=="t02-image-"+expected] if expected else matches; matches.sort(key=lambda r:(r["published_at"],r["tag_name"])); print(matches[-1]["tag_name"][len("t02-image-"):] if matches else "")' "$PINNED_SOURCE_SHA")" || fail "could not resolve the requested published immutable T02 image Release"
[[ "$LATEST_SOURCE_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "no published T02 image Release exists for the selected source SHA"
if [[ -n "$PINNED_SOURCE_SHA" && "$LATEST_SOURCE_SHA" != "$PINNED_SOURCE_SHA" ]]; then
  fail "selected image Release does not match the pinned host-launcher source SHA"
fi
[[ "$LATEST_SOURCE_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "latest published T02 image source SHA is invalid"
LATEST_LOCK_SHA256="$(github_curl --fail --silent --show-error --retry 3 \
  "https://api.github.com/repos/mojtaba-arvin/agent-native/releases/tags/t02-image-$LATEST_SOURCE_SHA" | \
  python3 -c 'import json,re,sys; r=json.load(sys.stdin); assets={a["name"] for a in r.get("assets",[])}; required={"t02-image-lock.json","t02-image-lock.json.sha256","t02-sbom.spdx.json"}; m=re.search(r"Image lock SHA-256: ([0-9a-f]{64})",r.get("body","")); assert r.get("tag_name")=="t02-image-"+sys.argv[1] and not r.get("draft") and not r.get("prerelease") and required.issubset(assets) and m; print(m.group(1))' "$LATEST_SOURCE_SHA")" || fail "latest T02 image Release lacks a verifiable lock checksum sidecar or SBOM"
[[ "$LATEST_LOCK_SHA256" =~ ^[0-9a-f]{64}$ ]] || fail "latest T02 image lock SHA-256 is invalid"

PREFLIGHT_LOG="$TMP_DIR/host-validation.log"
STATE_ROOT="$HOME/.local/state/agent-native/t02"

EXISTING_STATE="$(python3 - "$STATE_ROOT" "$REQUESTED_STATE" "$LATEST_SOURCE_SHA" "$LATEST_LOCK_SHA256" <<'PY'
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

root = Path(sys.argv[1])
requested = sys.argv[2]
expected_source_sha = sys.argv[3]
expected_lock_sha = sys.argv[4]
if not re.fullmatch(r"[0-9a-f]{40}", expected_source_sha) or not re.fullmatch(r"[0-9a-f]{64}", expected_lock_sha):
    raise SystemExit("latest published T02 image source SHA is invalid")
run_id = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}$")
uid = os.getuid()

def check_root():
    if root.is_symlink():
        raise SystemExit("T02 protected state root must not be a symlink")
    if not root.exists():
        return False
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o700:
        raise SystemExit("T02 protected state root ownership or permissions are invalid")
    return True

def read_env_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError(f"protected runtime file ownership or permissions are invalid: {path.name}")
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        match = re.fullmatch(r"(?:export )?([A-Z_]+)=(.*)", line)
        if not match:
            raise ValueError(f"unexpected protected runtime assignment in {path.name}")
        parsed = shlex.split(match.group(2))
        if len(parsed) != 1:
            raise ValueError(f"ambiguous protected runtime assignment in {path.name}")
        values[match.group(1)] = parsed[0]
    return values

def inspect_value(container, template):
    result = subprocess.run(
        ["docker", "inspect", "--format", template, container],
        capture_output=True, text=True, timeout=15, check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"protected PostgreSQL container is unavailable: {container}")
    return result.stdout.strip()

def state_is_reusable(candidate, prereg, expected_source_sha, expected_lock_sha):
    claim_dir = candidate / "cohort-claim"
    if claim_dir.exists() or claim_dir.is_symlink():
        raise ValueError("preregistration has already been consumed by a measured attempt")
    if prereg.get("source_sha") != expected_source_sha:
        raise ValueError("preregistration source SHA is not the latest published T02 image source SHA")
    protected_paths = (
        candidate / "preregistration.json",
        candidate / "preregistration.sha256",
        candidate / "preflight-publication-receipt.json",
        candidate / "image-lock.json",
        candidate / "image-source.json",
        candidate / "host-fingerprint.txt",
        candidate / "host-fingerprint.sha256",
        candidate / "postgres-storage-profile.txt",
        candidate / "host-probe" / "host-probe.json",
        candidate / "host-probe" / "loadgen-calibration" / "calibration.json",
    )
    for protected_path in protected_paths:
        item = protected_path.lstat()
        if not stat.S_ISREG(item.st_mode) or item.st_uid != uid or stat.S_IMODE(item.st_mode) != 0o600:
            raise ValueError(f"protected preflight file ownership, type, or permissions are invalid: {protected_path.name}")
    host_probe_dir = candidate / "host-probe"
    host_probe_info = host_probe_dir.lstat()
    if not stat.S_ISDIR(host_probe_info.st_mode) or host_probe_info.st_uid != uid or stat.S_IMODE(host_probe_info.st_mode) != 0o700:
        raise ValueError("protected host-probe directory ownership or permissions are invalid")
    calibration_dir = host_probe_dir / "loadgen-calibration"
    calibration_dir_info = calibration_dir.lstat()
    if not stat.S_ISDIR(calibration_dir_info.st_mode) or calibration_dir_info.st_uid != uid or stat.S_IMODE(calibration_dir_info.st_mode) != 0o700:
        raise ValueError("protected load-generator calibration directory ownership or permissions are invalid")
    image_lock_path = candidate / "image-lock.json"
    image_lock = json.loads(image_lock_path.read_text(encoding="utf-8"))
    actual_lock_sha = hashlib.sha256(image_lock_path.read_bytes()).hexdigest()
    if actual_lock_sha != expected_lock_sha:
        raise ValueError(
            "image lock does not match the selected published Release checksum: "
            f"expected={expected_lock_sha} actual={actual_lock_sha}"
        )
    image_source = json.loads((candidate / "image-source.json").read_text(encoding="utf-8"))
    host_probe_path = candidate / "host-probe" / "host-probe.json"
    host_probe = json.loads(host_probe_path.read_text(encoding="utf-8"))
    image_ref = prereg.get("image_ref")
    if prereg.get("status") != "frozen" or prereg.get("schema_version") != 2:
        raise ValueError("preregistration is not a frozen schema-v2 document")
    if not isinstance(image_ref, str) or not image_ref.startswith("ghcr.io/mojtaba-arvin/agent-native-t02@sha256:") or len(image_ref.rsplit(":", 1)[-1]) != 64:
        raise ValueError("preregistration does not pin an immutable T02 image digest")
    prereg_sha = hashlib.sha256((candidate / "preregistration.json").read_bytes()).hexdigest()
    prereg_sidecar = (candidate / "preregistration.sha256").read_text(encoding="ascii").strip().split()
    if prereg_sidecar != [prereg_sha, "preregistration.json"]:
        raise ValueError("preregistration checksum sidecar is invalid")
    fingerprint_sha = hashlib.sha256((candidate / "host-fingerprint.txt").read_bytes()).hexdigest()
    fingerprint_sidecar = (candidate / "host-fingerprint.sha256").read_text(encoding="ascii").strip().split()
    if fingerprint_sidecar != [fingerprint_sha, "host-fingerprint.txt"]:
        raise ValueError("host fingerprint checksum sidecar is invalid")
    if image_lock.get("source_sha") != expected_source_sha or image_lock.get("image_ref") != image_ref:
        raise ValueError("immutable image lock does not match the latest published image source and preregistration")
    if image_source.get("source_sha") != expected_source_sha:
        raise ValueError("image source manifest is not bound to the latest published T02 image")
    if host_probe.get("source_sha") != expected_source_sha or host_probe.get("image_ref") != image_ref or host_probe.get("status") != "pass":
        raise ValueError("host probe is not bound to the latest published image source and immutable image")
    if host_probe.get("candidate_benchmark_dispatched") is not False or host_probe.get("preregistration_frozen") is not False:
        raise ValueError("host probe must remain a preflight-only record")
    if prereg.get("token_hmac_key_sha256") != host_probe.get("token_hmac_key_sha256"):
        raise ValueError("token-key fingerprint does not match preregistration")
    if prereg.get("candidate_source_shas") != host_probe.get("candidate_source_shas"):
        raise ValueError("candidate source pins do not match host probe")
    if host_probe.get("postgres", {}).get("distinct_clusters") is not True or host_probe.get("postgres", {}).get("equivalent_build_and_settings") is not True:
        raise ValueError("PostgreSQL preflight is not equivalent and isolated")
    if hashlib.sha256(host_probe_path.read_bytes()).hexdigest() != prereg.get("host_probe_sha256"):
        raise ValueError("host probe digest does not match preregistration")
    if hashlib.sha256((candidate / "host-fingerprint.txt").read_bytes()).hexdigest() != prereg.get("host_fingerprint_sha256"):
        raise ValueError("host fingerprint digest does not match preregistration")
    if image_lock.get("platform") != "linux/amd64" or image_lock.get("provenance") != "GitHub artifact attestation":
        raise ValueError("immutable image lock lacks the required platform/provenance")
    if not re.fullmatch(r"[0-9a-f]{64}", str(image_lock.get("sbom_sha256", ""))):
        raise ValueError("immutable image lock SBOM digest is invalid")
    calibration_path = candidate / "host-probe" / "loadgen-calibration" / "calibration.json"
    calibration = json.loads(calibration_path.read_text(encoding="utf-8"))
    if calibration.get("status") != "pass" or hashlib.sha256(calibration_path.read_bytes()).hexdigest() != prereg.get("load_generator_calibration_sha256"):
        raise ValueError("load-generator calibration does not match preregistration")
    if hashlib.sha256((candidate / "postgres-storage-profile.txt").read_bytes()).hexdigest() != prereg.get("postgres_storage_profile_sha256"):
        raise ValueError("PostgreSQL storage profile does not match preregistration")
    receipt = json.loads((candidate / "preflight-publication-receipt.json").read_text(encoding="utf-8"))
    if receipt.get("schema_version") != 1 or receipt.get("task") != "T02-preflight" or receipt.get("status") != "verified":
        raise ValueError("authenticated preflight publication receipt is missing or unverified")
    if receipt.get("source_sha") != expected_source_sha or receipt.get("image_ref") != image_ref or receipt.get("preregistration_sha256") != prereg_sha:
        raise ValueError("preflight publication receipt is not bound to the latest image and preregistration")
    if not re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("asset_sha256", ""))) or not re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("receipt_sha256", ""))) or int(receipt.get("asset_size", 0)) <= 0:
        raise ValueError("preflight publication receipt digest or size is invalid")
    for field in ("release_url", "asset_url", "receipt_url"):
        parsed_url = urlsplit(str(receipt.get(field, "")))
        if parsed_url.scheme != "https" or parsed_url.hostname != "github.com":
            raise ValueError(f"preflight publication receipt {field} is not a GitHub HTTPS URL")
    containers = read_env_file(candidate / "postgres-containers.env")
    credentials = read_env_file(candidate / "pg-credentials.env")
    expected_names = {
        "PG_RUST": "t02-pg-rust-",
        "PG_GO": "t02-pg-go-",
        "VOL_RUST": "t02-pg-rust-",
        "VOL_GO": "t02-pg-go-",
    }
    for key, prefix in expected_names.items():
        value = containers.get(key, "")
        if not value.startswith(prefix) or "/" in value or "\\x00" in value:
            raise ValueError(f"protected runtime resource identity is invalid: {key}")
    pairs = (
        ("rust", "PG_RUST", "VOL_RUST", 5433, "T02_RUST_DSN"),
        ("go", "PG_GO", "VOL_GO", 5434, "T02_GO_DSN"),
    )
    host_ports = set()
    for role, container_key, volume_key, internal_port, dsn_key in pairs:
        container = containers[container_key]
        volume = containers[volume_key]
        if container != volume:
            raise ValueError(f"protected {role} container/volume identity mismatch")
        if inspect_value(container, "{{.Config.Image}}") != prereg.get("image_ref"):
            raise ValueError(f"protected {role} container image does not match preregistration")
        if inspect_value(container, "{{.HostConfig.NetworkMode}}") != "bridge":
            raise ValueError(f"legacy or non-bridge PostgreSQL state is not automatically reusable: {container}")
        mount = inspect_value(
            container,
            '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}',
        )
        if mount != volume:
            raise ValueError(f"protected {role} volume mount identity mismatch")
        dsn = credentials.get(dsn_key, "")
        parsed = urlsplit(dsn)
        if parsed.scheme not in ("postgres", "postgresql") or parsed.hostname != "127.0.0.1" or parsed.port is None:
            raise ValueError(f"protected {role} DSN must target a numeric loopback port")
        host_port = parsed.port
        if host_port in host_ports:
            raise ValueError("Rust and Go PostgreSQL host ports are not distinct")
        host_ports.add(host_port)
        bindings = json.loads(inspect_value(container, "{{json .HostConfig.PortBindings}}") or "{}")
        entries = bindings.get(f"{internal_port}/tcp")
        if not isinstance(entries, list) or len(entries) != 1:
            raise ValueError(f"protected {role} PostgreSQL port binding is missing or ambiguous")
        binding = entries[0]
        if binding.get("HostIp") != "127.0.0.1" or binding.get("HostPort") != str(host_port):
            raise ValueError(f"protected {role} PostgreSQL binding does not match its DSN")
        running = inspect_value(container, "{{.State.Running}}")
        if running != "true":
            ss = shutil.which("ss")
            if not ss:
                raise ValueError("ss is required to validate a stopped protected PostgreSQL port")
            listener = subprocess.run(
                [ss, "-H", "-ltn", f"sport = :{host_port}"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            if listener.returncode != 0 or listener.stdout.strip():
                raise ValueError(f"stopped protected PostgreSQL host port is not safely reusable: {host_port}")
    return True

if requested:
    path = Path(requested).expanduser()
    if not path.is_absolute():
        raise SystemExit("T02_RUNTIME_STATE_DIR must be an absolute path")
    if not check_root():
        raise SystemExit("Requested T02 protected state root does not exist")
    if path.parent.resolve(strict=True) != root.resolve(strict=True) or not run_id.fullmatch(path.name):
        raise SystemExit("T02_RUNTIME_STATE_DIR must identify one direct child run directory")
    if path.is_symlink() or not path.is_dir():
        raise SystemExit("Requested T02 runtime state is not a real directory")
    try:
        prereg = __import__("json").loads((path / "preregistration.json").read_text(encoding="utf-8"))
        state_is_reusable(path, prereg, expected_source_sha, expected_lock_sha)
    except (OSError, ValueError, KeyError, TypeError, __import__("json").JSONDecodeError) as error:
        raise SystemExit(f"Requested T02 state is not a compatible protected bridge-network state: {error}")
    print(path.resolve(strict=True))
    raise SystemExit(0)

if not check_root():
    raise SystemExit(0)

candidates = []
for child in root.iterdir():
    if run_id.fullmatch(child.name):
        if child.is_symlink() or not child.is_dir():
            raise SystemExit("A T02 run-state entry is not a real directory; refusing unsafe reuse")
        candidates.append(child)

verified = []
image_re = re.compile(r"^ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}$")
for candidate in candidates:
    try:
        info = candidate.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("runtime-state directory ownership or permissions are invalid")
        prereg_path = candidate / "preregistration.json"
        checksum_path = candidate / "preregistration.sha256"
        receipt_path = candidate / "preflight-publication-receipt.json"
        for path in (prereg_path, checksum_path, receipt_path):
            item = path.lstat()
            if not stat.S_ISREG(item.st_mode) or item.st_uid != uid or stat.S_IMODE(item.st_mode) != 0o600:
                raise ValueError("protected preflight file ownership, type, or permissions are invalid")
        prereg_bytes = prereg_path.read_bytes()
        prereg_sha = __import__("hashlib").sha256(prereg_bytes).hexdigest()
        prereg = __import__("json").loads(prereg_bytes)
        receipt = __import__("json").loads(receipt_path.read_text(encoding="utf-8"))
        checksum = checksum_path.read_text(encoding="ascii").strip()
        if checksum != f"{prereg_sha}  preregistration.json":
            raise ValueError("preregistration checksum mismatch")
        if prereg.get("status") != "frozen" or not image_re.fullmatch(str(prereg.get("image_ref", ""))):
            raise ValueError("preregistration is not a frozen immutable-image record")
        if receipt.get("schema_version") != 1 or receipt.get("task") != "T02-preflight" or receipt.get("status") != "verified" or receipt.get("preregistration_sha256") != prereg_sha:
            raise ValueError("publication receipt does not verify this preregistration")
        if receipt.get("source_sha") != expected_source_sha or receipt.get("image_ref") != prereg.get("image_ref"):
            raise ValueError("publication receipt is not bound to the latest published image")
        state_is_reusable(candidate, prereg, expected_source_sha, expected_lock_sha)
        verified.append(candidate)
    except (OSError, ValueError, KeyError, TypeError, __import__("json").JSONDecodeError):
        continue

if verified:
    # Run IDs are UTC timestamps plus random suffixes; lexical order is chronological.
    # Reuse the newest record whose frozen preregistration and publication receipt verify.
    selected = max(verified, key=lambda path: path.name)
    print(selected.resolve(strict=True))

PY
)" || fail "could not select one safe T02 host-state record"

if [[ -n "$EXISTING_STATE" ]]; then
  EXISTING_PREREG_SHA="$(sha256sum "$EXISTING_STATE/preregistration.json" | awk '{print $1}')"
  CLAIM_HTTP_CODE="$(github_curl --silent --show-error --retry 3 \
    -o /dev/null -w '%{http_code}' \
    "https://api.github.com/repos/mojtaba-arvin/agent-native/releases/tags/t02-cohort-claim-$EXISTING_PREREG_SHA")" || fail "could not verify global T02 preregistration claim status"
  case "$CLAIM_HTTP_CODE" in
    404) ;;
    200)
      printf 'The selected preregistration is already globally claimed; preparing a fresh preflight instead.\n'
      EXISTING_STATE=""
      ;;
    *) fail "unexpected GitHub response while checking global T02 claim: HTTP $CLAIM_HTTP_CODE" ;;
  esac
fi

if [[ -n "$EXISTING_STATE" ]]; then
  printf 'Reusing the existing protected T02 host-state record in this complete run.\n'
  printf 'export T02_RUNTIME_STATE_DIR=%q\n' "$EXISTING_STATE" > "$PREFLIGHT_LOG"
  EXISTING_PREREG_SHA="$(sha256sum "$EXISTING_STATE/preregistration.json" | awk '{print $1}')"
  printf 'PREREGISTRATION_SHA256=%s\n' "$EXISTING_PREREG_SHA" >> "$PREFLIGHT_LOG"
else
  printf 'No compatible protected bridge-network T02 state exists; creating a fresh isolated preflight in this complete run.\n'
  bash "$SCRIPT_DIR/run-t02-local-preflight.sh" 2>&1 | tee "$PREFLIGHT_LOG"
fi

PARSED="$(python3 - "$PREFLIGHT_LOG" "$HOME/.local/state/agent-native/t02" "$LATEST_SOURCE_SHA" "$LATEST_LOCK_SHA256" <<'PY'
import hashlib
import json
import os
import re
import shlex
import stat
import sys
from pathlib import Path

log = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
root = Path(sys.argv[2]).resolve(strict=True)
expected_source_sha = sys.argv[3]
expected_lock_sha = sys.argv[4]
state_lines = [line for line in log if line.startswith("export T02_RUNTIME_STATE_DIR=")]
sha_lines = [line for line in log if line.startswith("PREREGISTRATION_SHA256=")]
if len(state_lines) != 1 or len(sha_lines) != 1:
    raise SystemExit("preflight output did not contain exactly one runtime-state path and preregistration digest")

values = shlex.split(state_lines[0].split("=", 1)[1])
if len(values) != 1:
    raise SystemExit("preflight runtime-state path is ambiguous")
state = Path(values[0])
if not state.is_absolute():
    raise SystemExit("preflight runtime-state path must be absolute")
if state.parent.resolve(strict=True) != root:
    raise SystemExit("preflight runtime-state path is outside the documented T02 state root")
if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}", state.name):
    raise SystemExit("preflight runtime-state run ID is malformed")
info = state.lstat()
if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
    raise SystemExit("preflight runtime-state directory ownership or permissions are invalid")

prereg_path = state / "preregistration.json"
receipt_path = state / "preflight-publication-receipt.json"
for path in (prereg_path, receipt_path, state / "image-lock.json", state / "image-source.json"):
    if path.is_symlink():
        raise SystemExit(f"preflight state contains an unexpected symlink: {path.name}")
    item = path.lstat()
    if not stat.S_ISREG(item.st_mode) or item.st_uid != os.getuid() or stat.S_IMODE(item.st_mode) != 0o600:
        raise SystemExit(f"preflight state file ownership or permissions are invalid: {path.name}")

prereg_bytes = prereg_path.read_bytes()
prereg_sha = hashlib.sha256(prereg_bytes).hexdigest()
reported_sha = sha_lines[0].split("=", 1)[1]
if not re.fullmatch(r"[0-9a-f]{64}", reported_sha) or reported_sha != prereg_sha:
    raise SystemExit("preflight-reported preregistration SHA-256 does not match the protected file")
checksum = (state / "preregistration.sha256").read_text(encoding="utf-8").strip()
if checksum != f"{prereg_sha}  preregistration.json":
    raise SystemExit("protected preregistration checksum file does not match")
prereg = json.loads(prereg_bytes)
image_lock = json.loads((state / "image-lock.json").read_text(encoding="utf-8"))
image_source = json.loads((state / "image-source.json").read_text(encoding="utf-8"))
actual_lock_sha = hashlib.sha256((state / "image-lock.json").read_bytes()).hexdigest()
if actual_lock_sha != expected_lock_sha:
    raise SystemExit(
        "preflight image lock does not match the selected published Release checksum: "
        f"expected={expected_lock_sha} actual={actual_lock_sha}"
    )
if prereg.get("source_sha") != image_lock.get("source_sha") or prereg.get("source_sha") != image_source.get("source_sha") or prereg.get("source_sha") != expected_source_sha:
    raise SystemExit("preflight preregistration is not bound to the latest exact published image source")
if prereg.get("image_ref") != image_lock.get("image_ref"):
    raise SystemExit("preflight preregistration image reference does not match the immutable image lock")
if prereg.get("source_sha") != expected_source_sha:
    raise SystemExit("preflight preregistration does not bind the latest published T02 image source SHA")
if prereg.get("status") != "frozen":
    raise SystemExit("preflight did not create a frozen preregistration")
image_ref = prereg.get("image_ref")
if not isinstance(image_ref, str) or not re.fullmatch(
    r"ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}", image_ref
):
    raise SystemExit("frozen preregistration does not pin an immutable T02 image digest")
receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
if receipt.get("schema_version") != 1 or receipt.get("task") != "T02-preflight" or receipt.get("status") != "verified" or receipt.get("preregistration_sha256") != prereg_sha or receipt.get("source_sha") != expected_source_sha or receipt.get("image_ref") != image_ref:
    raise SystemExit("preflight publication receipt does not verify this frozen preregistration")
print(state)
print(prereg_sha)
PY
)" || fail "could not validate the frozen T02 preflight state"

STATE_PATH="${PARSED%%$'\n'*}"
PREREG_SHA="${PARSED#*$'\n'}"
[[ -n "$STATE_PATH" && -n "$PREREG_SHA" && "$STATE_PATH" != "$PARSED" ]] || fail "preflight state path/digest output is malformed"

printf '\nInternal validation, preregistration publication, and authenticated read-back are verified.\n'
printf 'Protected runtime state: %s\n' "$(basename "$STATE_PATH")"
printf 'Frozen preregistration SHA-256: %s\n' "$PREREG_SHA"
printf 'All host, image, preregistration, and publication checks passed.\n'
printf 'Starting the measured ten-pair cohort automatically in this same command.\n'
export T02_RUNTIME_STATE_DIR="$STATE_PATH"
bash "$SCRIPT_DIR/run-t02-measured.sh"
