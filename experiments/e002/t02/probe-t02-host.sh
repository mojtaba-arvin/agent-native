#!/usr/bin/env bash
# T02 host preflight only. It provisions two equivalent PostgreSQL containers,
# verifies candidate cgroup limits, and calibrates the Go generator against a stub.
# It does NOT send the measured workload to either candidate.
set -Eeuo pipefail
umask 077
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

IMAGE_REF="${1:-}"
EVIDENCE_DIR="${T02_EVIDENCE_DIR:-$PWD/t02-host-probe-$(date -u +%Y%m%dT%H%M%SZ)}"
ACTIVE_CANDIDATE=""
LOGIN_DONE=0
PG_PASSWORD=""
SUFFIX="$(date -u +%Y%m%dT%H%M%SZ)-$$"
PG_RUST="t02-pg-rust-$SUFFIX"
PG_GO="t02-pg-go-$SUFFIX"
VOL_RUST="t02-pg-rust-$SUFFIX"
VOL_GO="t02-pg-go-$SUFFIX"
KEY_HEX="000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
CURRENT_STAGE="initialization"
TOKEN_KEY_SHA256="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(bytes.fromhex(sys.argv[1])).hexdigest())' "$KEY_HEX")"

cleanup() {
  local status="${1:-$?}" failed_command="${2:-unknown}"
  if [[ "$status" -ne 0 && -n "$EVIDENCE_DIR" && -d "$EVIDENCE_DIR" ]]; then
    printf 'stage=%s\nexit_status=%s\ncommand_template=%s\n' "$CURRENT_STAGE" "$status" "$failed_command" | sed -E 's/(password|token|dsn|secret)([^= ]*)?=([^ ]+)/\1\2=[REDACTED]/Ig' > "$EVIDENCE_DIR/failure-diagnostic.txt"
    chmod 600 "$EVIDENCE_DIR/failure-diagnostic.txt"
  fi
  if [[ -n "$ACTIVE_CANDIDATE" ]]; then
    if ! docker stop --time 10 "$ACTIVE_CANDIDATE" >/dev/null 2>&1; then
      printf 'WARNING: could not stop candidate probe container %s\n' "$ACTIVE_CANDIDATE" >&2
    fi
    if ! docker rm "$ACTIVE_CANDIDATE" >/dev/null 2>&1; then
      printf 'WARNING: could not remove candidate probe container %s\n' "$ACTIVE_CANDIDATE" >&2
    fi
    ACTIVE_CANDIDATE=""
  fi
  if [[ "$status" -ne 0 ]]; then
    for name in "$PG_RUST" "$PG_GO"; do
      if docker inspect "$name" >/dev/null 2>&1; then
        docker stop --time 10 "$name" >/dev/null 2>&1 || true
        docker rm "$name" >/dev/null 2>&1 || true
      fi
    done
    docker volume rm "$VOL_RUST" "$VOL_GO" >/dev/null 2>&1 || true
    if [[ -n "$EVIDENCE_DIR" ]]; then rm -f "$EVIDENCE_DIR/pg-credentials.env"; fi
  fi
  if [[ "$LOGIN_DONE" == "1" ]] && ! docker logout ghcr.io >/dev/null 2>&1; then
    printf 'WARNING: Docker registry logout did not complete\n' >&2
  fi
  unset GHCR_TOKEN POSTGRES_PASSWORD PG_PASSWORD RUST_DSN GO_DSN T02_RUST_DSN T02_GO_DSN
  exit "$status"
}
trap 'status=$?; failed_command=$BASH_COMMAND; cleanup "$status" "$failed_command"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 2; }
[[ "$#" -eq 1 ]] || fail "usage: probe-t02-host.sh ghcr.io/mojtaba-arvin/agent-native-t02@sha256:<64 hex>"
[[ "$IMAGE_REF" =~ ^ghcr\.io/mojtaba-arvin/agent-native-t02@sha256:[0-9a-f]{64}$ ]] || fail "immutable GHCR image digest required"
[[ "$(uname -s)" == "Linux" && "$(uname -m)" == "x86_64" ]] || fail "Linux amd64 required"
[[ -r /sys/fs/cgroup/cgroup.controllers ]] || fail "unified cgroup v2 required"
for utility in docker curl python3 awk readlink df lscpu free sha256sum find sort xargs getconf grep seq ss; do
  command -v "$utility" >/dev/null 2>&1 || fail "required host utility missing: $utility"
