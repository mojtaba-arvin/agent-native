"""Fixed, non-network candidate conformance and readiness checks for M4."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments" / "e010"))
from controller_runtime import canonical, digest, get_initial_ir, strict_loads
from demo_apply import NEW_OPERATION, SandboxApplyCoordinator


def main() -> int:
    raw = sys.stdin.buffer.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        return 2
    candidate = strict_loads(raw)
    if not isinstance(candidate, dict) or set(candidate) != {
        "schema_version", "service_id", "revision", "base_revision",
        "proposal_digest", "proposal", "ir",
    }:
        return 3
    base = digest(canonical(get_initial_ir()))
    expected_ir = {**get_initial_ir(), "operations": [*get_initial_ir()["operations"], NEW_OPERATION]}
    proposal = {"service_id": "catalog", "base_revision": base, "ir": expected_ir}
    revision = digest(canonical(expected_ir))
    if (
        candidate["schema_version"] != 1
        or candidate["service_id"] != "catalog"
        or candidate["base_revision"] != base
        or candidate["revision"] != revision
        or candidate["proposal"] != proposal
        or candidate["proposal_digest"] != digest(canonical(proposal))
        or candidate["ir"] != expected_ir
    ):
        return 4

    with tempfile.TemporaryDirectory(prefix="agent-native-m4-check-") as temporary:
        coordinator = SandboxApplyCoordinator(Path(temporary) / "candidate-check")
        runtime = coordinator._build_runtime(expected_ir, audit_sink=False)
        response = runtime.dispatch(
            "GET", "/items/by-normalized-name/BLUE-LAMP", {},
            coordinator.identity, request_id="m4-candidate-health-check",
        )
        if response.status_code != 200 or not isinstance(response.body, dict) or not isinstance(response.body.get("data"), dict):
            return 5
        if coordinator.audit_sink.list_events():
            return 6

    sys.stdout.write(json.dumps({
        "conformance": "passed",
        "health": "passed",
        "candidate_revision": revision,
        "base_revision": base,
        "audit_writes": 0,
        "network": "not_used",
    }, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
