#!/usr/bin/env bash
# T02 external-host launcher. Run as a standalone Bash process; never source it.
set -Eeuo pipefail
umask 077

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
T02_TEST_MODE="${T02_TEST_MODE:-0}"
PROC_ROOT="${T02_PROC_ROOT:-/proc}"
CGROUP_ROOT="${T02_CGROUP_ROOT:-/sys/fs/cgroup}"
DOCKER_CONFIG_DIR=""
VERIFY_ARCHIVE=""
EXTERNAL_RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
RUN_STARTED_AT_UTC="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

publish_evidence_bundle() {
  local exit_code="$1" archive_path archive_sha256 archive_size asset_id asset_name verified_size verified_sha256
  python3 - "$EVIDENCE_DIR" "$SOURCE_SHA" "$IMAGE_REF" "$EXTERNAL_RUN_ID" "$RUN_STARTED_AT_UTC" "$exit_code" <<'PY' || return 1
import datetime,json,pathlib,sys
root=pathlib.Path(sys.argv[1])
record={
    "schema_version":1,
    "status":"completed" if int(sys.argv[6])==0 else "failed",
    "exit_code":int(sys.argv[6]),
    "external_run_id":sys.argv[4],
    "started_at_utc":sys.argv[5],
    "finished_at_utc":datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00","Z"),
    "source_sha":sys.argv[2],
    "image_ref":sys.argv[3]
}
(root/"external_run_status.json").write_text(json.dumps(record,indent=2,sort_keys=True)+"\n",encoding="utf-8")
PY
  (
    cd "$EVIDENCE_DIR"
    find . -type f ! -name SHA256SUMS ! -name pg-credentials.env ! -name '*.env' -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
  ) || return 1
  asset_name="t02-evidence-$SOURCE_SHA-${HOST_FINGERPRINT_SHA256:0:12}-$EXTERNAL_RUN_ID.tar.gz"
  archive_path="$EVIDENCE_DIR/../$asset_name"
  tar --exclude=pg-credentials.env --exclude=\*.env -czf "$archive_path" -C "$(dirname "$EVIDENCE_DIR")" "$(basename "$EVIDENCE_DIR")" || return 1
  archive_sha256="$(sha256sum "$archive_path" | awk '{print $1}')" || return 1
  archive_size="$(wc -c < "$archive_path" | tr -d '[:space:]')" || return 1
  UPLOAD_RESPONSE="$(mktemp)"
  curl --fail --silent --show-error --retry 5 --retry-delay 2 \
    -X POST -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/vnd.github+json" \
    -H "Content-Type: application/gzip" --data-binary "@$archive_path" \
    "$RELEASE_UPLOAD_URL?name=$asset_name" -o "$UPLOAD_RESPONSE" \
    || { printf 'ERROR: evidence archive upload failed; local archive retained at %s\n' "$archive_path" >&2; return 1; }
  asset_id="$(python3 - "$UPLOAD_RESPONSE" "$asset_name" "$archive_size" <<'PY'
import json,re,sys
asset=json.load(open(sys.argv[1],encoding="utf-8"))
assert asset.get("name")==sys.argv[2] and asset.get("state")=="uploaded"
assert asset.get("size")==int(sys.argv[3]) and re.fullmatch(r"[1-9][0-9]*",str(asset.get("id","")))
print(asset["id"])
PY
)" || { printf 'ERROR: GitHub did not confirm the uploaded asset and byte size; local archive retained at %s\n' "$archive_path" >&2; return 1; }
  VERIFY_ARCHIVE="$(mktemp)"
  curl --location --fail --silent --show-error --retry 3 --retry-delay 2 \
    -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/octet-stream" \
    "https://api.github.com/repos/mojtaba-arvin/agent-native/releases/assets/$asset_id" \
    -o "$VERIFY_ARCHIVE" || { printf 'ERROR: uploaded asset read-back failed; local archive retained at %s\n' "$archive_path" >&2; return 1; }
  verified_size="$(wc -c < "$VERIFY_ARCHIVE" | tr -d '[:space:]')"
  verified_sha256="$(sha256sum "$VERIFY_ARCHIVE" | awk '{print $1}')"
  [[ "$verified_size" == "$archive_size" && "$verified_sha256" == "$archive_sha256" ]] || {
    printf 'ERROR: uploaded evidence asset failed size/SHA-256 verification; local archive retained at %s\n' "$archive_path" >&2
    return 1
  }
  python3 - "$UPLOAD_RESPONSE" "$archive_sha256" "$archive_size" "$EXTERNAL_RUN_ID" <<'PY'
