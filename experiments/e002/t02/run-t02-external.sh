#!/usr/bin/env bash
# T02 external-host launcher. Run as a standalone Bash process; never source it.
set -Eeuo pipefail
umask 077
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_SHA=""
PREREG_SHA256=""
GH_TOKEN="${GH_TOKEN:-}"
ATTEMPT_STATUS="failed"
DIAGNOSTIC_CODE="execution_failed"

IMAGE_REF="${1:-}"
IMAGE_NAME="ghcr.io/mojtaba-arvin/agent-native-t02"
KEY_HEX="000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
TOKEN_KEY_SHA256="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(bytes.fromhex(sys.argv[1])).hexdigest())' "$KEY_HEX")"
export TOKEN_KEY_SHA256
EVIDENCE_DIR="${T02_EVIDENCE_DIR:-$PWD/t02-evidence-$(date -u +%Y%m%dT%H%M%SZ)}"
LOGIN_DONE=0
ACTIVE_CONTAINER=""
RELEASE_META=""
IMAGE_LOCK_META=""
UPLOAD_RESPONSE=""
RELEASE_UPLOAD_URL=""
RELEASE_ID=""
CLAIM_DIR=""
CLAIM_CREATED=0
COHORT_RUN_ID=""
T02_TEST_MODE="${T02_TEST_MODE:-0}"
PROC_ROOT="${T02_PROC_ROOT:-/proc}"
CGROUP_ROOT="${T02_CGROUP_ROOT:-/sys/fs/cgroup}"
T02_RUNTIME_STATE_DIR="${T02_RUNTIME_STATE_DIR:-}"
CI_REHEARSAL_FLAG=""
if [[ "${T02_CI_REHEARSAL:-0}" == "1" ]]; then CI_REHEARSAL_FLAG="--ci-rehearsal"; fi

cleanup() {
  local status=$?
  if [[ -n "$ACTIVE_CONTAINER" ]]; then
    docker logs "$ACTIVE_CONTAINER" >/dev/null 2>&1 || true
    docker stop --time 10 "$ACTIVE_CONTAINER" >/dev/null 2>&1 || true
    docker rm "$ACTIVE_CONTAINER" >/dev/null 2>&1 || true
    ACTIVE_CONTAINER=""
  fi
  if [[ "$LOGIN_DONE" == "1" ]]; then docker logout ghcr.io >/dev/null 2>&1 || true; fi
  [[ -z "$RELEASE_META" ]] || rm -f "$RELEASE_META"
  [[ -z "$IMAGE_LOCK_META" ]] || rm -f "$IMAGE_LOCK_META"
  [[ -z "$UPLOAD_RESPONSE" ]] || rm -f "$UPLOAD_RESPONSE"
  if [[ "$T02_TEST_MODE" != "1" && -d "$EVIDENCE_DIR" && -n "$PREREG_SHA256" && -n "$GH_TOKEN" && -n "$SOURCE_SHA" ]]; then
    rm -rf "$EVIDENCE_DIR/host-preflight" || true
    find "$EVIDENCE_DIR" -type f -name '.pg-*' -delete || true
    find "$EVIDENCE_DIR" -type f -name '*.log' -delete || true
    local attempt_status="$ATTEMPT_STATUS"
    if [[ "$status" -eq 0 && "$ATTEMPT_STATUS" == "completed" ]]; then attempt_status="completed"; fi
    if [[ "$status" -eq 130 || "$status" -eq 143 ]]; then attempt_status="interrupted"; fi
    if python3 "$SCRIPT_DIR/publish-measured-evidence.py" --evidence-dir "$EVIDENCE_DIR" --source-sha "$SOURCE_SHA" --image-ref "$IMAGE_REF" --prereg-sha256 "$PREREG_SHA256" --status "$attempt_status" --diagnostic-code "$DIAGNOSTIC_CODE"; then
      if [[ "$status" -eq 0 && "$ATTEMPT_STATUS" == "completed" ]]; then
        if python3 "$SCRIPT_DIR/publish-measured-evidence.py" --cleanup-host-state --runtime-state-dir "$T02_RUNTIME_STATE_DIR" --preregistration "$T02_PREREGISTRATION" --host-probe-dir "$T02_HOST_PROBE_DIR" --image-ref "$IMAGE_REF" --cohort-evidence-dir "$EVIDENCE_DIR"; then
          rm -rf "$EVIDENCE_DIR"
          printf 'PASS: complete ten-pair evidence independently verified; protected PostgreSQL containers, volumes, and host state removed.\n'
        else
          printf 'WARNING: measured evidence was published, but the complete-cohort cleanup gate failed; protected state and recovery evidence retained at %s and %s\n' "$T02_RUNTIME_STATE_DIR" "$EVIDENCE_DIR" >&2
          status=2
        fi
      else
        printf 'Measured attempt status=%s; protected PostgreSQL containers, volumes, preregistration, runtime state, and recovery evidence retained at %s and %s\n' "$attempt_status" "$T02_RUNTIME_STATE_DIR" "$EVIDENCE_DIR" >&2
      fi
    else
      printf 'ERROR: measured evidence publication failed; recovery evidence retained at %s\n' "$EVIDENCE_DIR" >&2
      if [[ "$status" -eq 0 ]]; then status=2; fi
    fi
  fi
  if [[ "$CLAIM_CREATED" == "1" && -n "$CLAIM_DIR" && -d "$CLAIM_DIR" ]]; then
    local claim_status="failed"
    if [[ "$status" -eq 0 && "$ATTEMPT_STATUS" == "completed" ]]; then claim_status="completed"; fi
    if [[ "$status" -eq 130 || "$status" -eq 143 || "$ATTEMPT_STATUS" == "interrupted" ]]; then claim_status="interrupted"; fi
    python3 - "$CLAIM_DIR" "$claim_status" "$status" "$DIAGNOSTIC_CODE" <<'PY' || true
import json, os, pathlib, sys
root=pathlib.Path(sys.argv[1])
path=root/"claim.json"
try:
    claim=json.loads(path.read_text(encoding="utf-8"))
except (OSError, ValueError):
    claim={"schema_version":1,"status":"incomplete"}
claim["status"]=sys.argv[2]
claim["exit_code"]=int(sys.argv[3])
claim["diagnostic_code"]=sys.argv[4]
claim["finished_at"]=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
temporary=root/f".claim-{os.getpid()}.tmp"
flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0)
fd=os.open(temporary,flags,0o600)
with os.fdopen(fd,"w",encoding="utf-8") as stream:
    json.dump(claim,stream,indent=2,sort_keys=True)
    stream.write("\n")
    stream.flush()
    os.fsync(stream.fileno())
os.replace(temporary,path)
directory_fd=os.open(root,os.O_RDONLY)
try: os.fsync(directory_fd)
finally: os.close(directory_fd)
PY
  fi
  unset GHCR_TOKEN GH_TOKEN AGENT_NATIVE_E002_POSTGRES_DSN
  exit "$status"
}
trap cleanup EXIT
trap 'DIAGNOSTIC_CODE=command_failed' ERR
trap 'ATTEMPT_STATUS=interrupted; DIAGNOSTIC_CODE=signal_interrupt; exit 130' INT
trap 'ATTEMPT_STATUS=interrupted; DIAGNOSTIC_CODE=signal_terminate; exit 143' TERM

fail() { DIAGNOSTIC_CODE="validation_or_execution_failed"; printf 'ERROR: %s\n' "$*" >&2; exit 2; }
[[ "$#" -eq 1 ]] || fail "usage: run-t02-external.sh ghcr.io/mojtaba-arvin/agent-native-t02@sha256:<64 hex>"
[[ "$IMAGE_REF" =~ ^ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}$ ]] || fail "a full immutable T02 image digest is required; mutable tags are rejected"
[[ "$(uname -s)" == "Linux" && "$(uname -m)" == "x86_64" ]] || fail "T02 external acceptance requires Linux amd64"
[[ -r /sys/fs/cgroup/cgroup.controllers ]] || fail "unified cgroup v2 is required"
command -v docker >/dev/null 2>&1 || fail "Docker CLI is required"
command -v curl >/dev/null 2>&1 || fail "curl is required"
command -v python3 >/dev/null 2>&1 || fail "python3 is required to verify preregistration"
command -v ss >/dev/null 2>&1 || fail "ss is required to check the candidate listen port"
if [[ "$T02_TEST_MODE" == "1" ]]; then
  [[ -n "${T02_TEST_BIN:-}" ]] || fail "T02_TEST_MODE requires an explicit mocked Docker bin directory"
  [[ -f "$T02_TEST_BIN/docker" && -x "$T02_TEST_BIN/docker" ]] || fail "T02_TEST_MODE Docker mock is missing"
  [[ "$(command -v docker)" == "$T02_TEST_BIN/docker" ]] || fail "T02_TEST_MODE refuses a Docker executable outside T02_TEST_BIN"
