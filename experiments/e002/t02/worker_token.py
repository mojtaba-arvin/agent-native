#!/usr/bin/env python3
"""Mint the least-privilege T16 worker token used by T02 Go rehearsals."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "t16"))
from tokens import issue_token, verify_token  # noqa: E402

WORKER_GRANTS = (
    ("jobs.submit", "/jobs", None, 0),
    ("jobs.stop", "/jobs", None, 0),
)


def issue_worker_token(
    key_hex: str,
    candidate: str,
    tenant_id: str = "tenant-a",
    *,
    ttl_seconds: int = 900,
    now: int | None = None,
) -> str:
    if candidate != "go":
        raise ValueError("t02_worker_token_is_only_supported_for_go")
    principal_id = f"t02-worker-{candidate}"
    token = issue_token(
        key_hex,
        principal_id,
        tenant_id,
        WORKER_GRANTS,
        ttl_seconds=ttl_seconds,
        now=now,
    )
    claims = verify_token(token, key_hex, now=now)
    expected = {
        (capability, resource, delegation_depth)
        for capability, resource, _expires_at, delegation_depth in WORKER_GRANTS
    }
    observed = {
        (grant["capability"], grant["resource_prefix"], grant["delegation_depth"])
        for grant in claims["grants"]
    }
    if claims["principal_id"] != principal_id or claims["tenant_id"] != tenant_id:
        raise ValueError("worker_token_identity_mismatch")
    if observed != expected:
        raise ValueError("worker_token_grants_mismatch")
    if claims["expires_at"] - claims["issued_at"] != ttl_seconds:
        raise ValueError("worker_token_ttl_mismatch")
    return token


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", choices=("go",), required=True)
    parser.add_argument("--tenant", default="tenant-a")
    parser.add_argument("--ttl-seconds", type=int, default=900)
    args = parser.parse_args(argv)
    key_hex = os.environ.get("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX", "")
    if not key_hex:
        parser.error("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX is required")
    try:
        token = issue_worker_token(
            key_hex,
            args.candidate,
            args.tenant,
            ttl_seconds=args.ttl_seconds,
        )
    except ValueError as error:
        parser.error(str(error))
    sys.stdout.write(token + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