import json,sys
asset=json.load(open(sys.argv[1],encoding="utf-8"))
print(json.dumps({"external_run_id":sys.argv[4],"asset":asset["name"],"size":int(sys.argv[3]),"url":asset.get("browser_download_url"),"archive_sha256":sys.argv[2],"download_verified":True},indent=2))
PY
  rm -f "$archive_path" "$VERIFY_ARCHIVE"
  VERIFY_ARCHIVE=""
  printf 'PASS: external evidence bundle uploaded and independently downloaded/verified. SHA-256: %s\n' "$archive_sha256"
}

cleanup() {
  local status=$?
  if [[ -n "$ACTIVE_CONTAINER" ]]; then
    if ! docker logs "$ACTIVE_CONTAINER" > "$EVIDENCE_DIR/$ACTIVE_CONTAINER.log" 2>&1; then
      printf 'WARNING: could not collect logs for %s\n' "$ACTIVE_CONTAINER" >&2
    fi
    if ! docker stop --time 10 "$ACTIVE_CONTAINER" >/dev/null 2>&1; then
      printf 'WARNING: could not stop %s during cleanup\n' "$ACTIVE_CONTAINER" >&2
    fi
    if ! docker rm "$ACTIVE_CONTAINER" >/dev/null 2>&1; then
      printf 'WARNING: could not remove %s during cleanup\n' "$ACTIVE_CONTAINER" >&2
    fi
    ACTIVE_CONTAINER=""
  fi
  if [[ "$LOGIN_DONE" == "1" ]] && ! docker logout ghcr.io >/dev/null 2>&1; then
    printf 'WARNING: Docker registry logout did not complete\n' >&2
  fi
  [[ -z "$RELEASE_META" ]] || rm -f "$RELEASE_META"
  [[ -z "$IMAGE_LOCK_META" ]] || rm -f "$IMAGE_LOCK_META"
  [[ -z "$UPLOAD_RESPONSE" ]] || rm -f "$UPLOAD_RESPONSE"
  [[ -z "$VERIFY_ARCHIVE" ]] || rm -f "$VERIFY_ARCHIVE"
  [[ -z "$DOCKER_CONFIG_DIR" ]] || rm -rf "$DOCKER_CONFIG_DIR"
  unset DOCKER_CONFIG GHCR_TOKEN GH_TOKEN AGENT_NATIVE_E002_POSTGRES_DSN
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 2; }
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
DOCKER_CONFIG_DIR="$(mktemp -d)"
chmod 700 "$DOCKER_CONFIG_DIR"
export DOCKER_CONFIG="$DOCKER_CONFIG_DIR"
docker info >/dev/null 2>&1 || fail "Docker daemon is not reachable"
[[ -n "${T02_RUST_DSN:-}" && -n "${T02_GO_DSN:-}" ]] || fail "set T02_RUST_DSN and T02_GO_DSN to two separately provisioned PostgreSQL instances"
[[ -n "${T02_PREREGISTRATION:-}" && -f "$T02_PREREGISTRATION" ]] || fail "T02_PREREGISTRATION must point to a frozen preregistration JSON"
[[ -n "${T02_HOST_PROBE_DIR:-}" && -f "$T02_HOST_PROBE_DIR/host-probe/host-probe.json" ]] || fail "T02_HOST_PROBE_DIR must point to a successful host preflight evidence directory"
[[ "$T02_RUST_DSN" != "$T02_GO_DSN" ]] || fail "Rust and Go must use distinct PostgreSQL DSNs"
if ss -ltn | grep -Eq ":8080$"; then fail "candidate port 8080 is already in use"; fi
mkdir -p "$EVIDENCE_DIR"
EVIDENCE_DIR="$(cd "$EVIDENCE_DIR" && pwd)"
chmod 700 "$EVIDENCE_DIR"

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
mkdir -p "$EVIDENCE_DIR/host-preflight"
cp "$HOST_PROBE_JSON" "$EVIDENCE_DIR/host-preflight/host-probe.json"
cp "$T02_HOST_PROBE_DIR/host-fingerprint.txt" "$EVIDENCE_DIR/host-preflight/"
cp "$T02_HOST_PROBE_DIR/host-fingerprint.sha256" "$EVIDENCE_DIR/host-preflight/"
cp "$T02_HOST_PROBE_DIR/image-source.json" "$EVIDENCE_DIR/host-preflight/"
cp "$T02_HOST_PROBE_DIR"/cgroup-*.txt "$EVIDENCE_DIR/host-preflight/"
cp "$T02_HOST_PROBE_DIR/postgres-storage-profile.txt" "$EVIDENCE_DIR/host-preflight/"
cp -a "$T02_HOST_PROBE_DIR/host-probe" "$EVIDENCE_DIR/host-preflight/"
cp "$T02_PREREGISTRATION" "$EVIDENCE_DIR/preregistration.json"
PG_RUST_CONTAINER="$(awk -F= '$1=="postgres_rust_container" {print $2}' "$T02_HOST_PROBE_DIR/host-fingerprint.txt")"
PG_GO_CONTAINER="$(awk -F= '$1=="postgres_go_container" {print $2}' "$T02_HOST_PROBE_DIR/host-fingerprint.txt")"
[[ -n "$PG_RUST_CONTAINER" && -n "$PG_GO_CONTAINER" && "$PG_RUST_CONTAINER" != "$PG_GO_CONTAINER" ]] || fail "PostgreSQL container names missing from host fingerprint"
for pg_container in "$PG_RUST_CONTAINER" "$PG_GO_CONTAINER"; do
  [[ "$(docker inspect --format '{{.State.Running}}' "$pg_container")" == "true" ]] || fail "PostgreSQL container is not running: $pg_container"
  [[ "$(docker inspect --format '{{.Config.Image}}' "$pg_container")" == "$IMAGE_REF" ]] || fail "PostgreSQL container image digest mismatch: $pg_container"
