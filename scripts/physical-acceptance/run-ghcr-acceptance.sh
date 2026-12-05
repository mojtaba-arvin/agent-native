#!/usr/bin/env bash
# Pull and run an immutable GHCR acceptance image without a local checkout or package installation.
set -Eeuo pipefail

usage() {
  cat >&2 <<'USAGE'
Usage: run-ghcr-acceptance.sh <ghcr-image@sha256:digest>

Required:
  An immutable GHCR image reference (tag-only references are rejected).

Optional environment:
  GHCR_USERNAME   Registry account; prompted securely when unset.
  GH_TOKEN        GitHub classic PAT; prompted securely when unset.
  DOCKER_PLATFORM Docker platform (default: linux/amd64).
  TOKEN_ENV       Container variable receiving GH_TOKEN (default: GH_TOKEN).
  IMAGE_REF_ENV   Container variable receiving the immutable image ref
                  (default: E002_IMAGE_REF for the E-002 runner).
USAGE
}

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 2; }

[[ $# -eq 1 ]] || { usage; exit 2; }
IMAGE_REF=$1
[[ "$IMAGE_REF" =~ ^ghcr\.io/[A-Za-z0-9._/-]+@sha256:[a-f0-9]{64}$ ]] ||
  fail "Use a full immutable ghcr.io image reference ending in @sha256:<64 lowercase hex characters>."

PLATFORM=${DOCKER_PLATFORM:-linux/amd64}
TOKEN_ENV=${TOKEN_ENV:-GH_TOKEN}
IMAGE_REF_ENV=${IMAGE_REF_ENV:-E002_IMAGE_REF}

[[ "$PLATFORM" =~ ^[A-Za-z0-9._/-]+$ ]] || fail "Invalid DOCKER_PLATFORM."
[[ "$TOKEN_ENV" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || fail "Invalid TOKEN_ENV name."
[[ "$IMAGE_REF_ENV" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || fail "Invalid IMAGE_REF_ENV name."
command -v docker >/dev/null 2>&1 || fail "Docker CLI is required; install/start Docker before running this launcher."
docker info >/dev/null 2>&1 || fail "Docker daemon is not reachable."

if [[ -z "${GHCR_USERNAME:-}" ]]; then
  [[ -r /dev/tty ]] || fail "Set GHCR_USERNAME when no interactive terminal is available."
  IFS= read -r -p "GHCR username: " GHCR_USERNAME </dev/tty || fail "Could not read GHCR username."
fi
[[ -n "$GHCR_USERNAME" ]] || fail "GHCR_USERNAME cannot be empty."

if [[ -z "${GH_TOKEN:-}" ]]; then
  [[ -r /dev/tty ]] || fail "Set GH_TOKEN securely when no interactive terminal is available."
  IFS= read -r -s -p "GitHub classic PAT: " GH_TOKEN </dev/tty || fail "Could not read GitHub PAT."
  printf '\n' >/dev/tty
fi
[[ -n "$GH_TOKEN" ]] || fail "GitHub PAT cannot be empty."

# Export under a configurable variable name; values are not placed in Docker CLI arguments.
export "$TOKEN_ENV=$GH_TOKEN"
cleanup() {
  docker logout ghcr.io >/dev/null 2>&1 || true
  unset GH_TOKEN
  unset "$TOKEN_ENV"
}
trap cleanup EXIT

printf '%s' "$GH_TOKEN" |
  docker login ghcr.io --username "$GHCR_USERNAME" --password-stdin

printf 'Pulling immutable acceptance image for %s...\n' "$PLATFORM"
docker pull --platform "$PLATFORM" "$IMAGE_REF"

printf 'Running acceptance image; evidence publication is handled by the image.\n'
docker run --rm \
  --platform "$PLATFORM" \
  --env "$TOKEN_ENV" \
  --env "$IMAGE_REF_ENV=$IMAGE_REF" \
  "$IMAGE_REF"
