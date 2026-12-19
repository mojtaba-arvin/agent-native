#!/usr/bin/env python3
"""Validate the evaluator-only WireGuard peer and selected run-lock without exposing secrets."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

try:
    from .adapter import AdapterError, validate_run_lock
    from .wireguard_config import (
        WireGuardConfigError,
        validate_postgres_dsn_route,
        validate_wireguard_config,
    )
except ImportError:
    from adapter import AdapterError, validate_run_lock
    from wireguard_config import (
        WireGuardConfigError,
        validate_postgres_dsn_route,
        validate_wireguard_config,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument("--tier", choices=("strong", "medium", "weak"), required=True)
    args = parser.parse_args(argv)
    lock_path = args.root / "experiments" / "e007" / "evaluator" / "run-locks" / f"{args.tier}.json"
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        validate_run_lock(lock)
    except FileNotFoundError:
        print("INVALID: run_lock_missing")
        return 1
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, AdapterError) as error:
        code = str(error) if isinstance(error, AdapterError) else "run_lock_invalid"
        print(f"INVALID: {code}")
        return 1

    reference = lock["postgres_reference"]
    environment = os.environ
    expected_values = {
        "M3_EVALUATOR_NETWORK_POLICY": reference["network_policy_id"],
        "M3_EVALUATOR_NETWORK_INTERFACE": reference["network_interface"],
        "M3_EVALUATOR_DATABASE_CIDR": reference["database_cidr"],
    }
    for key, expected in expected_values.items():
        if environment.get(key) != expected:
            print(f"INVALID: {key.lower()}_mismatch")
            return 1
    dsn = environment.get(reference["connection_secret_env"])
    config = environment.get(reference["wireguard_secret_env"])
    if not dsn:
        print("INVALID: postgres_connection_secret_missing")
        return 1
    if not config:
        print("INVALID: wireguard_config_missing")
        return 1
    try:
        validate_wireguard_config(config, database_cidr=reference["database_cidr"])
        validate_postgres_dsn_route(dsn, database_cidr=reference["database_cidr"])
    except WireGuardConfigError as error:
        print(f"INVALID: {error}")
        return 1
    print(json.dumps({
        "status": "valid",
        "tier": args.tier,
        "network_policy_id": reference["network_policy_id"],
        "network_interface": reference["network_interface"],
        "database_route_verified": True,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
