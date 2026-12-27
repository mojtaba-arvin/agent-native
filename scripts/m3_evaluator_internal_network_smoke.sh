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

docker build --pull=false \
  --file "$GITHUB_WORKSPACE/experiments/e007/evaluator/Dockerfile" \
  --tag m3-evaluator-ci:internal-network-smoke \
  "$GITHUB_WORKSPACE"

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