done
docker info >/dev/null 2>&1 || fail "Docker daemon is not reachable"
[[ "$(docker info --format '{{.CgroupVersion}}')" == "2" ]] || fail "Docker daemon must use cgroup v2"
HOST_CPUS="$(getconf _NPROCESSORS_ONLN)"
HOST_MEM_BYTES="$(awk '/MemTotal:/ {print $2 * 1024}' /proc/meminfo)"
HOST_AVAILABLE_BYTES="$(awk '/MemAvailable:/ {print $2 * 1024}' /proc/meminfo)"
DOCKER_ROOT="$(docker info --format '{{.DockerRootDir}}')"
FREE_DISK_KB="$(df -Pk "$DOCKER_ROOT" | awk 'NR==2 {print $4}')"
MIN_HOST_CPUS=8
MIN_HOST_MEM_BYTES=15032385536
MIN_HOST_AVAILABLE_BYTES=8589934592
MIN_DOCKER_DISK_KB=10485760
if [[ "${T02_CI_REHEARSAL:-0}" == "1" ]]; then
  MIN_HOST_CPUS=4
  MIN_HOST_MEM_BYTES=12884901888
  MIN_HOST_AVAILABLE_BYTES=4294967296
fi
(( HOST_CPUS >= MIN_HOST_CPUS )) || fail "at least $MIN_HOST_CPUS logical CPUs required; found $HOST_CPUS"
(( HOST_MEM_BYTES >= MIN_HOST_MEM_BYTES )) || fail "insufficient RAM for this T02 execution profile"
(( HOST_AVAILABLE_BYTES >= MIN_HOST_AVAILABLE_BYTES )) || fail "insufficient currently available RAM for this T02 execution profile"
(( FREE_DISK_KB >= MIN_DOCKER_DISK_KB )) || fail "at least 10 GiB free Docker storage required"
if ss -ltn | grep -Eq ":(18080|18081)$"; then fail "one of the temporary T02 candidate-probe ports is already in use"; fi

