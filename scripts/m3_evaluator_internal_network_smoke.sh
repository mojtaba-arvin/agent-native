#!/usr/bin/env bash
set -euo pipefail

: "${M3_POSTGRES_SERVICE_IMAGE:?missing pinned PostgreSQL service image}"
: "${M3_POSTGRES_ADMIN_PASSWORD:?missing admin password for in-container provisioning}"
: "${GITHUB_WORKSPACE:?missing workspace}"
: "${RUNNER_TEMP:?missing runner temp directory}"

network="${M3_EVALUATOR_DOCKER_NETWORK:-m3-evaluator-internal}"
output_dir="$RUNNER_TEMP/m3-evaluator-container"
mkdir -p "$output_dir"
rm -f "$output_dir/attestation.json" "$output_dir/failure.json"
chmod 0777 "$output_dir"

python "$GITHUB_WORKSPACE/scripts/manage_m3_evaluator_internal_network.py" prepare
cleanup() {
  python "$GITHUB_WORKSPACE/scripts/manage_m3_evaluator_internal_network.py" cleanup >/dev/null 2>&1 || true
}
trap cleanup EXIT

build_context="$RUNNER_TEMP/m3-evaluator-build-context"
rm -rf "$build_context"
mkdir -p "$build_context/experiments/e007" "$build_context/tests" "$build_context/.github" "$build_context/research"

cp "$GITHUB_WORKSPACE/experiments/e007/evaluator/Dockerfile" "$build_context/Dockerfile"
cp -R "$GITHUB_WORKSPACE/scripts" "$build_context/scripts"
touch "$build_context/experiments/__init__.py"
touch "$build_context/experiments/e007/__init__.py"
cp -R "$GITHUB_WORKSPACE/experiments/e007/evaluator" "$build_context/experiments/e007/"
cp -R "$GITHUB_WORKSPACE/experiments/e007/agent_smoke" "$build_context/experiments/e007/"
cp -R "$GITHUB_WORKSPACE/experiments/e007/reference-fixtures" "$build_context/experiments/e007/"
cp -R "$GITHUB_WORKSPACE/experiments/e007/tasks" "$build_context/experiments/e007/"
cp "$GITHUB_WORKSPACE/experiments/e007/m3-cohort-draft.json" "$build_context/experiments/e007/"
cp "$GITHUB_WORKSPACE/experiments/e007/m3-cohort-draft-postgres.json" "$build_context/experiments/e007/"
touch "$build_context/tests/__init__.py"
cp "$GITHUB_WORKSPACE/tests/test_m3_evaluator_workflow.py" "$build_context/tests/"
cp "$GITHUB_WORKSPACE/tests/test_m3_real_cohort_authorization.py" "$build_context/tests/"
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
    "qualification_dataset_loaded": False,
    "qualification_dataset_eligible": False,
    "qualification_dataset_revision": None,
    "qualification_schema_revision": None,
    "qualification_dataset_sha256": None,
    "qualification_store_digest_verified": False,
    "qualification_store_content_sha256": None,
    "qualification_store_read_only": False,
    "qualification_tenant_count": None,
    "qualification_record_count": None,
    "qualification_legacy_record_count": None,
    "qualification_shared_sku_count": None,
    "model_or_cohort_dispatched": False,
}
if value != expected:
    raise SystemExit("m3_evaluator_container_attestation_invalid")
PY
