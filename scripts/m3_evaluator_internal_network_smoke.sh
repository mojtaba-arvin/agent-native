#!/usr/bin/env bash
set -euo pipefail

: "${M3_POSTGRES_SERVICE_IMAGE:?missing pinned PostgreSQL service image}"
: "${M3_POSTGRES_ADMIN_PASSWORD:?missing admin password for in-container provisioning}"
: "${GITHUB_WORKSPACE:?missing workspace}"
: "${RUNNER_TEMP:?missing runner temp directory}"

network="m3-evaluator-internal"
output_dir="$RUNNER_TEMP/m3-evaluator-container"
mkdir -p "$output_dir"
rm -f "$output_dir/attestation.json" "$output_dir/failure.json"
chmod 0777 "$output_dir"

docker network create --internal --subnet=172.30.0.0/28 "$network" >/dev/null
cleanup() {
  docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT

mapfile -t postgres_ids < <(docker ps -q --filter "name=postgres")
if [[ "${#postgres_ids[@]}" -ne 1 ]]; then
  echo "expected exactly one PostgreSQL service container" >&2
  exit 1
fi
actual_image="$(docker inspect --format '{{.Config.Image}}' "${postgres_ids[0]}")"
if [[ "$actual_image" != "$M3_POSTGRES_SERVICE_IMAGE" ]]; then
  echo "PostgreSQL service image does not match the pinned image" >&2
  exit 1
fi
docker network connect --ip 172.30.0.2 "$network" "${postgres_ids[0]}"

build_context="$RUNNER_TEMP/m3-evaluator-build-context"
rm -rf "$build_context"
mkdir -p "$build_context/experiments/e007" "$build_context/tests" "$build_context/.github" "$build_context/research"

cp "$GITHUB_WORKSPACE/experiments/e007/evaluator/Dockerfile" "$build_context/Dockerfile"
cp -R "$GITHUB_WORKSPACE/scripts" "$build_context/scripts"
cp "$GITHUB_WORKSPACE/experiments/__init__.py" "$build_context/experiments/"
cp "$GITHUB_WORKSPACE/experiments/e007/__init__.py" "$build_context/experiments/e007/"
cp -R "$GITHUB_WORKSPACE/experiments/e007/evaluator" "$build_context/experiments/e007/"
cp -R "$GITHUB_WORKSPACE/experiments/e007/reference-fixtures" "$build_context/experiments/e007/"
cp -R "$GITHUB_WORKSPACE/experiments/e007/tasks" "$build_context/experiments/e007/"
cp "$GITHUB_WORKSPACE/experiments/e007/m3-cohort-draft.json" "$build_context/experiments/e007/"
cp "$GITHUB_WORKSPACE/experiments/e007/m3-cohort-draft-postgres.json" "$build_context/experiments/e007/"
cp "$GITHUB_WORKSPACE/tests/__init__.py" "$build_context/tests/"
cp "$GITHUB_WORKSPACE/tests/test_m3_evaluator_workflow.py" "$build_context/tests/"
cp -R "$GITHUB_WORKSPACE/.github/workflows" "$build_context/.github/"
cp -R "$GITHUB_WORKSPACE/research/registry" "$build_context/research/"

docker build --pull=false \
  --file "$build_context/Dockerfile" \
  --tag m3-evaluator-ci:internal-network-smoke \
  "$build_context"

if ! docker run --rm \
  --network "$network" \
  --read-only \
  --cap-drop ALL \
  --security-opt no-new-privileges \
  --pids-limit 64 \
  --memory 2g \
  --cpus 1 \
  --user 10001:10001 \
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m,uid=10001,gid=10001 \
  --mount "type=bind,src=$output_dir,dst=/out" \
  --env M3_POSTGRES_ADMIN_PASSWORD \
  --env M3_POSTGRES_SERVICE_IMAGE \
  m3-evaluator-ci:internal-network-smoke \
  python /opt/m3-evaluator/scripts/m3_evaluator_container_probe.py >/dev/null 2>&1; then
  if [[ -f "$output_dir/failure.json" ]]; then cat "$output_dir/failure.json"; fi
  exit 1
fi

python - "$output_dir/attestation.json" <<'PY'
import json
import sys
from pathlib import Path

value = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
expected = {
    "schema_version": 1,
    "database_connected": True,
    "reference_digest_verified": True,
    "evaluator_role_read_only": True,
    "outbound_egress_blocked": True,
    "qualification_eligible": False,
    "model_or_cohort_dispatched": False,
}
if value != expected:
    raise SystemExit("m3_evaluator_container_attestation_invalid")
PY