done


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
  local name="t02-$pair_id-$candidate" ready=0 cgroup_dir cpu_before oom_before oom_kill_before pg_cgroup_dir pg_cpu_before
  local warm_dir="$EVIDENCE_DIR/$pair_id/$candidate-warmup"
  local measured_dir="$EVIDENCE_DIR/$pair_id/$candidate"
  mkdir -p "$EVIDENCE_DIR/$pair_id"
  printf '\n=== T02 %s candidate / %s: source %s ===\n' "$pair_id" "$candidate" "$SOURCE_SHA"
  AGENT_NATIVE_E002_POSTGRES_DSN="$dsn" docker run --detach --name "$name" --network host --user 65532:65532 --read-only --cap-drop=ALL --security-opt no-new-privileges --pids-limit=256 \
    --cpus=1 --memory=1g --memory-swap=1g --tmpfs /tmp:rw,noexec,nosuid,size=64m --tmpfs /var/lib/postgresql/data:rw,size=64m \
    --env AGENT_NATIVE_E002_POSTGRES_DSN --env "AGENT_NATIVE_E002_POSTGRES_SCHEMA=$schema" \
    --env "AGENT_NATIVE_TOKEN_HMAC_KEY_HEX=$KEY_HEX" --env AGENT_NATIVE_BIND_ADDR=127.0.0.1:8080 \
    --entrypoint "$binary" "$IMAGE_REF" >/dev/null
  ACTIVE_CONTAINER="$name"
  for _ in $(seq 1 120); do
    if ! docker inspect --format '{{.State.Running}}' "$name" 2>/dev/null | grep -q true; then break; fi
    if curl --silent --max-time 2 --fail http://127.0.0.1:8080/health >/dev/null; then ready=1; break; fi
    sleep 1
  done
  [[ "$ready" == "1" ]] || fail "$candidate candidate did not become healthy; inspect $EVIDENCE_DIR/$pair_id/$name.log"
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
    --tmpfs /tmp:rw,noexec,nosuid,size=128m --tmpfs /var/lib/postgresql/data:rw,size=64m --env PYTHONDONTWRITEBYTECODE=1 \
    --volume "$EVIDENCE_DIR:/evidence" --volume "$T02_PREREGISTRATION:/preregistration.json:ro" --volume "$HOST_PROBE_JSON:/host-probe.json:ro" \
    --entrypoint python3 "$IMAGE_REF" /opt/t02/experiments/e002/t02/runner.py \
    --candidate "$candidate" --pair-id "$pair_id" --binary /opt/t02/bin/t02-openloop \
    --source-sha "$SOURCE_SHA" --base-url http://127.0.0.1:8080 \
    --output-dir "/evidence/$pair_id/$candidate-warmup" --schema "$schema" --seed "$seed" --phase warmup \
    --preregistration /preregistration.json --host-probe /host-probe.json --image-ref "$IMAGE_REF"
  cpu_before="$(awk '$1=="usage_usec" {print $2}' "$cgroup_dir/cpu.stat")"
  pg_cpu_before="$(awk '$1=="usage_usec" {print $2}' "$pg_cgroup_dir/cpu.stat")"
  printf '%s\n' "$pg_cpu_before" > "$EVIDENCE_DIR/$pair_id/.pg-$candidate-cpu-before"
  cp "$pg_cgroup_dir/io.stat" "$EVIDENCE_DIR/$pair_id/.pg-$candidate-io-before"
  AGENT_NATIVE_E002_POSTGRES_DSN="$dsn" docker run --rm --network host --user "$(id -u):$(id -g)" --read-only --cap-drop=ALL --security-opt no-new-privileges --pids-limit=256 --cpus=2 --memory=2g --memory-swap=2g \
    --tmpfs /tmp:rw,noexec,nosuid,size=128m --tmpfs /var/lib/postgresql/data:rw,size=64m --env PYTHONDONTWRITEBYTECODE=1 \
    --volume "$EVIDENCE_DIR:/evidence" --volume "$T02_PREREGISTRATION:/preregistration.json:ro" --volume "$HOST_PROBE_JSON:/host-probe.json:ro" \
    --entrypoint python3 "$IMAGE_REF" /opt/t02/experiments/e002/t02/runner.py \
    --candidate "$candidate" --pair-id "$pair_id" --binary /opt/t02/bin/t02-openloop \
    --source-sha "$SOURCE_SHA" --base-url http://127.0.0.1:8080 \
    --output-dir "/evidence/$pair_id/$candidate" --schema "$schema" --seed "$seed" --phase measured \
    --warmup-manifest "/evidence/$pair_id/$candidate-warmup/phase_manifest.json" \
    --preregistration /preregistration.json --host-probe /host-probe.json --image-ref "$IMAGE_REF"
  docker logs "$name" > "$EVIDENCE_DIR/$pair_id/$name.log" 2>&1
  python3 - "$cgroup_dir" "$cpu_before" "$oom_before" "$oom_kill_before" "$measured_dir/candidate_cgroup.json" <<'PY'
