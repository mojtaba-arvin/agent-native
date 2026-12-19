#!/usr/bin/env python3
"""Validate the evaluator-only WireGuard peer without printing secret material."""
from __future__ import annotations

import json
import os
import sys

try:
    from .wireguard_config import (
        WireGuardConfigError,
        validate_postgres_dsn_route,
        validate_wireguard_config,
    )
except ImportError:
    from wireguard_config import (
        WireGuardConfigError,
        validate_postgres_dsn_route,
        validate_wireguard_config,
    )


def main() -> int:
    config = os.environ.get("M3_EVALUATOR_WIREGUARD_CONFIG")
    database_cidr = os.environ.get("M3_EVALUATOR_DATABASE_CIDR")
    dsn = os.environ.get("M3_POSTGRES_DSN")
    if os.environ.get("M3_EVALUATOR_NETWORK_POLICY") != "m3-evaluator-wireguard-v1":
        print("INVALID: evaluator_network_policy_mismatch")
        return 1
    if os.environ.get("M3_EVALUATOR_NETWORK_INTERFACE") != "wg0":
        print("INVALID: evaluator_network_interface_mismatch")
        return 1
    if not config:
        print("INVALID: wireguard_config_missing")
        return 1
    if not database_cidr:
        print("INVALID: evaluator_database_cidr_missing")
        return 1
    if not dsn:
        print("INVALID: postgres_connection_secret_missing")
        return 1
    try:
        validate_wireguard_config(config, database_cidr=database_cidr)
        validate_postgres_dsn_route(dsn, database_cidr=database_cidr)
    except WireGuardConfigError as error:
        print(f"INVALID: {error}")
        return 1
    print(json.dumps({
        "status": "valid",
        "network_policy_id": "m3-evaluator-wireguard-v1",
        "network_interface": "wg0",
        "database_route_verified": True,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
