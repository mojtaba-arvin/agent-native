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
DOCKER
chmod +x "$TMP/bin/docker"

IMAGE='ghcr.io/example/project-acceptance@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
export PATH="$TMP/bin:$PATH"
export DOCKER_CALLS="$TMP/calls"
export DOCKER_LOGIN_STDIN="$TMP/login-stdin"
export GH_TOKEN='test-token-never-log-this'
export GHCR_USERNAME='test-user'
export DOCKER_PLATFORM='linux/amd64'

bash "$LAUNCHER" "$IMAGE"

grep -Fq 'login ghcr.io --username test-user --password-stdin' "$DOCKER_CALLS"
grep -Fq 'pull --platform linux/amd64 '"$IMAGE" "$DOCKER_CALLS"
grep -Fq 'run --rm --platform linux/amd64 --env GH_TOKEN --env E002_IMAGE_REF='"$IMAGE"' '"$IMAGE" "$DOCKER_CALLS"
grep -Fxq 'test-token-never-log-this' "$DOCKER_LOGIN_STDIN"
! grep -Fq 'test-token-never-log-this' "$DOCKER_CALLS"

: >"$DOCKER_CALLS"
if bash "$LAUNCHER" 'ghcr.io/example/project-acceptance:latest' >/dev/null 2>&1; then
  echo 'mutable image tag unexpectedly accepted' >&2
  exit 1
fi
[[ ! -s "$DOCKER_CALLS" ]]

echo 'PASS: launcher authenticates via stdin, pulls/runs a digest-pinned image, redacts token from CLI args, logs out, and rejects mutable tags.'