import json, pathlib, sys
root=pathlib.Path(sys.argv[1])
cpu_before=int(sys.argv[2]); oom_before=int(sys.argv[3] or 0); oom_kill_before=int(sys.argv[4] or 0)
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
if usage_delta/1_000_000>25.0:
    raise SystemExit(f"candidate_cpu_budget_exceeded:{usage_delta/1_000_000:.6f}")
if memory_peak>1073741824:
    raise SystemExit(f"candidate_memory_budget_exceeded:{memory_peak}")
if oom_delta or oom_kill_delta:
    raise SystemExit(f"candidate_oom_event:{oom_delta}:{oom_kill_delta}")
report={"cpu_max":cpu_max,"memory_max":memory_max,"memory_swap_max":swap_max,
        "cpu_usage_usec_delta":usage_delta,"cpu_seconds_per_5000":usage_delta/1_000_000,
        "cpu_stat_after":cpu_after,"memory_peak_bytes":memory_peak,
        "memory_events_after":events,"oom_delta":oom_delta,"oom_kill_delta":oom_kill_delta}
pathlib.Path(sys.argv[5]).write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
PY
  python3 - "$pg_cgroup_dir" "$EVIDENCE_DIR/$pair_id/.pg-$candidate-cpu-before" "$EVIDENCE_DIR/$pair_id/.pg-$candidate-io-before" "$EVIDENCE_DIR/$pair_id/.pg-$candidate-memory-events-before" "$measured_dir/postgres_cgroup.json" <<'PY'