fi
if [[ "$T02_TEST_MODE" != "1" && ( -n "${T02_PROC_ROOT:-}" || -n "${T02_CGROUP_ROOT:-}" ) ]]; then fail "cgroup root overrides are restricted to T02_TEST_MODE=1"; fi
docker info >/dev/null 2>&1 || fail "Docker daemon is not reachable"
[[ -n "${T02_RUST_DSN:-}" && -n "${T02_GO_DSN:-}" ]] || fail "set T02_RUST_DSN and T02_GO_DSN to two separately provisioned PostgreSQL instances"
[[ -n "${T02_PREREGISTRATION:-}" && -f "$T02_PREREGISTRATION" ]] || fail "T02_PREREGISTRATION must point to a frozen preregistration JSON"
if [[ "$T02_TEST_MODE" != "1" ]]; then
  [[ -n "$T02_RUNTIME_STATE_DIR" && -d "$T02_RUNTIME_STATE_DIR" ]] || fail "T02_RUNTIME_STATE_DIR must point to the protected PostgreSQL state directory printed by preflight"
  T02_RUNTIME_STATE_DIR="$(cd "$T02_RUNTIME_STATE_DIR" && pwd)"
  [[ -f "$T02_RUNTIME_STATE_DIR/pg-credentials.env" && -f "$T02_RUNTIME_STATE_DIR/postgres-containers.env" ]] || fail "protected PostgreSQL runtime state files are missing"
  source "$T02_RUNTIME_STATE_DIR/postgres-containers.env"
fi
[[ -n "${T02_HOST_PROBE_DIR:-}" && -f "$T02_HOST_PROBE_DIR/host-probe/host-probe.json" ]] || fail "T02_HOST_PROBE_DIR must point to a successful host preflight evidence directory"
if [[ "$T02_TEST_MODE" != "1" ]]; then
  [[ "$T02_HOST_PROBE_DIR" == "$T02_RUNTIME_STATE_DIR" && "$T02_PREREGISTRATION" == "$T02_RUNTIME_STATE_DIR/preregistration.json" ]] || fail "preflight evidence and protected runtime state must use the exact exported paths"
fi
[[ "$T02_RUST_DSN" != "$T02_GO_DSN" ]] || fail "Rust and Go must use distinct PostgreSQL DSNs"
if ss -ltn | grep -Eq ":8080$"; then fail "candidate port 8080 is already in use"; fi
mkdir -p "$EVIDENCE_DIR"
EVIDENCE_DIR="$(cd "$EVIDENCE_DIR" && pwd)"
chmod 700 "$EVIDENCE_DIR"
if [[ "$T02_TEST_MODE" != "1" ]]; then
  case "$EVIDENCE_DIR/" in "$T02_RUNTIME_STATE_DIR/"*) fail "measured evidence directory must not be inside protected runtime state" ;; esac
  case "$T02_RUNTIME_STATE_DIR/" in "$EVIDENCE_DIR/"*) fail "measured evidence directory must not contain protected runtime state" ;; esac
fi

if ! docker image inspect "$IMAGE_REF" >/dev/null 2>&1 && ! docker pull "$IMAGE_REF"; then
  if [[ -z "${GHCR_USER:-}" ]]; then read -r -p "GHCR username: " GHCR_USER </dev/tty || fail "GHCR username input unavailable"; fi
  if [[ -z "${GHCR_TOKEN:-}" ]]; then
    printf 'GHCR package-read token (input hidden): ' >/dev/tty
    IFS= read -r -s GHCR_TOKEN </dev/tty || fail "GHCR token input unavailable"
    printf '\n' >/dev/tty
  fi
  [[ -n "$GHCR_USER" && -n "$GHCR_TOKEN" ]] || fail "empty GHCR credentials are not accepted"
  printf '%s' "$GHCR_TOKEN" | docker login ghcr.io --username "$GHCR_USER" --password-stdin >/dev/null
  LOGIN_DONE=1
  unset GHCR_TOKEN
  docker pull "$IMAGE_REF"
fi

actual_platform="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$IMAGE_REF")"
[[ "$actual_platform" == "linux/amd64" ]] || fail "image platform mismatch: $actual_platform"
SOURCE_SHA="$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$IMAGE_REF")"
[[ "$SOURCE_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "image source revision label is missing or invalid"
if [[ "$T02_TEST_MODE" != "1" ]]; then
  if [[ -z "${GH_TOKEN:-}" ]] && command -v gh >/dev/null 2>&1; then
    GH_TOKEN="$(gh auth token --hostname github.com 2>/dev/null || true)"
  fi
  if [[ -z "${GH_TOKEN:-}" ]]; then
    printf 'GitHub token with release-asset upload permission (input hidden): ' >/dev/tty
    IFS= read -r -s GH_TOKEN </dev/tty || fail "GitHub token input unavailable"
    printf '\n' >/dev/tty
  fi
  [[ -n "$GH_TOKEN" ]] || fail "GitHub release upload token is required before benchmark dispatch"
  RELEASE_META="$(mktemp)"
  curl --fail --silent --show-error --retry 3 \
    -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/mojtaba-arvin/agent-native/releases/tags/t02-image-$SOURCE_SHA" \
    -o "$RELEASE_META" || fail "versioned T02 image release is unavailable; refusing benchmark dispatch"
  RELEASE_ID="$(python3 - "$RELEASE_META" "$SOURCE_SHA" <<'PY'
import json,sys
release=json.load(open(sys.argv[1],encoding="utf-8"))
assert release.get("tag_name")==f"t02-image-{sys.argv[2]}" and not release.get("draft")
assets={asset.get("name"):asset for asset in release.get("assets",[])}
assert {"t02-image-lock.json","t02-sbom.spdx.json"}.issubset(assets)
print(release["id"])
PY
)" || fail "versioned T02 image release lacks its immutable lock or SBOM"
  IMAGE_LOCK_URL="$(python3 - "$RELEASE_META" <<'PY'
import json,sys
assets={asset.get("name"):asset for asset in json.load(open(sys.argv[1],encoding="utf-8")).get("assets",[])}
print(assets["t02-image-lock.json"]["browser_download_url"])
PY
)" || fail "could not resolve image-lock download URL"
  IMAGE_LOCK_META="$(mktemp)"
  curl --location --fail --silent --show-error --retry 3 --retry-delay 2 \
    -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/octet-stream" \
    "$IMAGE_LOCK_URL" -o "$IMAGE_LOCK_META" || fail "could not download immutable T02 image lock"
  python3 - "$IMAGE_LOCK_META" "$IMAGE_REF" "$SOURCE_SHA" <<'PY' || fail "immutable image lock does not match the requested image digest or source"
import json,re,sys
lock=json.load(open(sys.argv[1],encoding="utf-8"))
assert lock.get("image_ref")==sys.argv[2] and lock.get("source_sha")==sys.argv[3]
assert lock.get("platform")=="linux/amd64"
assert isinstance(lock.get("base_images"),dict) and set(lock["base_images"])=={"go","rust","postgres"}
assert all(re.fullmatch(r".+@sha256:[0-9a-f]{64}",value) for value in lock["base_images"].values())
assert re.fullmatch(r"[0-9a-f]{64}",lock.get("sbom_sha256",""))
assert lock.get("provenance")=="GitHub artifact attestation"
PY
  RELEASE_UPLOAD_URL="$(python3 - "$RELEASE_META" <<'PY'
