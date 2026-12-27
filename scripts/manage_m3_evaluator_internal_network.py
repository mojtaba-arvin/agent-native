#!/usr/bin/env python3
"""Create, verify, and remove the evaluator-only Docker internal network."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

NETWORK_SUBNET = "172.30.0.0/28"
POSTGRES_ADDRESS = "172.30.0.2/28"


class NetworkError(RuntimeError):
    """Stable network setup error that never includes credentials or raw Docker output."""


def _run(args: list[str], *, allow_failure: bool = False) -> str:
    result = subprocess.run(
        ["docker", *args], check=False, capture_output=True, text=True
    )
    if result.returncode != 0 and not allow_failure:
        raise NetworkError("docker_network_operation_failed")
    return result.stdout.strip()


def _network_name() -> str:
    value = os.environ.get("M3_EVALUATOR_DOCKER_NETWORK", "m3-evaluator-internal")
    if not value or len(value) > 128 or any(ch.isspace() for ch in value):
        raise NetworkError("docker_network_name_invalid")
    return value


def _service() -> tuple[str, str, dict[str, Any]]:
    container_id = os.environ.get("M3_POSTGRES_SERVICE_CONTAINER", "")
    expected_image = os.environ.get("M3_POSTGRES_SERVICE_IMAGE", "")
    if not container_id or not expected_image:
        raise NetworkError("postgres_service_identity_missing")
    try:
        inspected = json.loads(_run(["inspect", container_id]))
        service = inspected[0] if isinstance(inspected, list) and inspected else inspected
        if not isinstance(service, dict):
            raise TypeError("container inspection is not an object")
    except (json.JSONDecodeError, IndexError, KeyError, TypeError) as error:
        raise NetworkError("postgres_service_inspection_invalid") from error
    if service.get("Config", {}).get("Image") != expected_image:
        raise NetworkError("postgres_service_image_mismatch")
    if service.get("State", {}).get("Status") != "running":
        raise NetworkError("postgres_service_not_running")
    health = service.get("State", {}).get("Health", {}).get("Status")
    if health not in (None, "healthy"):
        raise NetworkError("postgres_service_not_healthy")
    return container_id, expected_image, service


def _inspect_network(name: str) -> dict[str, Any]:
    raw = _run(["network", "inspect", name])
    try:
        result = json.loads(raw)
        network = result[0] if isinstance(result, list) and result else result
        if not isinstance(network, dict):
            raise TypeError("network inspection is not an object")
        return network
    except (json.JSONDecodeError, IndexError, TypeError) as error:
        raise NetworkError("evaluator_network_inspection_invalid") from error


def verify() -> None:
    name = _network_name()
    container_id, _image, service = _service()
    network = _inspect_network(name)
    if network.get("Internal") is not True:
        raise NetworkError("evaluator_network_must_be_internal")
    subnets = {
        item.get("Subnet")
        for item in network.get("IPAM", {}).get("Config", [])
        if isinstance(item, dict)
    }
    if NETWORK_SUBNET not in subnets:
        raise NetworkError("evaluator_network_subnet_invalid")
    service_id = service.get("Id", container_id)
    attached = network.get("Containers", {}).get(service_id)
    if not isinstance(attached, dict) or attached.get("IPv4Address") != POSTGRES_ADDRESS:
        raise NetworkError("postgres_service_internal_address_invalid")
    service_networks = service.get("NetworkSettings", {}).get("Networks", {})
    if not isinstance(service_networks, dict) or set(service_networks) != {name}:
        raise NetworkError("postgres_service_must_use_only_internal_network")


def _disconnect_other_networks(container_id: str, internal_name: str) -> None:
    _container_id, _image, service = _service()
    networks = service.get("NetworkSettings", {}).get("Networks", {})
    if not isinstance(networks, dict):
        raise NetworkError("postgres_service_network_inspection_invalid")
    for network_name in sorted(networks):
        if network_name != internal_name:
            _run(["network", "disconnect", network_name, container_id])


def prepare() -> None:
    name = _network_name()
    container_id, _image, service = _service()
    service_id = service.get("Id", container_id)
    try:
        existing = _run(["network", "inspect", name], allow_failure=True)
        if existing and existing not in {"[]", "null"}:
            network = _inspect_network(name)
            if network.get("Internal") is not True:
                raise NetworkError("evaluator_network_must_be_internal")
            subnets = {
                item.get("Subnet")
                for item in network.get("IPAM", {}).get("Config", [])
                if isinstance(item, dict)
            }
            if NETWORK_SUBNET not in subnets:
                raise NetworkError("evaluator_network_subnet_invalid")
            attached = network.get("Containers", {})
            if attached and set(attached) != {service_id}:
                raise NetworkError("evaluator_network_has_unexpected_containers")
            if not attached:
                _run(["network", "connect", "--ip", POSTGRES_ADDRESS.split("/")[0], name, container_id])
        else:
            _run(["network", "create", "--internal", "--subnet", NETWORK_SUBNET, name])
            _run(["network", "connect", "--ip", POSTGRES_ADDRESS.split("/")[0], name, container_id])
        _disconnect_other_networks(container_id, name)
        verify()
    except Exception:
        _run(["network", "rm", name], allow_failure=True)
        raise


def cleanup() -> None:
    name = _network_name()
    _run(["network", "rm", name], allow_failure=True)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["prepare"]:
        prepare()
    elif args == ["verify"]:
        verify()
    elif args == ["cleanup"]:
        cleanup()
    else:
        raise NetworkError("network_command_invalid")
    print("evaluator_internal_network_verified")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except NetworkError as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