import json, pathlib, sys
root=pathlib.Path(sys.argv[1])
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
if memory_peak>4294967296 or oom_delta or oom_kill_delta:
    raise SystemExit("postgres_memory_or_oom_gate_failed")
report={"cpu_max":cpu_max,"memory_max":memory_max,"memory_swap_max":swap_max,
        "cpu_usage_usec_delta":usage_delta,"cpu_seconds":usage_delta/1_000_000,
        "cpu_stat_after":cpu_after,"io_stat_delta":io_delta,"memory_peak_bytes":memory_peak,
        "memory_events_after":events_after,"oom_delta":oom_delta,"oom_kill_delta":oom_kill_delta}
pathlib.Path(sys.argv[5]).write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
PY
  python3 - "$measured_dir/run_manifest.json" "$measured_dir/candidate_cgroup.json" "$HOST_PROBE_SHA256" "$HOST_FINGERPRINT_SHA256" "$PREREG_SHA256" "$IMAGE_REF" <<'PY'
import hashlib, json, os, pathlib, sys
manifest_path=pathlib.Path(sys.argv[1]); cgroup_path=pathlib.Path(sys.argv[2])
manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
cgroup=json.loads(cgroup_path.read_text(encoding="utf-8"))
manifest["candidate_cgroup"]=cgroup
postgres_cgroup_path=manifest_path.parent/"postgres_cgroup.json"
postgres_cgroup=json.loads(postgres_cgroup_path.read_text(encoding="utf-8"))
manifest["postgres_cgroup"]=postgres_cgroup
manifest["postgres_cgroup_sha256"]=hashlib.sha256(postgres_cgroup_path.read_bytes()).hexdigest()
manifest["candidate_cgroup_sha256"]=hashlib.sha256(cgroup_path.read_bytes()).hexdigest()
manifest["controlled_host"]=(os.environ.get("T02_TEST_MODE") != "1")
manifest["capacity_evidence_authorized"]=False
manifest["host_probe_sha256"]=sys.argv[3]
manifest["host_fingerprint_sha256"]=sys.argv[4]
manifest["token_hmac_key_sha256"]=os.environ.get("TOKEN_KEY_SHA256", "")
manifest["preregistration_sha256"]=sys.argv[5]
manifest["image_ref"]=sys.argv[6]
encoded=json.dumps(manifest,indent=2,sort_keys=True).encode()+b"\n"
manifest_path.write_bytes(encoded)
(manifest_path.parent/"run_manifest.sha256").write_text(hashlib.sha256(encoded).hexdigest()+"  run_manifest.json\n",encoding="ascii")
PY
  docker stop --time 10 "$name" >/dev/null
  docker rm "$name" >/dev/null
  ACTIVE_CONTAINER=""
  printf 'PASS: %s %s warmup, measured workload and candidate cgroup evidence completed\n' "$pair_id" "$candidate"
}
while read -r pair_id seed first_candidate second_candidate; do
  for candidate in "$first_candidate" "$second_candidate"; do
    case "$candidate" in
      rust) run_candidate rust "$T02_RUST_DSN" e002_t02_rust /opt/t02/bin/agent-native-e002-rust "$pair_id" "$seed" "$PG_RUST_CONTAINER" ;;
      go) run_candidate go "$T02_GO_DSN" e002_t02_go /opt/t02/bin/agent-native-e002-go "$pair_id" "$seed" "$PG_GO_CONTAINER" ;;
      *) fail "invalid candidate in preregistration pair: $candidate" ;;
    esac
  done