import json,sys
print(json.load(open(sys.argv[1],encoding="utf-8"))["upload_url"].split("{",1)[0])
PY
)" || fail "could not resolve GitHub release asset upload endpoint"
  [[ "$RELEASE_ID" =~ ^[1-9][0-9]*$ && "$RELEASE_UPLOAD_URL" == https://uploads.github.com/* ]] || fail "invalid GitHub release upload metadata"
fi
T02_PREREGISTRATION="$(cd "$(dirname "$T02_PREREGISTRATION")" && pwd)/$(basename "$T02_PREREGISTRATION")"
T02_HOST_PROBE_DIR="$(cd "$T02_HOST_PROBE_DIR" && pwd)"
HOST_PROBE_JSON="$T02_HOST_PROBE_DIR/host-probe/host-probe.json"
HOST_PROBE_SHA256="$(sha256sum "$HOST_PROBE_JSON" | awk '{print $1}')"
HOST_FINGERPRINT_SHA256="$(sha256sum "$T02_HOST_PROBE_DIR/host-fingerprint.txt" | awk '{print $1}')"
PREREG_SHA256="$(sha256sum "$T02_PREREGISTRATION" | awk '{print $1}')"
python3 - "$T02_PREREGISTRATION" "$HOST_PROBE_JSON" "$IMAGE_REF" "$SOURCE_SHA" "$HOST_PROBE_SHA256" "$HOST_FINGERPRINT_SHA256" "$TOKEN_KEY_SHA256" > "$EVIDENCE_DIR/pairs.tsv" <<'PY'
import json, re, sys
p=json.load(open(sys.argv[1], encoding="utf-8"))
h=json.load(open(sys.argv[2], encoding="utf-8"))
assert p.get("status") == "frozen" and p.get("frozen_at")
assert p.get("schema_version") == 2
bootstrap_seed=p.get("bootstrap_seed")
assert isinstance(bootstrap_seed,int) and not isinstance(bootstrap_seed,bool) and 0 <= bootstrap_seed <= (2**64-1)
assert re.fullmatch(r"[0-9a-f]{32}",p.get("randomization_seed",""))
assert bootstrap_seed != int(p["randomization_seed"],16)
assert p.get("bootstrap_resamples") == 10000
assert re.fullmatch(r"[0-9a-f]{64}",p.get("failure_assertion_set_sha256",""))
assert p.get("failure_assertion_executor_ready") is True
assert p.get("image_ref") == sys.argv[3] and h.get("image_ref") == sys.argv[3]
assert p.get("source_sha") == sys.argv[4] and h.get("source_sha") == sys.argv[4]
assert p.get("accepted_integration_sha") == "1c6d3734eebed800ce95b023a512923ba6281e2e"
assert p.get("host_probe_sha256") == sys.argv[5]
assert p.get("host_fingerprint_sha256") == sys.argv[6] == h.get("host_fingerprint_sha256")
assert p.get("token_hmac_key_sha256") == sys.argv[7] == h.get("token_hmac_key_sha256")
expected={"rust":"d84302138b1ac4fce2d971d2ea8a673d2432605e","go":"1a9a41af5e55ba960329ed9cd5635024bf1f23b7"}
assert p.get("candidate_source_shas") == h.get("candidate_source_shas") == expected
assert h.get("status") == "pass" and h.get("candidate_benchmark_dispatched") is False
assert h.get("preregistration_frozen") is False
assert h.get("postgres", {}).get("distinct_clusters") is True
assert h.get("postgres", {}).get("equivalent_build_and_settings") is True
assert h.get("load_generator", {}).get("status") == "pass"
assert p.get("load_generator_capacity") == h.get("load_generator_capacity")
lg=h.get("load_generator_cgroup", {})
assert lg.get("cpu_max") == "200000 100000" and lg.get("memory_max") == 2147483648 and lg.get("memory_swap_max") == 0
assert p.get("load_generator_cgroup") == {"cpu_max": "200000 100000", "memory_max": 2147483648, "memory_swap_max": 0}
assert p.get("postgres_by_candidate") == {"rust": h["postgres"]["rust"], "go": h["postgres"]["go"]}
assert p.get("request_count") == 5000 and p.get("warmup_requests") == 250
assert p.get("target_rps") == 100 and p.get("concurrency") == 32
assert p.get("late_threshold_ms") == 10 and p.get("max_lateness_ms") == 250
pairs=p.get("pairs")
assert isinstance(pairs,list) and len(pairs)==10
ids=set(); seeds=set(); firsts={"rust":0,"go":0}
for pair in pairs:
    pair_id=pair.get("pair_id"); seed=pair.get("seed"); order=pair.get("candidate_order")
    assert isinstance(pair_id,str) and re.fullmatch(r"pair-[0-9]{2}",pair_id)
    assert pair_id not in ids; ids.add(pair_id)
    assert isinstance(seed,str) and seed and seed not in seeds; seeds.add(seed)
    assert order in (["rust","go"],["go","rust"])
    firsts[order[0]]+=1
    assert re.fullmatch(r"[0-9a-f]{64}",pair.get("schedule_sha256",""))
    assert re.fullmatch(r"[0-9a-f]{64}",pair.get("fixture_sha256",""))
assert firsts["rust"] >= 4 and firsts["go"] >= 4
for pair in pairs:
    print("\t".join((pair["pair_id"],pair["seed"],pair["candidate_order"][0],pair["candidate_order"][1])))
PY
cp "$T02_PREREGISTRATION" "$EVIDENCE_DIR/preregistration.json"
PG_RUST_CONTAINER="$(awk -F= '$1=="postgres_rust_container" {print $2}' "$T02_HOST_PROBE_DIR/host-fingerprint.txt")"
PG_GO_CONTAINER="$(awk -F= '$1=="postgres_go_container" {print $2}' "$T02_HOST_PROBE_DIR/host-fingerprint.txt")"
[[ -n "$PG_RUST_CONTAINER" && -n "$PG_GO_CONTAINER" && "$PG_RUST_CONTAINER" != "$PG_GO_CONTAINER" ]] || fail "PostgreSQL container names missing from host fingerprint"
if [[ "$T02_TEST_MODE" == "1" ]]; then
  for pg_container in "$PG_RUST_CONTAINER" "$PG_GO_CONTAINER"; do
    [[ "$(docker inspect --format '{{.State.Running}}' "$pg_container")" == "true" ]] || fail "PostgreSQL container is not running: $pg_container"
    [[ "$(docker inspect --format '{{.Config.Image}}' "$pg_container")" == "$IMAGE_REF" ]] || fail "PostgreSQL container image digest mismatch: $pg_container"
  done
else
  for pg_role in rust go; do
    if [[ "$pg_role" == "rust" ]]; then
      pg_container="$PG_RUST_CONTAINER"; pg_volume="$VOL_RUST"; pg_port=5433
    else
      pg_container="$PG_GO_CONTAINER"; pg_volume="$VOL_GO"; pg_port=5434
    fi
    [[ "$pg_container" == "t02-pg-$pg_role-"* && "$pg_volume" == "$pg_container" ]] || fail "protected PostgreSQL container/volume identity mismatch for $pg_role"
    docker inspect "$pg_container" >/dev/null 2>&1 || fail "protected PostgreSQL container is missing: $pg_container"
    [[ "$(docker inspect --format '{{.Config.Image}}' "$pg_container")" == "$IMAGE_REF" ]] || fail "PostgreSQL container image digest mismatch: $pg_container"
    actual_volume="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$pg_container")"
    [[ "$actual_volume" == "$pg_volume" ]] || fail "PostgreSQL container volume identity mismatch: $pg_container"
    network_mode="$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$pg_container")"
    if [[ "$pg_role" == "rust" ]]; then pg_dsn="$T02_RUST_DSN"; else pg_dsn="$T02_GO_DSN"; fi
    host_port="$(python3 - "$pg_dsn" <<'PY'
import sys
from urllib.parse import urlsplit
parsed=urlsplit(sys.argv[1])
if parsed.scheme not in ("postgres", "postgresql") or parsed.hostname != "127.0.0.1" or parsed.port is None:
    raise SystemExit("protected PostgreSQL DSN must target a numeric loopback host port")
