#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
LAUNCHER="$ROOT/run-ghcr-acceptance.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin"

cat >"$TMP/bin/docker" <<'DOCKER'
#!/usr/bin/env bash
set -Eeuo pipefail
printf '%s\n' "$*" >>"$DOCKER_CALLS"
if [[ "$1" == login ]]; then
  cat >"$DOCKER_LOGIN_STDIN"
fi
if [[ "${DOCKER_FAIL_RUN:-0}" == "1" && "$1" == run ]]; then
  exit 23
fi
DOCKER
chmod +x "$TMP/bin/docker"

IMAGE='ghcr.io/example/project-acceptance@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
export PATH="$TMP/bin:$PATH"
export DOCKER_CALLS="$TMP/calls"
export DOCKER_LOGIN_STDIN="$TMP/login-stdin"
export GH_TOKEN='test-token-never-log-this'
export GHCR_USERNAME='test-user'
export DOCKER_PLATFORM='linux/amd64'

bash "$LAUNCHER" "$IMAGE" >"$TMP/success-output" 2>&1

grep -Fq 'login ghcr.io --username test-user --password-stdin' "$DOCKER_CALLS"
grep -Fq 'pull --platform linux/amd64 '"$IMAGE" "$DOCKER_CALLS"
grep -Fq 'run --rm --platform linux/amd64 --env GH_TOKEN --env E002_IMAGE_REF='"$IMAGE"' '"$IMAGE" "$DOCKER_CALLS"
grep -Fxq 'test-token-never-log-this' "$DOCKER_LOGIN_STDIN"
grep -Fq 'logout ghcr.io' "$DOCKER_CALLS"
! grep -Fq 'test-token-never-log-this' "$DOCKER_CALLS"
! grep -Fq 'test-token-never-log-this' "$TMP/success-output"
grep -Fq 'unset GH_TOKEN' "$LAUNCHER"
grep -Fq 'unset "$TOKEN_ENV"' "$LAUNCHER"

: >"$DOCKER_CALLS"
if DOCKER_FAIL_RUN=1 bash "$LAUNCHER" "$IMAGE" >/dev/null 2>&1; then
  echo 'failing Docker run unexpectedly succeeded' >&2
  exit 1
fi
grep -Fq 'logout ghcr.io' "$DOCKER_CALLS"

: >"$DOCKER_CALLS"
if bash "$LAUNCHER" 'ghcr.io/example/project-acceptance:latest' >/dev/null 2>&1; then
  echo 'mutable image tag unexpectedly accepted' >&2
  exit 1
fi
[[ ! -s "$DOCKER_CALLS" ]]

echo 'PASS: launcher authenticates via stdin, pulls/runs a digest-pinned image, redacts tokens, logs out on success/failure, and rejects mutable tags.'