done < "$EVIDENCE_DIR/pairs.tsv"

python3 - "$EVIDENCE_DIR" "$SOURCE_SHA" "$IMAGE_REF" "$PREREG_SHA256" "$HOST_PROBE_SHA256" "$HOST_FINGERPRINT_SHA256" "$EXTERNAL_RUN_ID" "$RUN_STARTED_AT_UTC" <<'PY'
import hashlib, json, os, pathlib, sys
root=pathlib.Path(sys.argv[1])
prereg=json.loads((root/"preregistration.json").read_text(encoding="utf-8"))
paired=[]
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
        if manifest.get("status")!="pass" or manifest.get("pair_id")!=pair_id or manifest.get("candidate")!=candidate:
            raise SystemExit(f"invalid_run_manifest:{pair_id}:{candidate}")
        if cgroup.get("cpu_seconds_per_5000",1e9)>25 or cgroup.get("memory_peak_bytes",1e18)>1073741824 or cgroup.get("oom_delta") or cgroup.get("oom_kill_delta"):
            raise SystemExit(f"candidate_cgroup_gate_failed:{pair_id}:{candidate}")
        if pg_cgroup.get("memory_peak_bytes",1e18)>4294967296 or pg_cgroup.get("oom_delta") or pg_cgroup.get("oom_kill_delta"):
            raise SystemExit(f"postgres_cgroup_gate_failed:{pair_id}:{candidate}")
        if manifest.get("latency_ms",{}).get("p99",1e9)>100:
            raise SystemExit(f"p99_gate_failed:{pair_id}:{candidate}")
        candidates[candidate]={
            "run_manifest_sha256":hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "raw_trace_sha256":manifest.get("raw_trace_sha256"),
            "candidate_cgroup_sha256":hashlib.sha256(cgroup_path.read_bytes()).hexdigest(),
            "postgres_cgroup_sha256":hashlib.sha256(pg_cgroup_path.read_bytes()).hexdigest(),
            "p99_ms":manifest["latency_ms"]["p99"],
            "cpu_seconds_per_5000":cgroup["cpu_seconds_per_5000"],
            "memory_peak_bytes":cgroup["memory_peak_bytes"],
            "postgres_cpu_seconds":pg_cgroup["cpu_seconds"],
            "postgres_io_stat_delta":pg_cgroup["io_stat_delta"],
            "postgres_metrics_delta":manifest.get("postgres_metrics_delta"),
        }
    paired.append({"pair_id":pair_id,"seed":pair["seed"],"candidate_order":pair["candidate_order"],"runs":candidates})
controlled=(os.environ.get("T02_TEST_MODE")!="1")
cohort={
    "schema_version":1,"status":"collected","external_run_id":sys.argv[7],"started_at_utc":sys.argv[8],
    "collected_at_utc":__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat().replace("+00:00","Z"),
    "image_ref":sys.argv[3],"source_sha":sys.argv[2],
    "preregistration_sha256":sys.argv[4],"host_probe_sha256":sys.argv[5],
    "host_fingerprint_sha256":sys.argv[6],"token_hmac_key_sha256":prereg.get("token_hmac_key_sha256"),"controlled_host":controlled,
    "pair_count":len(paired),"candidate_run_count":sum(len(item["runs"]) for item in paired),
    "pairs":paired,"capacity_evidence_authorized":False,"selection_authorized":False,
    "decision":"not_selected","note":"Collection only; D-0016 selection requires separate acceptance and analysis."
}
if cohort["pair_count"]!=10 or cohort["candidate_run_count"]!=20:
    raise SystemExit("incomplete_ten_pair_cohort")
encoded=json.dumps(cohort,indent=2,sort_keys=True).encode()+b"\n"
(root/"cohort_manifest.json").write_bytes(encoded)
(root/"cohort_manifest.sha256").write_text(hashlib.sha256(encoded).hexdigest()+"  cohort_manifest.json\n",encoding="ascii")
PY

