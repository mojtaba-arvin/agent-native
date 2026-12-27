"""Operator-side E-010 candidate staging and short-lived evidence issuer."""
from __future__ import annotations

import os
import secrets
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

from controller_runtime import (
    ControllerError, ISSUER, ControllerStore, canonical, digest, get_initial_ir,
    run_candidate_checks, sign, strict_loads,
)
from demo_apply import NEW_OPERATION


def create_key(path: str) -> bytes:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = secrets.token_bytes(32)
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(key)
        stream.flush()
        os.fsync(stream.fileno())
    return key


def build_candidate() -> dict:
    base_ir = get_initial_ir()
    candidate_ir = {**base_ir, "operations": [*base_ir["operations"], NEW_OPERATION]}
    base = digest(canonical(base_ir))
    proposal = {"service_id": "catalog", "base_revision": base, "ir": candidate_ir}
    return {
        "schema_version": 1,
        "service_id": "catalog",
        "revision": digest(canonical(candidate_ir)),
        "base_revision": base,
        "proposal_digest": digest(canonical(proposal)),
        "proposal": proposal,
        "ir": candidate_ir,
    }


def stage_candidate(candidate_root: str, *, controller_uid: int) -> dict:
    if os.geteuid() != controller_uid:
        raise ControllerError("attestor_process_identity_mismatch")
    root = Path(candidate_root)
    if root.is_symlink() or not root.is_dir() or root.stat().st_uid != controller_uid or stat.S_IMODE(root.stat().st_mode) & 0o077:
        raise ControllerError("candidate_root_permissions_invalid")
    candidate = build_candidate()
    raw = canonical(candidate)
    run_candidate_checks(raw)
    path = root / (candidate["revision"] + ".json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o400)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return {
        "candidate_revision": candidate["revision"],
        "base_revision": candidate["base_revision"],
        "proposal_digest": candidate["proposal_digest"],
        "candidate_artifact_digest": digest(raw),
        "path": str(path),
        "checks": "passed",
    }


def issue_attestations(
    candidate_root: str, key_path: str, *, controller_uid: int,
    request_id: str, policy_version: str = "m4-dev-v1",
) -> dict:
    if os.geteuid() != controller_uid:
        raise ControllerError("attestor_process_identity_mismatch")
    key_file = Path(key_path)
    if key_file.is_symlink() or not key_file.is_file():
        raise ControllerError("attestor_key_invalid")
    info = key_file.stat()
    if info.st_uid != controller_uid or stat.S_IMODE(info.st_mode) != 0o600:
        raise ControllerError("attestor_key_permissions_invalid")
    key = key_file.read_bytes()
    if len(key) < 32:
        raise ControllerError("attestor_key_too_short")
    candidate = build_candidate()
    staged_path = Path(candidate_root) / (candidate["revision"] + ".json")
    if staged_path.is_symlink() or not staged_path.is_file():
        raise ControllerError("staged_candidate_missing")
    staged_info = staged_path.stat()
    if staged_info.st_uid != controller_uid or stat.S_IMODE(staged_info.st_mode) != 0o400:
        raise ControllerError("staged_candidate_permissions_invalid")
    raw = staged_path.read_bytes()
    if strict_loads(raw) != candidate or digest(raw) != digest(canonical(candidate)):
        raise ControllerError("staged_candidate_mismatch")
    checks = run_candidate_checks(raw)
    request = {
        "schema_version": 1,
        "operation": "apply",
        "request_id": request_id,
        "target_environment": "development",
        "target_id": "dev-catalog",
        "service_id": "catalog",
        "base_revision": candidate["base_revision"],
        "candidate_revision": candidate["revision"],
        "candidate_artifact_digest": digest(raw),
        "proposal_digest": candidate["proposal_digest"],
        "change_set_id": candidate["proposal_digest"],
        "effects": ["service.apply.sandbox"],
        "policy_version": policy_version,
    }
    issued = datetime.now(timezone.utc).replace(microsecond=0)
    expiry = issued + timedelta(minutes=3)
    expected = {key: value for key, value in request.items() if key != "schema_version"}
    request["validation_attestation"] = sign(key, {
        **expected, "kind": "validation", "issuer": ISSUER,
        "issued_at": issued.isoformat().replace("+00:00", "Z"),
        "expires_at": expiry.isoformat().replace("+00:00", "Z"),
    })
    request["plan_attestation"] = sign(key, {
        **expected, "kind": "plan", "issuer": ISSUER,
        "issued_at": issued.isoformat().replace("+00:00", "Z"),
        "expires_at": expiry.isoformat().replace("+00:00", "Z"),
    })
    return {"request": request, "checks": checks}