mkdir -p "$EVIDENCE_DIR"
EVIDENCE_DIR="$(cd "$EVIDENCE_DIR" && pwd)"
chmod 700 "$EVIDENCE_DIR"
chmod 700 "$EVIDENCE_DIR"
printf 'PG_RUST=%q\nPG_GO=%q\nVOL_RUST=%q\nVOL_GO=%q\n' "$PG_RUST" "$PG_GO" "$VOL_RUST" "$VOL_GO" > "$EVIDENCE_DIR/postgres-containers.env"
chmod 600 "$EVIDENCE_DIR/postgres-containers.env"
FREE_EVIDENCE_DISK_KB="$(df -Pk "$EVIDENCE_DIR" | awk 'NR==2 {print $4}')"
(( FREE_EVIDENCE_DISK_KB >= 1048576 )) || fail "at least 1 GiB free in evidence filesystem required"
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
[[ "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$IMAGE_REF")" == "linux/amd64" ]] || fail "image platform mismatch"
SOURCE_SHA="$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$IMAGE_REF")"
[[ "$SOURCE_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "image source SHA label missing"
docker run --rm --entrypoint cat "$IMAGE_REF" /opt/t02/source.json > "$EVIDENCE_DIR/image-source.json"
docker run --rm "$IMAGE_REF" prepare-preregistration --help | grep -q -- "--bootstrap-seed" || fail "T02 image predates schema-v2 preregistration support"
IMAGE_FAILURE_ASSERTION_SHA="$(docker run --rm --entrypoint python3 "$IMAGE_REF" -c 'import sys; from pathlib import Path; sys.path.insert(0, "/opt/t02/experiments/e002/t02"); from failure_assertions import SUITE_EXECUTOR_READY, load_registry; assert SUITE_EXECUTOR_READY, "D-0015 failure suite executor is not ready"; _, digest = load_registry(Path("/opt/t02/experiments/e002/t02/failure-assertions.json")); print(digest)')"
LOCAL_FAILURE_ASSERTION_SHA="$(sha256sum "$SCRIPT_DIR/failure-assertions.json" | awk '{print $1}')"
[[ "$IMAGE_FAILURE_ASSERTION_SHA" == "$LOCAL_FAILURE_ASSERTION_SHA" ]] || fail "T02 image failure-assertion registry differs from the checked-out source"

PG_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
docker volume create "$VOL_RUST" >/dev/null
docker volume create "$VOL_GO" >/dev/null
start_postgres() {
  local name="$1" volume="$2" port="$3"
  POSTGRES_PASSWORD="$PG_PASSWORD" POSTGRES_USER=postgres POSTGRES_DB=agent_native \
  POSTGRES_INITDB_ARGS="--data-checksums" PGDATA=/var/lib/postgresql/data/pgdata PGPORT="$port" \
  docker run --detach --name "$name" --network bridge --publish "127.0.0.1::$port" --cpus=2 --memory=4g --memory-swap=4g \
    --volume "$volume:/var/lib/postgresql/data" \
    --env POSTGRES_PASSWORD --env POSTGRES_USER --env POSTGRES_DB --env POSTGRES_INITDB_ARGS --env PGDATA --env PGPORT \
    --entrypoint /opt/t02/bin/t02-entrypoint "$IMAGE_REF" postgres \
    -c "port=$port" -c listen_addresses=0.0.0.0 -c fsync=on -c synchronous_commit=on \
    -c wal_level=replica -c max_connections=100 -c shared_buffers=512MB -c work_mem=4MB \
    -c max_wal_size=1GB -c checkpoint_timeout=5min -c full_page_writes=on -c track_io_timing=on \
    -c effective_cache_size=2GB -c random_page_cost=4 -c effective_io_concurrency=1 >/dev/null
}
host_port_for() {
  local name="$1" container_port="$2" binding
  binding="$(docker port "$name" "$container_port/tcp")"
  [[ "$binding" =~ ^127\.0\.0\.1:([1-9][0-9]{0,4})$ ]] || fail "$name must publish $container_port/tcp on one IPv4 loopback host port; got: $binding"
  local port="${BASH_REMATCH[1]}"
  (( port <= 65535 )) || fail "$name published an invalid host port"
  printf '%s' "$port"
}
start_postgres "$PG_RUST" "$VOL_RUST" 5433
start_postgres "$PG_GO" "$VOL_GO" 5434
RUST_HOST_PORT="$(host_port_for "$PG_RUST" 5433)"
GO_HOST_PORT="$(host_port_for "$PG_GO" 5434)"
[[ "$RUST_HOST_PORT" != "$GO_HOST_PORT" ]] || fail "Rust and Go PostgreSQL host ports must be distinct"
RUST_DSN="postgresql://postgres:$PG_PASSWORD@127.0.0.1:$RUST_HOST_PORT/agent_native?sslmode=disable"
GO_DSN="postgresql://postgres:$PG_PASSWORD@127.0.0.1:$GO_HOST_PORT/agent_native?sslmode=disable"
printf 'export T02_RUST_DSN=%q\nexport T02_GO_DSN=%q\n' "$RUST_DSN" "$GO_DSN" > "$EVIDENCE_DIR/pg-credentials.env"
chmod 600 "$EVIDENCE_DIR/pg-credentials.env"

wait_postgres() {
  local name="$1" port="$2" ready=0
  for _ in $(seq 1 120); do
    if docker exec "$name" pg_isready -h 127.0.0.1 -p "$port" -U postgres -d agent_native >/dev/null 2>&1; then ready=1; break; fi
    sleep 1
  done
  [[ "$ready" == "1" ]] || fail "PostgreSQL container $name did not become ready"
}
wait_postgres "$PG_RUST" 5433
wait_postgres "$PG_GO" 5434
verify_postgres_identity() {
  local name="$1" port="$2" expected actual
  expected="$(docker exec --user postgres "$name" pg_controldata /var/lib/postgresql/data/pgdata | awk -F: '/Database system identifier/ {gsub(/[[:space:]]/, "", $2); print $2}')"
  actual="$(docker exec "$name" psql -h 127.0.0.1 -p "$port" -U postgres -d agent_native -Atqc 'SELECT system_identifier FROM pg_control_system()')"
  [[ "$expected" =~ ^[0-9]+$ && "$actual" == "$expected" ]] || fail "$name readiness resolved to a different PostgreSQL cluster; refusing to accept host-port aliasing"
}
verify_postgres_identity "$PG_RUST" 5433
verify_postgres_identity "$PG_GO" 5434
for name in "$PG_RUST" "$PG_GO"; do
  checksum_version="$(docker exec "$name" pg_controldata /var/lib/postgresql/data/pgdata | awk -F: '/Data page checksum version/ {gsub(/[[:space:]]/, "", $2); print $2}')"
  [[ "$checksum_version" == "1" ]] || fail "$name data checksums are not enabled"
  printf '%s data_page_checksum_version=%s\n' "$name" "$checksum_version" >> "$EVIDENCE_DIR/postgres-storage-profile.txt"
done

cgroup_dir_for_container() {
  local name="$1" pid rel dir
  pid="$(docker inspect --format '{{.State.Pid}}' "$name")"
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || fail "invalid host PID for $name"
  rel="$(awk -F: '$1=="0" {print $3}' "/proc/$pid/cgroup")"
  [[ "$rel" == /* && "$rel" != *"/../"* && "$rel" != */.. ]] || fail "unsafe cgroup path for $name"
  dir="$(readlink -f "/sys/fs/cgroup$rel")"
  [[ "$dir" == /sys/fs/cgroup/* && -d "$dir" ]] || fail "cannot resolve cgroup for $name"
  printf '%s' "$dir"
}
capture_cgroup() {
  local name="$1" expected_cpu="$2" expected_mem="$3" outfile="$4" dir cpu mem swap oom oomkill
  dir="$(cgroup_dir_for_container "$name")"
  cpu="$(cat "$dir/cpu.max")"
  mem="$(cat "$dir/memory.max")"
  swap="$(cat "$dir/memory.swap.max")"
  [[ -r "$dir/memory.peak" ]] || fail "memory.peak unavailable for $name"
  [[ -r "$dir/io.stat" ]] || fail "io.stat unavailable for $name"
  [[ "$cpu" == "$expected_cpu" ]] || fail "$name cpu.max mismatch: $cpu"
  [[ "$mem" == "$expected_mem" ]] || fail "$name memory.max mismatch: $mem"
  [[ "$swap" == "0" ]] || fail "$name memory.swap.max must be 0, found $swap"
  oom="$(awk '$1=="oom" {print $2}' "$dir/memory.events")"
  oomkill="$(awk '$1=="oom_kill" {print $2}' "$dir/memory.events")"
  [[ "${oom:-0}" == "0" && "${oomkill:-0}" == "0" ]] || fail "$name has OOM events"
  {
    printf 'container=%s\ncgroup=%s\ncpu.max=%s\nmemory.max=%s\nmemory.swap.max=%s\nmemory.peak=%s\n' \
      "$name" "$dir" "$cpu" "$mem" "$swap" "$(cat "$dir/memory.peak")"
    printf 'memory.events:\n'; cat "$dir/memory.events"
    printf 'cpu.stat:\n'; cat "$dir/cpu.stat"
    printf 'io.stat:\n'; cat "$dir/io.stat"
  } > "$outfile"
}
capture_cgroup "$PG_RUST" "200000 100000" "4294967296" "$EVIDENCE_DIR/cgroup-postgres-rust.txt"
capture_cgroup "$PG_GO" "200000 100000" "4294967296" "$EVIDENCE_DIR/cgroup-postgres-go.txt"

CURRENT_STAGE="postgres-storage-identity"
docker run --rm --network none --read-only --cap-drop=ALL --security-opt no-new-privileges --pids-limit=64 \
  --mount "type=volume,source=$VOL_RUST,target=/probe,readonly" \
  --entrypoint python3 "$IMAGE_REF" -c 'import sys; sys.stdout.write(open("/proc/self/mountinfo", encoding="utf-8").read())' \
  > "$EVIDENCE_DIR/rust-volume-mountinfo.txt"
docker run --rm --network none --read-only --cap-drop=ALL --security-opt no-new-privileges --pids-limit=64 \
  --mount "type=volume,source=$VOL_GO,target=/probe,readonly" \
  --entrypoint python3 "$IMAGE_REF" -c 'import sys; sys.stdout.write(open("/proc/self/mountinfo", encoding="utf-8").read())' \
  > "$EVIDENCE_DIR/go-volume-mountinfo.txt"
python3 "$SCRIPT_DIR/compare_volume_mounts.py" \
  --rust "$EVIDENCE_DIR/rust-volume-mountinfo.txt" \
  --go "$EVIDENCE_DIR/go-volume-mountinfo.txt" \
  --output "$EVIDENCE_DIR/postgres-storage-profile.txt"
probe_candidate() {
  local candidate="$1" dsn="$2" schema="$3" binary="$4" port="$5"
  local name="t02-host-probe-$candidate-$SUFFIX" ready=0
  AGENT_NATIVE_E002_POSTGRES_DSN="$dsn" docker run --detach --name "$name" --network host --user 65532:65532 --read-only --cap-drop=ALL --security-opt no-new-privileges --pids-limit=256 \
    --cpus=1 --memory=1g --memory-swap=1g --tmpfs /tmp:rw,noexec,nosuid,size=64m --tmpfs /var/lib/postgresql/data:rw,size=64m \
    --env AGENT_NATIVE_E002_POSTGRES_DSN --env "AGENT_NATIVE_E002_POSTGRES_SCHEMA=$schema" \
    --env "AGENT_NATIVE_TOKEN_HMAC_KEY_HEX=$KEY_HEX" --env "AGENT_NATIVE_BIND_ADDR=127.0.0.1:$port" \
    --entrypoint "$binary" "$IMAGE_REF" >/dev/null
  ACTIVE_CANDIDATE="$name"
  for _ in $(seq 1 120); do
    if ! docker inspect --format '{{.State.Running}}' "$name" 2>/dev/null | grep -q true; then break; fi
    if curl --silent --fail "http://127.0.0.1:$port/health" >/dev/null; then ready=1; break; fi
    sleep 1
  done
  [[ "$ready" == "1" ]] || fail "$candidate candidate startup/DB readiness failed"
  capture_cgroup "$name" "100000 100000" "1073741824" "$EVIDENCE_DIR/cgroup-candidate-$candidate.txt"
  docker logs "$name" > "$EVIDENCE_DIR/candidate-$candidate-startup.log" 2>&1
  docker stop --time 10 "$name" >/dev/null
  docker rm "$name" >/dev/null
  ACTIVE_CANDIDATE=""
}
CURRENT_STAGE="rust_candidate_probe"
probe_candidate rust "$RUST_DSN" e002_t02_rust /opt/t02/bin/agent-native-e002-rust 18080
CURRENT_STAGE="go_candidate_probe"
probe_candidate go "$GO_DSN" e002_t02_go /opt/t02/bin/agent-native-e002-go 18081

{
  printf 'image_ref=%s\nsource_sha=%s\nhost_kernel=%s\nhost_cpus=%s\nhost_mem_bytes=%s\nhost_mem_available_bytes=%s\ndocker_server=%s\n' \
    "$IMAGE_REF" "$SOURCE_SHA" "$(uname -r)" "$HOST_CPUS" "$HOST_MEM_BYTES" "$HOST_AVAILABLE_BYTES" "$(docker version --format '{{.Server.Version}}')"
  printf 'postgres_rust_container=%s\npostgres_go_container=%s\npostgres_rust_volume=%s\npostgres_go_volume=%s\n' \
    "$PG_RUST" "$PG_GO" "$VOL_RUST" "$VOL_GO"
} > "$EVIDENCE_DIR/host-fingerprint.txt"
cat /etc/os-release >> "$EVIDENCE_DIR/host-fingerprint.txt"
printf "\\nCPU inventory:\\n" >> "$EVIDENCE_DIR/host-fingerprint.txt"
lscpu >> "$EVIDENCE_DIR/host-fingerprint.txt"
printf "\\nMemory inventory:\\n" >> "$EVIDENCE_DIR/host-fingerprint.txt"
free -b >> "$EVIDENCE_DIR/host-fingerprint.txt"
sha256sum "$EVIDENCE_DIR/host-fingerprint.txt" > "$EVIDENCE_DIR/host-fingerprint.sha256"
CURRENT_STAGE="host_probe"
T02_RUST_DSN="$RUST_DSN" T02_GO_DSN="$GO_DSN" T02_IMAGE_REF="$IMAGE_REF" T02_TOKEN_HMAC_KEY_SHA256="$TOKEN_KEY_SHA256" docker run --rm --network host --user "$(id -u):$(id -g)" --read-only --cap-drop=ALL --security-opt no-new-privileges --pids-limit=256 --cpus=2 --memory=2g --memory-swap=2g \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m --env PYTHONDONTWRITEBYTECODE=1 --env T02_RUST_DSN --env T02_GO_DSN --env T02_IMAGE_REF --env T02_TOKEN_HMAC_KEY_SHA256 --tmpfs /var/lib/postgresql/data:rw,size=64m --volume "$EVIDENCE_DIR:/evidence" \
  "$IMAGE_REF" host-probe --output-dir /evidence/host-probe --expected-cpu-max "200000 100000" --expected-memory-max 2147483648

(
  cd "$EVIDENCE_DIR"
  find . -type f ! -name SHA256SUMS ! -name pg-credentials.env -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
)
printf '\nPASS: T02 host preflight completed; no candidate capacity workload was run.\n'
printf 'Evidence: %s\n' "$EVIDENCE_DIR"
printf 'PostgreSQL containers remain running: %s (5433), %s (5434).\n' "$PG_RUST" "$PG_GO"
printf 'Load credentials only when needed: source "%s/pg-credentials.env"\n' "$EVIDENCE_DIR"
printf 'This probe does not freeze preregistration or authorize the ten-pair cohort.\n'