print(parsed.port)
PY
)" || fail "could not validate the protected $pg_role PostgreSQL DSN endpoint"
    if [[ "$network_mode" == "bridge" ]]; then
      runtime_ports="$(docker inspect --format '{{json .NetworkSettings.Ports}}' "$pg_container")"
      python3 - "$runtime_ports" "$pg_port" "$host_port" "$pg_container" <<'PY' || fail "protected $pg_role PostgreSQL loopback port binding does not match its DSN"
import json,re,sys
ports=json.loads(sys.argv[1])
items=ports.get(f"{sys.argv[2]}/tcp")
if not isinstance(items,list) or len(items)!=1:
    raise SystemExit(f"expected exactly one runtime-published binding for {sys.argv[3]}")
binding=items[0]
if binding.get("HostIp")!="127.0.0.1" or binding.get("HostPort")!=sys.argv[3]:
    raise SystemExit(f"runtime-published binding is not the exact loopback DSN endpoint for {sys.argv[4]}")
if not re.fullmatch(r"[1-9][0-9]{0,4}",binding.get("HostPort","")) or int(binding["HostPort"])>65535:
    raise SystemExit(f"runtime-published host port is invalid for {sys.argv[4]}")
PY
    elif [[ "$network_mode" == "host" ]]; then
      [[ "$host_port" == "$pg_port" ]] || fail "legacy host-network PostgreSQL DSN port does not match the protected container port"
      if [[ "$(docker inspect --format '{{.State.Running}}' "$pg_container")" != "true" ]]; then
        occupied_port="$(ss -H -ltnp "sport = :$pg_port" 2>/dev/null || true)"
        if [[ -n "$occupied_port" ]]; then
          printf 'Refusing to restart legacy host-network PostgreSQL container; host port %s is already owned by another listener:\n' "$pg_port" >&2
          printf '%s\n' "$occupied_port" >&2
          fail "protected PostgreSQL host port $pg_port is occupied; no container or volume was changed"
        fi
      fi
    else
      fail "unsupported protected PostgreSQL network mode for $pg_container: $network_mode"
    fi
    if [[ "$(docker inspect --format '{{.State.Running}}' "$pg_container")" != "true" ]]; then
      printf 'Restarting the verified stopped PostgreSQL container: %s\n' "$pg_container"
      docker start "$pg_container" >/dev/null || fail "could not restart protected PostgreSQL container: $pg_container"
    fi
    pg_ready=0
    for _ in $(seq 1 120); do
      if docker exec "$pg_container" pg_isready -h 127.0.0.1 -p "$pg_port" -U postgres -d agent_native >/dev/null 2>&1; then pg_ready=1; break; fi
      if [[ "$(docker inspect --format '{{.State.Running}}' "$pg_container")" != "true" ]]; then break; fi
      sleep 1
    done
    if [[ "$pg_ready" != "1" ]]; then
      printf 'ERROR: verified PostgreSQL container did not become ready: %s\n' "$pg_container" >&2
      docker inspect --format 'PostgreSQL container state: status={{.State.Status}} running={{.State.Running}} exit_code={{.State.ExitCode}} oom_killed={{.State.OOMKilled}} error={{.State.Error}}' "$pg_container" >&2 || true
      printf '%s\n' 'Recent PostgreSQL container logs (last 100 lines):' >&2
      docker logs --tail 100 "$pg_container" >&2 || true
      fail "verified PostgreSQL container did not become ready; diagnostics are shown above and protected state was retained"
    fi
    expected_system_id="$(docker exec --user postgres "$pg_container" pg_controldata /var/lib/postgresql/data/pgdata | awk -F: '/Database system identifier/ {gsub(/[[:space:]]/, "", $2); print $2}')"
    actual_system_id="$(docker exec "$pg_container" psql -h 127.0.0.1 -p "$pg_port" -U postgres -d agent_native -Atqc 'SELECT system_identifier FROM pg_control_system()')"
    if [[ ! "$expected_system_id" =~ ^[0-9]+$ || "$actual_system_id" != "$expected_system_id" ]]; then
      printf 'ERROR: PostgreSQL readiness for %s resolved to a different cluster.\n' "$pg_container" >&2
      printf 'Expected protected-volume system identifier: %s\n' "$expected_system_id" >&2
      printf 'Connected server system identifier: %s\n' "$actual_system_id" >&2
      fail "refusing host-port aliasing; protected PostgreSQL state was retained"
    fi
    frozen_system_id="$(python3 - "$T02_PREREGISTRATION" "$pg_role" <<'PY'
import json,sys
prereg=json.load(open(sys.argv[1],encoding="utf-8"))
print(prereg["postgres_by_candidate"][sys.argv[2]]["system_identifier"])
PY
)"
    if [[ ! "$frozen_system_id" =~ ^[0-9]+$ || "$expected_system_id" != "$frozen_system_id" ]]; then
      printf 'ERROR: protected PostgreSQL volume %s does not match the frozen host-probe identity.\n' "$pg_container" >&2
      printf 'Protected-volume system identifier: %s\n' "$expected_system_id" >&2
      printf 'Frozen preregistration system identifier: %s\n' "$frozen_system_id" >&2
      fail "preregistration is stale for the protected PostgreSQL volume; no candidate was dispatched and protected state was retained"
    fi
  done
fi


