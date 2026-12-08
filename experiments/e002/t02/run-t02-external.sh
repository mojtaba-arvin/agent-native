#!/usr/bin/env bash
# T02 external-host launcher. Run as a standalone Bash process; never source it.
set -Eeuo pipefail
umask 077

IMAGE_REF="${1:-}"
IMAGE_NAME="ghcr.io/mojtaba-arvin/agent-native-t02"
KEY_HEX="000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
EVIDENCE_DIR="${T02_EVIDENCE_DIR:-$PWD/t02-evidence-$(date -u +%Y%m%dT%H%M%SZ)}"
LOGIN_DONE=0
ACTIVE_CONTAINER=""

cleanup() {
  local status=$?
  if [[ -n "$ACTIVE_CONTAINER" ]]; then
    if ! docker logs "$ACTIVE_CONTAINER" > "$EVIDENCE_DIR/$ACTIVE_CONTAINER.log" 2>&1; then
      printf 'WARNING: could not collect logs for %s\\n' "$ACTIVE_CONTAINER" >&2
    fi
    if ! docker stop --time 10 "$ACTIVE_CONTAINER" >/dev/null 2>&1; then
      printf 'WARNING: could not stop %s during cleanup\\n' "$ACTIVE_CONTAINER" >&2
    fi
    if ! docker rm "$ACTIVE_CONTAINER" >/dev/null 2>&1; then
      printf 'WARNING: could not remove %s during cleanup\\n' "$ACTIVE_CONTAINER" >&2
    fi
    ACTIVE_CONTAINER=""
  fi
  if [[ "$LOGIN_DONE" == "1" ]] && ! docker logout ghcr.io >/dev/null 2>&1; then
    printf 'WARNING: Docker registry logout did not complete\\n' >&2
  fi
  unset GHCR_TOKEN AGENT_NATIVE_E002_POSTGRES_DSN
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
docker info >/dev/null 2>&1 || fail "Docker daemon is not reachable"
[[ -n "${T02_RUST_DSN:-}" && -n "${T02_GO_DSN:-}" ]] || fail "set T02_RUST_DSN and T02_GO_DSN to two separately provisioned PostgreSQL instances"
[[ -n "${T02_PREREGISTRATION:-}" && -f "$T02_PREREGISTRATION" ]] || fail "T02_PREREGISTRATION must point to a frozen preregistration JSON"
[[ "$T02_RUST_DSN" != "$T02_GO_DSN" ]] || fail "Rust and Go must use distinct PostgreSQL DSNs"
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
T02_PREREGISTRATION="$(cd "$(dirname "$T02_PREREGISTRATION")" && pwd)/$(basename "$T02_PREREGISTRATION")"
SEED="$(python3 -c 'import json,sys; p=json.load(open(sys.argv[1], encoding="utf-8")); assert p.get("status")=="frozen" and p.get("frozen_at"); assert p.get("image_ref")==sys.argv[2]; assert p.get("source_sha")==sys.argv[3]; assert p.get("accepted_integration_sha")=="1c6d3734eebed800ce95b023a512923ba6281e2e"; assert p.get("candidate_order")==["rust","go"]; assert p.get("request_count")==5000 and p.get("warmup_requests")==250 and p.get("target_rps")==100 and p.get("concurrency")==32 and p.get("late_threshold_ms")==10 and p.get("max_lateness_ms")==250; print(p["seed"])' "$T02_PREREGISTRATION" "$IMAGE_REF" "$SOURCE_SHA") || fail "frozen preregistration verification failed"

run_candidate() {
  local candidate="$1" dsn="$2" schema="$3" binary="$4" seed="$5"
  local name="t02-$candidate-$$"
  printf '\n=== T02 %s candidate: source %s ===\n' "$candidate" "$SOURCE_SHA"
  AGENT_NATIVE_E002_POSTGRES_DSN="$dsn" docker run --detach --name "$name" --network host \
    --cpus=1 --memory=1g --memory-swap=1g --tmpfs /var/lib/postgresql/data:rw,size=64m \
    --env AGENT_NATIVE_E002_POSTGRES_DSN --env "AGENT_NATIVE_E002_POSTGRES_SCHEMA=$schema" \
    --env "AGENT_NATIVE_TOKEN_HMAC_KEY_HEX=$KEY_HEX" --env AGENT_NATIVE_BIND_ADDR=127.0.0.1:8080 \
    --entrypoint "$binary" "$IMAGE_REF" >/dev/null
  ACTIVE_CONTAINER="$name"
  local ready=0
  for _ in $(seq 1 120); do
    if curl --silent --fail http://127.0.0.1:8080/health >/dev/null; then ready=1; break; fi
    if ! docker inspect --format '{{.State.Running}}' "$name" 2>/dev/null | grep -q true; then break; fi
    sleep 1
  done
  [[ "$ready" == "1" ]] || fail "$candidate candidate did not become healthy; inspect $EVIDENCE_DIR/$name.log"
  AGENT_NATIVE_E002_POSTGRES_DSN="$dsn" docker run --rm --network host \
    --env AGENT_NATIVE_E002_POSTGRES_DSN \
    --tmpfs /var/lib/postgresql/data:rw,size=64m --volume "$EVIDENCE_DIR:/evidence" --volume "$T02_PREREGISTRATION:/preregistration.json:ro" \
    --entrypoint python3 "$IMAGE_REF" /opt/t02/experiments/e002/t02/runner.py \
    --candidate "$candidate" --binary /opt/t02/bin/t02-openloop \
    --source-sha "$SOURCE_SHA" --base-url http://127.0.0.1:8080 \
    --output-dir "/evidence/$candidate" --schema "$schema" --seed "$seed" \
    --preregistration /preregistration.json --image-ref "$IMAGE_REF"
  docker logs "$name" > "$EVIDENCE_DIR/$name.log" 2>&1
  docker stop --time 10 "$name" >/dev/null
  docker rm "$name" >/dev/null
  ACTIVE_CONTAINER=""
  printf 'PASS: %s T02 authenticated open-loop run completed\n' "$candidate"
}

run_candidate rust "$T02_RUST_DSN" e002_t02_rust /opt/t02/bin/agent-native-e002-rust "$SEED"
run_candidate go "$T02_GO_DSN" e002_t02_go /opt/t02/bin/agent-native-e002-go "$SEED"

(
  cd "$EVIDENCE_DIR"
  find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
)
printf '\nT02 candidate runs completed. Evidence: %s\n' "$EVIDENCE_DIR"
printf 'This is not a ten-pair preregistered cohort and does not authorize D-0016 selection.\n'