def issue_rollback_attestations(
    database_path: str, key_path: str, *, controller_uid: int,
    request_id: str, apply_request_id: str, policy_version: str = "m4-dev-v1",
) -> dict:
    if os.geteuid() != controller_uid:
        raise ControllerError("attestor_process_identity_mismatch")
    key_file = Path(key_path)
    if key_file.is_symlink() or not key_file.is_file():
        raise ControllerError("attestor_key_invalid")
    info = key_file.stat()
    if info.st_uid != controller_uid or stat.S_IMODE(info.st_mode) != 0o600:
        raise ControllerError("attestor_key_permissions_invalid")
    key = key_file.read_bytes()
    store = ControllerStore(database_path)
    active = store.active()["revision"]
    with store._db() as db:
        applied = db.execute("SELECT base_revision,candidate_revision FROM applies WHERE request_id=?", (apply_request_id,)).fetchone()
    if applied is None or applied["candidate_revision"] != active:
        raise ControllerError("rollback_not_current_apply")
    prior_payload, prior_digest = store.candidate_payload(applied["base_revision"])
    request = {
        "schema_version": 1,
        "operation": "rollback",
        "request_id": request_id,
        "target_environment": "development",
        "target_id": "dev-catalog",
        "service_id": "catalog",
        "base_revision": active,
        "candidate_revision": applied["base_revision"],
        "candidate_artifact_digest": prior_digest,
        "proposal_digest": "",
        "change_set_id": "",
        "effects": ["service.rollback.sandbox"],
        "policy_version": policy_version,
        "apply_request_id": apply_request_id,
    }
    plan = {
        "operation": "rollback",
        "apply_request_id": apply_request_id,
        "base_revision": active,
        "candidate_revision": applied["base_revision"],
        "candidate_artifact_digest": prior_digest,
    }
    request["proposal_digest"] = digest(canonical(plan))
    request["change_set_id"] = request["proposal_digest"]
    expected = {key: value for key, value in request.items() if key != "schema_version"}
    issued = datetime.now(timezone.utc).replace(microsecond=0)
    expiry = issued + timedelta(minutes=3)
    for kind in ("validation", "plan"):
        request[kind + "_attestation"] = sign(key, {
            **expected, "kind": kind, "issuer": ISSUER,
            "issued_at": issued.isoformat().replace("+00:00", "Z"),
            "expires_at": expiry.isoformat().replace("+00:00", "Z"),
        })
    return {"request": request, "prior_candidate_digest": prior_digest}


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    stage = sub.add_parser("stage")
    stage.add_argument("--candidate-root", required=True)
    stage.add_argument("--controller-uid", type=int, required=True)
    attest = sub.add_parser("attest")
    attest.add_argument("--candidate-root", required=True)
    attest.add_argument("--key-path", required=True)
    attest.add_argument("--controller-uid", type=int, required=True)
    attest.add_argument("--request-id", required=True)
    rollback = sub.add_parser("rollback")
    rollback.add_argument("--database-path", required=True)
    rollback.add_argument("--key-path", required=True)
    rollback.add_argument("--controller-uid", type=int, required=True)
    rollback.add_argument("--request-id", required=True)
    rollback.add_argument("--apply-request-id", required=True)
    args = parser.parse_args()
    if args.command == "stage":
        result = stage_candidate(args.candidate_root, controller_uid=args.controller_uid)
    elif args.command == "attest":
        result = issue_attestations(args.candidate_root, args.key_path, controller_uid=args.controller_uid, request_id=args.request_id)
        result = result["request"]
    else:
        result = issue_rollback_attestations(
            args.database_path, args.key_path, controller_uid=args.controller_uid,
            request_id=args.request_id, apply_request_id=args.apply_request_id,
        )["request"]
    print(json.dumps(result, sort_keys=True))