container_cgroup_dir() {
  local name="$1" pid rel dir
  pid="$(docker inspect --format '{{.State.Pid}}' "$name")"
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || fail "invalid host PID for container $name"
  rel="$(awk -F: '$1=="0" {print $3}' "$PROC_ROOT/$pid/cgroup")"
  [[ "$rel" == /* && "$rel" != *"/../"* && "$rel" != */.. ]] || fail "unsafe cgroup path for $name"
  dir="$(readlink -f "$CGROUP_ROOT$rel")"
  [[ "$dir" == "$CGROUP_ROOT"/* && -d "$dir" ]] || fail "cannot resolve cgroup for $name"
  printf '%s' "$dir"
}

run_candidate() {
  local candidate="$1" dsn="$2" schema="$3" binary="$4" pair_id="$5" seed="$6" pg_container="$7"
  local name="t02-$pair_id-$candidate" ready=0 worker_ready=0 worker_token="" worker_health_json="" cgroup_dir cpu_before oom_before oom_kill_before pg_cgroup_dir pg_cpu_before
  local -a worker_env=()
  local startup_start_ns startup_ready_ns
  local warm_dir="$EVIDENCE_DIR/$pair_id/$candidate-warmup"
  local measured_dir="$EVIDENCE_DIR/$pair_id/$candidate"
  mkdir -p "$EVIDENCE_DIR/$pair_id"
  printf '\n=== T02 %s candidate / %s: source %s ===\n' "$pair_id" "$candidate" "$SOURCE_SHA"
  if [[ "$candidate" == "go" ]]; then
    worker_token="$(docker run --rm --network none --read-only --entrypoint python3 \
      --env PYTHONDONTWRITEBYTECODE=1 --env "AGENT_NATIVE_TOKEN_HMAC_KEY_HEX=$KEY_HEX" \
      "$IMAGE_REF" /opt/t02/experiments/e002/t02/worker_token.py --candidate "$candidate" --tenant tenant-a)"
    [[ "$worker_token" == AN-CAP-V1* ]] || fail "$candidate worker bearer token generation failed"
    worker_env=(--env "AGENT_NATIVE_WORKER_BEARER_TOKEN=$worker_token")
  fi
  startup_start_ns="$(python3 -c 'import time; print(time.monotonic_ns())')"
  AGENT_NATIVE_E002_POSTGRES_DSN="$dsn" docker run --detach --name "$name" --network host --user 65532:65532 --read-only --cap-drop=ALL --security-opt no-new-privileges --pids-limit=256 \
    --cpus=1 --memory=1g --memory-swap=1g --tmpfs /tmp:rw,noexec,nosuid,size=64m --tmpfs /var/lib/postgresql/data:rw,size=64m \
    --env AGENT_NATIVE_E002_POSTGRES_DSN --env "AGENT_NATIVE_E002_POSTGRES_SCHEMA=$schema" \
    --env "AGENT_NATIVE_TOKEN_HMAC_KEY_HEX=$KEY_HEX" "${worker_env[@]}" --env AGENT_NATIVE_BIND_ADDR=127.0.0.1:8080 \
    --entrypoint "$binary" "$IMAGE_REF" >/dev/null
  ACTIVE_CONTAINER="$name"
  for _ in $(seq 1 120); do
    if ! docker inspect --format '{{.State.Running}}' "$name" 2>/dev/null | grep -q true; then break; fi
    if curl --silent --max-time 2 --fail http://127.0.0.1:8080/health >/dev/null; then
      ready=1
      break
    fi
    sleep 1
  done
  [[ "$ready" == "1" ]] || fail "$candidate candidate HTTP service did not become healthy; inspect $EVIDENCE_DIR/$pair_id/$name.log"
  if [[ "$candidate" == "go" ]]; then
    for _ in $(seq 1 60); do
      worker_health_json="$(curl --silent --max-time 2 --fail \
        --header "Authorization: Bearer $worker_token" \
        http://127.0.0.1:8080/internal/worker/health || true)"
      if [[ -n "$worker_health_json" ]] && python3 -c 'import json,sys; health=json.load(sys.stdin); raise SystemExit(0 if health.get("http_readiness") is True and health.get("database_readiness") is True and health.get("worker_readiness") is True else 1)' <<<"$worker_health_json"; then
        worker_ready=1
        break
      fi
      sleep 1
    done
    [[ "$worker_ready" == "1" ]] || fail "$candidate candidate worker did not become ready; inspect $EVIDENCE_DIR/$pair_id/$name.log"
  fi
  startup_ready_ns="$(python3 -c 'import time; print(time.monotonic_ns())')"
  [[ "$startup_ready_ns" =~ ^[0-9]+$ && "$startup_start_ns" =~ ^[0-9]+$ ]] || fail "monotonic startup timestamps are invalid"
  (( startup_ready_ns > startup_start_ns )) || fail "candidate readiness timestamp did not follow container start"
  cgroup_dir="$(container_cgroup_dir "$name")"
  [[ "$(cat "$cgroup_dir/cpu.max")" == "100000 100000" ]] || fail "$candidate candidate cpu.max mismatch"
  [[ "$(cat "$cgroup_dir/memory.max")" == "1073741824" ]] || fail "$candidate candidate memory.max mismatch"
  [[ "$(cat "$cgroup_dir/memory.swap.max")" == "0" ]] || fail "$candidate candidate swap must be disabled"
  oom_before="$(awk '$1=="oom" {print $2}' "$cgroup_dir/memory.events")"
  oom_kill_before="$(awk '$1=="oom_kill" {print $2}' "$cgroup_dir/memory.events")"
  pg_cgroup_dir="$(container_cgroup_dir "$pg_container")"
  [[ "$(cat "$pg_cgroup_dir/cpu.max")" == "200000 100000" ]] || fail "$candidate PostgreSQL cpu.max mismatch"
  [[ "$(cat "$pg_cgroup_dir/memory.max")" == "4294967296" ]] || fail "$candidate PostgreSQL memory.max mismatch"
  [[ "$(cat "$pg_cgroup_dir/memory.swap.max")" == "0" ]] || fail "$candidate PostgreSQL swap must be disabled"
  [[ -r "$pg_cgroup_dir/io.stat" ]] || fail "$candidate PostgreSQL io.stat unavailable"
  awk '{print}' "$pg_cgroup_dir/memory.events" > "$EVIDENCE_DIR/$pair_id/.pg-$candidate-memory-events-before"
  AGENT_NATIVE_E002_POSTGRES_DSN="$dsn" docker run --rm --network host --user "$(id -u):$(id -g)" --read-only --cap-drop=ALL --security-opt no-new-privileges --pids-limit=256 --cpus=2 --memory=2g --memory-swap=2g \
    --tmpfs /tmp:rw,noexec,nosuid,size=128m --tmpfs /var/lib/postgresql/data:rw,size=64m --env PYTHONDONTWRITEBYTECODE=1 --env AGENT_NATIVE_E002_POSTGRES_DSN \
    --env T02_CI_REHEARSAL --env GITHUB_ACTIONS --env GITHUB_WORKFLOW \
    --volume "$EVIDENCE_DIR:/evidence" --volume "$T02_PREREGISTRATION:/preregistration.json:ro" --volume "$HOST_PROBE_JSON:/host-probe.json:ro" \
    --entrypoint python3 "$IMAGE_REF" /opt/t02/experiments/e002/t02/runner.py \
    --candidate "$candidate" --pair-id "$pair_id" --binary /opt/t02/bin/t02-openloop \
    --source-sha "$SOURCE_SHA" --base-url http://127.0.0.1:8080 \
    --output-dir "/evidence/$pair_id/$candidate-warmup" --schema "$schema" --seed "$seed" --phase warmup \
    --preregistration /preregistration.json --host-probe /host-probe.json --image-ref "$IMAGE_REF" ${CI_REHEARSAL_FLAG:+$CI_REHEARSAL_FLAG}
  cpu_before="$(awk '$1=="usage_usec" {print $2}' "$cgroup_dir/cpu.stat")"
  pg_cpu_before="$(awk '$1=="usage_usec" {print $2}' "$pg_cgroup_dir/cpu.stat")"
  printf '%s\n' "$pg_cpu_before" > "$EVIDENCE_DIR/$pair_id/.pg-$candidate-cpu-before"
  cp "$pg_cgroup_dir/io.stat" "$EVIDENCE_DIR/$pair_id/.pg-$candidate-io-before"
  AGENT_NATIVE_E002_POSTGRES_DSN="$dsn" docker run --rm --network host --user "$(id -u):$(id -g)" --read-only --cap-drop=ALL --security-opt no-new-privileges --pids-limit=256 --cpus=2 --memory=2g --memory-swap=2g \
    --tmpfs /tmp:rw,noexec,nosuid,size=128m --tmpfs /var/lib/postgresql/data:rw,size=64m --env PYTHONDONTWRITEBYTECODE=1 --env AGENT_NATIVE_E002_POSTGRES_DSN \
    --env T02_CI_REHEARSAL --env GITHUB_ACTIONS --env GITHUB_WORKFLOW \
    --volume "$EVIDENCE_DIR:/evidence" --volume "$T02_PREREGISTRATION:/preregistration.json:ro" --volume "$HOST_PROBE_JSON:/host-probe.json:ro" \
    --entrypoint python3 "$IMAGE_REF" /opt/t02/experiments/e002/t02/runner.py \
    --candidate "$candidate" --pair-id "$pair_id" --binary /opt/t02/bin/t02-openloop \
    --source-sha "$SOURCE_SHA" --base-url http://127.0.0.1:8080 \
    --output-dir "/evidence/$pair_id/$candidate" --schema "$schema" --seed "$seed" --phase measured \
    --warmup-manifest "/evidence/$pair_id/$candidate-warmup/phase_manifest.json" \
    --preregistration /preregistration.json --host-probe /host-probe.json --image-ref "$IMAGE_REF" ${CI_REHEARSAL_FLAG:+$CI_REHEARSAL_FLAG}
  docker logs "$name" >/dev/null 2>&1 || true
  python3 - "$cgroup_dir" "$cpu_before" "$oom_before" "$oom_kill_before" "$measured_dir/candidate_cgroup.json" <<'PY'
import json, os, pathlib, sys
root=pathlib.Path(sys.argv[1])
cpu_before=int(sys.argv[2]); oom_before=int(sys.argv[3] or 0); oom_kill_before=int(sys.argv[4] or 0)
ci_rehearsal=os.environ.get("T02_CI_REHEARSAL")=="1"
def pairs(path):
    return {k:int(v) for k,v in (line.split() for line in path.read_text().splitlines())}
cpu_after=pairs(root/"cpu.stat")
events=pairs(root/"memory.events")
usage_delta=cpu_after["usage_usec"]-cpu_before
memory_peak=int((root/"memory.peak").read_text())
cpu_max=(root/"cpu.max").read_text().strip()
memory_max=int((root/"memory.max").read_text())
swap_max=int((root/"memory.swap.max").read_text())
oom_delta=events.get("oom",0)-oom_before
oom_kill_delta=events.get("oom_kill",0)-oom_kill_before
if cpu_max!="100000 100000" or memory_max!=1073741824 or swap_max!=0:
    raise SystemExit("candidate_cgroup_limit_mismatch")
gate_failures=[]
if usage_delta/1_000_000>25.0:
    gate_failures.append(f"candidate_cpu_budget_exceeded:{usage_delta/1_000_000:.6f}")
if memory_peak>1073741824:
    gate_failures.append(f"candidate_memory_budget_exceeded:{memory_peak}")
if oom_delta or oom_kill_delta:
    gate_failures.append(f"candidate_oom_event:{oom_delta}:{oom_kill_delta}")
if gate_failures and not ci_rehearsal:
    raise SystemExit("|".join(gate_failures))
report={"cpu_max":cpu_max,"memory_max":memory_max,"memory_swap_max":swap_max,
        "cpu_usage_usec_delta":usage_delta,"cpu_seconds_per_5000":usage_delta/1_000_000,
        "cpu_stat_after":cpu_after,"memory_peak_bytes":memory_peak,
        "memory_events_after":events,"oom_delta":oom_delta,"oom_kill_delta":oom_kill_delta,
        "gate_status":"fail" if gate_failures else "pass","gate_failures":gate_failures}
pathlib.Path(sys.argv[5]).write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
PY
  python3 - "$pg_cgroup_dir" "$EVIDENCE_DIR/$pair_id/.pg-$candidate-cpu-before" "$EVIDENCE_DIR/$pair_id/.pg-$candidate-io-before" "$EVIDENCE_DIR/$pair_id/.pg-$candidate-memory-events-before" "$measured_dir/postgres_cgroup.json" <<'PY'
import json, os, pathlib, sys
root=pathlib.Path(sys.argv[1])
ci_rehearsal=os.environ.get("T02_CI_REHEARSAL")=="1"
cpu_before=int(pathlib.Path(sys.argv[2]).read_text().strip())
def pairs(path):
    return {k:int(v) for k,v in (line.split() for line in path.read_text().splitlines())}
def io_pairs(path):
    result={}
    for line in path.read_text().splitlines():
        fields=line.split()
        if not fields: continue
        result[fields[0]]={key:int(value) for key,value in (item.split("=") for item in fields[1:])}
    return result
io_before=io_pairs(pathlib.Path(sys.argv[3]))
events_before=pairs(pathlib.Path(sys.argv[4]))
cpu_after=pairs(root/"cpu.stat")
io_after=io_pairs(root/"io.stat")
events_after=pairs(root/"memory.events")
usage_delta=cpu_after["usage_usec"]-cpu_before
io_delta={}
for device in sorted(set(io_before)|set(io_after)):
    io_delta[device]={}
    for key,value in io_after.get(device,{}).items():
        delta=value-io_before.get(device,{}).get(key,0)
        if delta<0: raise SystemExit(f"postgres_io_stats_reset:{device}:{key}")
        io_delta[device][key]=delta
memory_peak=int((root/"memory.peak").read_text())
cpu_max=(root/"cpu.max").read_text().strip()
memory_max=int((root/"memory.max").read_text())
swap_max=int((root/"memory.swap.max").read_text())
oom_delta=events_after.get("oom",0)-events_before.get("oom",0)
oom_kill_delta=events_after.get("oom_kill",0)-events_before.get("oom_kill",0)
if cpu_max!="200000 100000" or memory_max!=4294967296 or swap_max!=0:
    raise SystemExit("postgres_cgroup_limit_mismatch")
gate_failures=[]
if memory_peak>4294967296:
    gate_failures.append(f"postgres_memory_budget_exceeded:{memory_peak}")
if oom_delta or oom_kill_delta:
    gate_failures.append(f"postgres_oom_event:{oom_delta}:{oom_kill_delta}")
if gate_failures and not ci_rehearsal:
    raise SystemExit("|".join(gate_failures))
report={"cpu_max":cpu_max,"memory_max":memory_max,"memory_swap_max":swap_max,
        "cpu_usage_usec_delta":usage_delta,"cpu_seconds":usage_delta/1_000_000,
        "cpu_stat_after":cpu_after,"io_stat_delta":io_delta,"memory_peak_bytes":memory_peak,
        "memory_events_after":events_after,"oom_delta":oom_delta,"oom_kill_delta":oom_kill_delta,
        "gate_status":"fail" if gate_failures else "pass","gate_failures":gate_failures}
pathlib.Path(sys.argv[5]).write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
PY
  python3 - "$measured_dir/run_manifest.json" "$measured_dir/candidate_cgroup.json" "$HOST_PROBE_SHA256" "$HOST_FINGERPRINT_SHA256" "$PREREG_SHA256" "$IMAGE_REF" "$startup_start_ns" "$startup_ready_ns" <<'PY'
import hashlib, json, os, pathlib, sys
manifest_path=pathlib.Path(sys.argv[1]); cgroup_path=pathlib.Path(sys.argv[2])
manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
cgroup=json.loads(cgroup_path.read_text(encoding="utf-8"))
manifest["candidate_cgroup"]=cgroup
postgres_cgroup_path=manifest_path.parent/"postgres_cgroup.json"
postgres_cgroup=json.loads(postgres_cgroup_path.read_text(encoding="utf-8"))
manifest["postgres_cgroup"]=postgres_cgroup
manifest_failures=list(manifest.get("failures") or [])
if cgroup.get("gate_status")!="pass":
    manifest_failures.extend(cgroup.get("gate_failures") or ["candidate_cgroup_gate_failed"])
if postgres_cgroup.get("gate_status")!="pass":
    manifest_failures.extend(postgres_cgroup.get("gate_failures") or ["postgres_cgroup_gate_failed"])
if manifest_failures:
    manifest["status"]="fail"
    manifest["failures"]=manifest_failures
manifest["postgres_cgroup_sha256"]=hashlib.sha256(postgres_cgroup_path.read_bytes()).hexdigest()
manifest["candidate_cgroup_sha256"]=hashlib.sha256(cgroup_path.read_bytes()).hexdigest()
ci_rehearsal=os.environ.get("T02_CI_REHEARSAL") == "1"
manifest["controlled_host"]=(os.environ.get("T02_TEST_MODE") != "1" and not ci_rehearsal)
manifest["measurement_class"]=("ci_rehearsal_non_capacity" if ci_rehearsal else ("test_mock_non_capacity" if os.environ.get("T02_TEST_MODE") == "1" else "controlled_host_candidate_measurement"))
manifest["capacity_evidence_authorized"]=False
manifest["selection_authorized"]=False
manifest["runtime_selection_authorized"]=False
manifest["host_probe_sha256"]=sys.argv[3]
manifest["host_fingerprint_sha256"]=sys.argv[4]
manifest["token_hmac_key_sha256"]=os.environ.get("TOKEN_KEY_SHA256", "")
manifest["preregistration_sha256"]=sys.argv[5]
manifest["image_ref"]=sys.argv[6]
startup_start_ns=int(sys.argv[7]); startup_ready_ns=int(sys.argv[8])
if startup_start_ns <= 0 or startup_ready_ns <= startup_start_ns:
    raise SystemExit("invalid_monotonic_startup_timestamps")
manifest["startup_ms"]=(startup_ready_ns-startup_start_ns)/1_000_000
manifest["startup_measurement"]={
    "clock":"CLOCK_MONOTONIC",
    "start_monotonic_ns":startup_start_ns,
    "ready_monotonic_ns":startup_ready_ns,
    "ready_probe":"GET /health returned a successful response",
}
encoded=json.dumps(manifest,indent=2,sort_keys=True).encode()+b"\n"
manifest_path.write_bytes(encoded)
(manifest_path.parent/"run_manifest.sha256").write_text(hashlib.sha256(encoded).hexdigest()+"  run_manifest.json\n",encoding="ascii")
PY
  docker stop --time 10 "$name" >/dev/null
  docker rm "$name" >/dev/null
  ACTIVE_CONTAINER=""
  run_status="$(python3 - "$measured_dir/run_manifest.json" <<'PY'
import json, pathlib, sys
print(json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")).get("status", "missing"))
PY
)"
  if [[ "$run_status" == "pass" ]]; then
    printf 'PASS: %s %s warmup, measured workload and candidate cgroup evidence completed\n' "$pair_id" "$candidate"
  else
    printf 'RECORDED: %s %s candidate status=%s; continuing CI evidence collection\n' "$pair_id" "$candidate" "$run_status"
  fi
}
# Atomically consume this preregistration before the first candidate is dispatched.
# The directory itself is the durable claim: even a crash before claim.json is
# written leaves the preregistration consumed and prevents an accidental replay.
CLAIM_ROOT="$(cd "$(dirname "$T02_PREREGISTRATION")" && pwd)"
CLAIM_DIR="$CLAIM_ROOT/cohort-claim"
if [[ "$T02_TEST_MODE" != "1" ]]; then
  [[ -n "$T02_RUNTIME_STATE_DIR" && -d "$T02_RUNTIME_STATE_DIR" ]] || fail "protected T02 runtime-state directory is required for the cohort claim"
  [[ "$(cd "$T02_RUNTIME_STATE_DIR" && pwd)" == "$CLAIM_ROOT" ]] || fail "preflight runtime-state directory and preregistration parent must match"
fi
COHORT_RUN_ID="$(basename "$CLAIM_ROOT")"
[[ "$COHORT_RUN_ID" =~ ^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}$ ]] || fail "runtime-state directory does not contain a valid preflight run ID"
if ! mkdir -m 700 -- "$CLAIM_DIR" 2>/dev/null; then
  fail "this frozen preregistration has already been consumed by a measured attempt; create a fresh host preflight and preregistration"
fi
CLAIM_CREATED=1
python3 - "$CLAIM_DIR" "$PREREG_SHA256" "$SOURCE_SHA" "$IMAGE_REF" "$COHORT_RUN_ID" <<'PY'
import json, os, pathlib, stat, sys
root=pathlib.Path(sys.argv[1])
info=root.lstat()
if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
    raise SystemExit("cohort_claim_directory_ownership_or_mode_invalid")
claim={
    "schema_version":1,
    "status":"running",
    "preregistration_sha256":sys.argv[2],
    "source_sha":sys.argv[3],
    "image_ref":sys.argv[4],
    "cohort_run_id":sys.argv[5],
    "started_at":__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
}
path=root/"claim.json"
flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0)
fd=os.open(path,flags,0o600)
with os.fdopen(fd,"w",encoding="utf-8") as stream:
    json.dump(claim,stream,indent=2,sort_keys=True)
    stream.write("\n")
    stream.flush()
    os.fsync(stream.fileno())
directory_fd=os.open(root,os.O_RDONLY)
try: os.fsync(directory_fd)
finally: os.close(directory_fd)
PY
printf 'Consumed preregistration %s for one measured cohort attempt (%s).\\n' "$PREREG_SHA256" "$COHORT_RUN_ID"
if [[ "$T02_TEST_MODE" != "1" ]]; then
  CLAIM_RECEIPT="$(python3 "$SCRIPT_DIR/publish-measured-evidence.py" --claim-preregistration --preregistration "$T02_PREREGISTRATION" --source-sha "$SOURCE_SHA" --image-ref "$IMAGE_REF" --prereg-sha256 "$PREREG_SHA256" --cohort-run-id "$COHORT_RUN_ID")"
  python3 - "$CLAIM_DIR/claim.json" "$CLAIM_RECEIPT" <<'PY'
import json, os, pathlib, re, sys
path=pathlib.Path(sys.argv[1])
claim=json.loads(path.read_text(encoding="utf-8"))
receipt=json.loads(sys.argv[2])
if receipt.get("status") != "claimed" or receipt.get("readback_verified") is not True:
    raise SystemExit("global_preregistration_claim_readback_not_verified")
if receipt.get("cohort_run_id") != claim.get("cohort_run_id"):
    raise SystemExit("global_preregistration_claim_id_mismatch")
if receipt.get("preregistration_sha256") != claim.get("preregistration_sha256"):
    raise SystemExit("global_preregistration_claim_preregistration_mismatch")
if not re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("asset_sha256", ""))):
    raise SystemExit("global_preregistration_claim_asset_digest_invalid")
release_url=receipt.get("release_url")
if not isinstance(release_url,str) or not release_url.startswith("https://github.com/mojtaba-arvin/agent-native/releases/tag/t02-cohort-claim-"):
    raise SystemExit("global_preregistration_claim_release_url_invalid")
claim["global_claim_release_url"]=release_url
claim["global_claim_asset_sha256"]=receipt["asset_sha256"]
claim["global_claim_readback_verified"]=True
temporary=path.parent/f".claim-{os.getpid()}.tmp"
flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0)
fd=os.open(temporary,flags,0o600)
with os.fdopen(fd,"w",encoding="utf-8") as stream:
    json.dump(claim,stream,indent=2,sort_keys=True)
    stream.write("\n")
    stream.flush()
    os.fsync(stream.fileno())
os.replace(temporary,path)
directory_fd=os.open(path.parent,os.O_RDONLY)
try: os.fsync(directory_fd)
finally: os.close(directory_fd)
PY
fi

while read -r pair_id seed first_candidate second_candidate; do
  for candidate in "$first_candidate" "$second_candidate"; do
    case "$candidate" in
      rust) run_candidate rust "$T02_RUST_DSN" e002_t02_rust /opt/t02/bin/agent-native-e002-rust "$pair_id" "$seed" "$PG_RUST_CONTAINER" ;;
      go) run_candidate go "$T02_GO_DSN" e002_t02_go /opt/t02/bin/agent-native-e002-go "$pair_id" "$seed" "$PG_GO_CONTAINER" ;;
      *) fail "invalid candidate in preregistration pair: $candidate" ;;
    esac
  done
done < "$EVIDENCE_DIR/pairs.tsv"

python3 - "$EVIDENCE_DIR" "$SOURCE_SHA" "$IMAGE_REF" "$PREREG_SHA256" "$HOST_PROBE_SHA256" "$HOST_FINGERPRINT_SHA256" <<'PY'
import hashlib, json, os, pathlib, sys
root=pathlib.Path(sys.argv[1])
ci_rehearsal=os.environ.get("T02_CI_REHEARSAL")=="1"
prereg=json.loads((root/"preregistration.json").read_text(encoding="utf-8"))
paired=[]
candidate_failures=[]
for pair in prereg["pairs"]:
    pair_id=pair["pair_id"]
    candidates={}
    for candidate in ("rust","go"):
        manifest_path=root/pair_id/candidate/"run_manifest.json"
        cgroup_path=root/pair_id/candidate/"candidate_cgroup.json"
        pg_cgroup_path=root/pair_id/candidate/"postgres_cgroup.json"
        manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
        cgroup=json.loads(cgroup_path.read_text(encoding="utf-8"))
        pg_cgroup=json.loads(pg_cgroup_path.read_text(encoding="utf-8"))
        if manifest.get("pair_id")!=pair_id or manifest.get("candidate")!=candidate:
            raise SystemExit(f"invalid_run_manifest:{pair_id}:{candidate}")
        if manifest.get("status")!="pass":
            if not ci_rehearsal or manifest.get("status")!="fail":
                raise SystemExit(f"invalid_run_manifest_status:{pair_id}:{candidate}:{manifest.get('status')}")
            candidate_failures.append({
                "pair_id":pair_id,
                "candidate":candidate,
                "status":manifest.get("status"),
                "failures":manifest.get("failures", []),
                "generator_exit_code":(manifest.get("measured_summary") or {}).get("generator_exit_code"),
            })
        drop_counters=(manifest.get("measured_summary") or {}).get("counters", {})
        dropped=drop_counters.get("dropped")
        dropped_late=drop_counters.get("dropped_late")
        dropped_concurrency=drop_counters.get("dropped_concurrency")
        if any(type(value) is not int or value < 0 for value in (dropped,dropped_late,dropped_concurrency)):
            raise SystemExit(f"drop_reason_counters_invalid:{pair_id}:{candidate}")
        if dropped_late+dropped_concurrency!=dropped:
            raise SystemExit(f"drop_reason_counters_mismatch:{pair_id}:{candidate}")
        assertion_counts = [manifest.get(key) for key in ("failure_assertions_passed", "failure_assertions_failed", "failure_assertions_unmeasured", "failure_assertions_total")]
        if any(isinstance(value, bool) or not isinstance(value, int) for value in assertion_counts):
            raise SystemExit(f"failure_assertion_counts_invalid:{pair_id}:{candidate}")
        passed, failed, unmeasured, total = assertion_counts
        if total != 9 or min(passed, failed, unmeasured) < 0 or passed + failed + unmeasured != total:
            raise SystemExit(f"failure_assertion_count_total_mismatch:{pair_id}:{candidate}")
        if manifest.get("failure_assertion_set_sha256") != prereg.get("failure_assertion_set_sha256"):
            raise SystemExit(f"failure_assertion_set_digest_mismatch:{pair_id}:{candidate}")
        expected_assertion_status = "fail" if failed else "unmeasured" if unmeasured else "pass"
        if manifest.get("failure_assertion_status") != expected_assertion_status or len(manifest.get("failure_assertion_results", [])) != total:
            raise SystemExit(f"failure_assertion_status_or_result_count_mismatch:{pair_id}:{candidate}")
        candidate_cgroup_failures=list(cgroup.get("gate_failures") or [])
        postgres_cgroup_failures=list(pg_cgroup.get("gate_failures") or [])
        if cgroup.get("cpu_seconds_per_5000",1e9)>25 and "candidate_cpu_budget_exceeded" not in " ".join(candidate_cgroup_failures):
            candidate_cgroup_failures.append(f"candidate_cpu_budget_exceeded:{cgroup.get('cpu_seconds_per_5000')}")
        if cgroup.get("memory_peak_bytes",1e18)>1073741824 and "candidate_memory_budget_exceeded" not in " ".join(candidate_cgroup_failures):
            candidate_cgroup_failures.append(f"candidate_memory_budget_exceeded:{cgroup.get('memory_peak_bytes')}")
        if cgroup.get("oom_delta") or cgroup.get("oom_kill_delta"):
            candidate_cgroup_failures.append(f"candidate_oom_event:{cgroup.get('oom_delta')}:{cgroup.get('oom_kill_delta')}")
        if pg_cgroup.get("memory_peak_bytes",1e18)>4294967296:
            postgres_cgroup_failures.append(f"postgres_memory_budget_exceeded:{pg_cgroup.get('memory_peak_bytes')}")
        if pg_cgroup.get("oom_delta") or pg_cgroup.get("oom_kill_delta"):
            postgres_cgroup_failures.append(f"postgres_oom_event:{pg_cgroup.get('oom_delta')}:{pg_cgroup.get('oom_kill_delta')}")
        if candidate_cgroup_failures or postgres_cgroup_failures:
            if not ci_rehearsal:
                raise SystemExit(f"candidate_cgroup_gate_failed:{pair_id}:{candidate}")
            candidate_failures.append({
                "pair_id":pair_id,"candidate":candidate,"status":"fail",
                "failure_kind":"cgroup_gate",
                "failures":candidate_cgroup_failures+postgres_cgroup_failures,
            })
        if not ci_rehearsal and manifest.get("latency_ms",{}).get("p99",1e9)>100:
            raise SystemExit(f"p99_gate_failed:{pair_id}:{candidate}")
        candidates[candidate]={
            "run_manifest_sha256":hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "status":manifest.get("status"),
            "failures":manifest.get("failures", []),
            "candidate_cgroup_gate_status":cgroup.get("gate_status","pass"),
            "candidate_cgroup_gate_failures":candidate_cgroup_failures,
            "postgres_cgroup_gate_status":pg_cgroup.get("gate_status","pass"),
            "postgres_cgroup_gate_failures":postgres_cgroup_failures,
            "generator_exit_code":(manifest.get("measured_summary") or {}).get("generator_exit_code"),
            "http_status_counts":(manifest.get("measured_summary") or {}).get("http_status_counts", {}),
            "response_error_code_counts":(manifest.get("measured_summary") or {}).get("response_error_code_counts", {}),
            "raw_trace_sha256":manifest.get("raw_trace_sha256"),
            "dropped":dropped,"dropped_late":dropped_late,"dropped_concurrency":dropped_concurrency,
            "candidate_cgroup_sha256":hashlib.sha256(cgroup_path.read_bytes()).hexdigest(),
            "postgres_cgroup_sha256":hashlib.sha256(pg_cgroup_path.read_bytes()).hexdigest(),
            "p99_ms":manifest["latency_ms"]["p99"],
            "startup_ms":manifest["startup_ms"],
            "failure_assertions_passed":manifest["failure_assertions_passed"],
            "failure_assertions_failed":manifest["failure_assertions_failed"],
            "failure_assertions_unmeasured":manifest["failure_assertions_unmeasured"],
            "failure_assertions_total":manifest["failure_assertions_total"],
            "failure_assertion_set_sha256":manifest["failure_assertion_set_sha256"],
            "failure_assertion_status":manifest["failure_assertion_status"],
            "cpu_seconds_per_5000":cgroup["cpu_seconds_per_5000"],
            "memory_peak_bytes":cgroup["memory_peak_bytes"],
            "postgres_cpu_seconds":pg_cgroup["cpu_seconds"],
            "postgres_io_stat_delta":pg_cgroup["io_stat_delta"],
            "postgres_metrics_delta":manifest.get("postgres_metrics_delta"),
        }
    paired.append({"pair_id":pair_id,"seed":pair["seed"],"candidate_order":pair["candidate_order"],"runs":candidates})
controlled=(os.environ.get("T02_TEST_MODE")!="1" and not ci_rehearsal)
cohort={
    "schema_version":1,"status":"collected","image_ref":sys.argv[3],"source_sha":sys.argv[2],
    "preregistration_sha256":sys.argv[4],"host_probe_sha256":sys.argv[5],
    "host_fingerprint_sha256":sys.argv[6],"token_hmac_key_sha256":prereg.get("token_hmac_key_sha256"),"controlled_host":controlled,
    "pair_count":len(paired),"candidate_run_count":sum(len(item["runs"]) for item in paired),
    "pairs":paired,"candidate_outcome":("failed_non_capacity" if candidate_failures else "passed_non_capacity"),
    "candidate_failures":candidate_failures,
    "measurement_class":("ci_rehearsal_non_capacity" if ci_rehearsal else ("test_mock_non_capacity" if os.environ.get("T02_TEST_MODE")=="1" else "controlled_host_candidate_measurement")),"capacity_evidence_authorized":False,"selection_authorized":False,
    "runtime_selection_authorized":False,"decision":"not_selected","note":"Collection only; D-0016 selection requires separate acceptance and analysis."
}
if cohort["pair_count"]!=10 or cohort["candidate_run_count"]!=20:
    raise SystemExit("incomplete_ten_pair_cohort")
encoded=json.dumps(cohort,indent=2,sort_keys=True).encode()+b"\n"
(root/"cohort_manifest.json").write_bytes(encoded)
(root/"cohort_manifest.sha256").write_text(hashlib.sha256(encoded).hexdigest()+"  cohort_manifest.json\n",encoding="ascii")
PY

CANDIDATE_OUTCOME="$(python3 - "$EVIDENCE_DIR/cohort_manifest.json" <<'PY'
import json, pathlib, sys
print(json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")).get("candidate_outcome", "missing"))
PY
)"
if [[ "$CANDIDATE_OUTCOME" == "failed_non_capacity" ]]; then
  ATTEMPT_STATUS="failed"
  DIAGNOSTIC_CODE="candidate_failed"
  printf 'RECORDED: all ten matched pairs and 20 run manifests collected; candidate workload outcome is failed_non_capacity. Evidence: %s\n' "$EVIDENCE_DIR"
  printf 'No capacity score or D-0016 selection is authorized by this collection step.\n'
  exit 1
fi
ATTEMPT_STATUS="completed"
DIAGNOSTIC_CODE="none"
printf 'PASS: ten matched pairs collected. Evidence: %s\n' "$EVIDENCE_DIR"
printf 'No capacity score or D-0016 selection is authorized by this collection step.\n'
