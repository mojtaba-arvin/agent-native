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
PREFLIGHT_LOG="$TMP_DIR/host-validation.log"
STATE_ROOT="$HOME/.local/state/agent-native/t02"

EXISTING_STATE="$(python3 - "$STATE_ROOT" "$REQUESTED_STATE" <<'PY'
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

def state_is_reusable(candidate, prereg):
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
        state_is_reusable(path, prereg)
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
        if receipt.get("status") != "verified" or receipt.get("preregistration_sha256") != prereg_sha:
            raise ValueError("publication receipt does not verify this preregistration")
        state_is_reusable(candidate, prereg)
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
  printf 'Reusing the existing protected T02 host-state record in this complete run.\n'
  printf 'export T02_RUNTIME_STATE_DIR=%q\n' "$EXISTING_STATE" > "$PREFLIGHT_LOG"
  EXISTING_PREREG_SHA="$(sha256sum "$EXISTING_STATE/preregistration.json" | awk '{print $1}')"
  printf 'PREREGISTRATION_SHA256=%s\n' "$EXISTING_PREREG_SHA" >> "$PREFLIGHT_LOG"
else
  printf 'No compatible protected bridge-network T02 state exists; creating a fresh isolated preflight in this complete run.\n'
  bash "$SCRIPT_DIR/run-t02-local-preflight.sh" 2>&1 | tee "$PREFLIGHT_LOG"
fi

PARSED="$(python3 - "$PREFLIGHT_LOG" "$HOME/.local/state/agent-native/t02" <<'PY'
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
for path in (prereg_path, receipt_path):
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
if prereg.get("status") != "frozen":
    raise SystemExit("preflight did not create a frozen preregistration")
image_ref = prereg.get("image_ref")
if not isinstance(image_ref, str) or not re.fullmatch(
    r"ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}", image_ref
):
    raise SystemExit("frozen preregistration does not pin an immutable T02 image digest")
receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
if receipt.get("status") != "verified" or receipt.get("preregistration_sha256") != prereg_sha:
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