(
  cd "$EVIDENCE_DIR"
  find . -type f ! -name SHA256SUMS ! -name pg-credentials.env ! -name '*.env' -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
)
if [[ "$T02_TEST_MODE" != "1" ]]; then
  ASSET_NAME="t02-evidence-$SOURCE_SHA-${HOST_FINGERPRINT_SHA256:0:12}-$EXTERNAL_RUN_ID.tar.gz"
  ARCHIVE_PATH="$EVIDENCE_DIR/../$ASSET_NAME"
  tar --exclude=pg-credentials.env --exclude=\*.env -czf "$ARCHIVE_PATH" -C "$(dirname "$EVIDENCE_DIR")" "$(basename "$EVIDENCE_DIR")"
  ARCHIVE_SHA256="$(sha256sum "$ARCHIVE_PATH" | awk '{print $1}')"
  ARCHIVE_SIZE="$(wc -c < "$ARCHIVE_PATH" | tr -d '[:space:]')"
  UPLOAD_RESPONSE="$(mktemp)"
  curl --fail --silent --show-error --retry 5 --retry-delay 2 \
    -X POST -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/vnd.github+json" \
    -H "Content-Type: application/gzip" --data-binary "@$ARCHIVE_PATH" \
    "$RELEASE_UPLOAD_URL?name=$ASSET_NAME" -o "$UPLOAD_RESPONSE" \
    || fail "evidence archive upload failed; local archive retained at $ARCHIVE_PATH"
  ASSET_ID="$(python3 - "$UPLOAD_RESPONSE" "$ASSET_NAME" "$ARCHIVE_SIZE" <<'PY'
import json,re,sys
asset=json.load(open(sys.argv[1],encoding="utf-8"))
assert asset.get("name")==sys.argv[2] and asset.get("state")=="uploaded"
assert asset.get("size")==int(sys.argv[3]) and re.fullmatch(r"[1-9][0-9]*",str(asset.get("id","")))
print(asset["id"])
PY
)" || fail "GitHub did not confirm the exact uploaded evidence asset and byte size"
  VERIFY_ARCHIVE="$(mktemp)"
  curl --location --fail --silent --show-error --retry 3 --retry-delay 2 \
    -H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/octet-stream" \
    "https://api.github.com/repos/mojtaba-arvin/agent-native/releases/assets/$ASSET_ID" \
    -o "$VERIFY_ARCHIVE" || fail "uploaded evidence asset could not be retrieved for verification"
  VERIFIED_SIZE="$(wc -c < "$VERIFY_ARCHIVE" | tr -d '[:space:]')"
  VERIFIED_SHA256="$(sha256sum "$VERIFY_ARCHIVE" | awk '{print $1}')"
  [[ "$VERIFIED_SIZE" == "$ARCHIVE_SIZE" && "$VERIFIED_SHA256" == "$ARCHIVE_SHA256" ]] || fail "uploaded evidence asset size or SHA-256 does not match the local archive"
  python3 - "$UPLOAD_RESPONSE" "$ARCHIVE_SHA256" "$ARCHIVE_SIZE" "$EXTERNAL_RUN_ID" <<'PY'
import json,sys
asset=json.load(open(sys.argv[1],encoding="utf-8"))
print(json.dumps({"external_run_id":sys.argv[4],"asset":asset["name"],"size":int(sys.argv[3]),"url":asset.get("browser_download_url"),"archive_sha256":sys.argv[2],"download_verified":True},indent=2))
PY
  rm -f "$ARCHIVE_PATH" "$VERIFY_ARCHIVE"
  VERIFY_ARCHIVE=""
  printf 'PASS: unique evidence archive uploaded and independently downloaded/verified from the T02 image release. SHA-256: %s\n' "$ARCHIVE_SHA256"
fi
printf 'PASS: ten matched pairs collected. Evidence: %s\n' "$EVIDENCE_DIR"
printf 'No capacity score or D-0016 selection is authorized by this collection step.\n'
