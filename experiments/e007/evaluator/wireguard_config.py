"""Strict, secret-safe validation for the evaluator-only WireGuard route."""
from __future__ import annotations

import base64
import ipaddress
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit


class WireGuardConfigError(ValueError):
    """Stable, non-sensitive WireGuard or private-route validation error."""


@dataclass(frozen=True)
class WireGuardRoute:
    interface_address: str
    database_cidr: str
    endpoint_host: str
    endpoint_port: int


_INTERFACE_KEYS = {"PrivateKey", "Address", "MTU", "ListenPort"}
_PEER_KEYS = {"PublicKey", "Endpoint", "AllowedIPs", "PersistentKeepalive"}
_PRIVATE_KEY_BYTES = 32


def _decode_key(value: str, code: str) -> None:
    try:
        decoded = base64.b64decode(value, validate=True)
    except (ValueError, base64.binascii.Error) as error:
        raise WireGuardConfigError(code) from error
    if len(decoded) != _PRIVATE_KEY_BYTES:
        raise WireGuardConfigError(code)


def _private_network(value: str, code: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError as error:
        raise WireGuardConfigError(code) from error
    private_ranges = (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
    )
    if (
        not isinstance(network, ipaddress.IPv4Network)
        or not any(network.subnet_of(private_range) for private_range in private_ranges)
        or network.is_loopback
        or network.is_link_local
        or network.is_multicast
        or network.is_unspecified
        or network.prefixlen == 0
    ):
        raise WireGuardConfigError(code)
    return network


def validate_wireguard_config(config: str, *, database_cidr: str) -> WireGuardRoute:
    """Accept one peer and one private database route; reject hooks and full tunnels."""
    if not isinstance(config, str) or not config or len(config) > 8192:
        raise WireGuardConfigError("wireguard_config_missing_or_oversized")

    sections: dict[str, dict[str, str]] = {}
    current: str | None = None
    for raw_line in config.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            if section not in {"Interface", "Peer"} or section in sections:
                raise WireGuardConfigError("wireguard_sections_invalid")
            sections[section] = {}
            current = section
            continue
        if current is None or "=" not in line:
            raise WireGuardConfigError("wireguard_syntax_invalid")
        key, value = (part.strip() for part in line.split("=", 1))
        if not key or not value or key in sections[current]:
            raise WireGuardConfigError("wireguard_duplicate_or_empty_setting")
        sections[current][key] = value

    if set(sections) != {"Interface", "Peer"}:
        raise WireGuardConfigError("wireguard_requires_one_interface_and_peer")

    interface = sections["Interface"]
    peer = sections["Peer"]
    if set(interface) - _INTERFACE_KEYS or set(peer) - _PEER_KEYS:
        raise WireGuardConfigError("wireguard_unsafe_or_unknown_setting")
    if not {"PrivateKey", "Address"}.issubset(interface):
        raise WireGuardConfigError("wireguard_interface_incomplete")
    if not {"PublicKey", "Endpoint", "AllowedIPs"}.issubset(peer):
        raise WireGuardConfigError("wireguard_peer_incomplete")

    _decode_key(interface["PrivateKey"], "wireguard_private_key_invalid")
    _decode_key(peer["PublicKey"], "wireguard_public_key_invalid")

    try:
        address = ipaddress.ip_interface(interface["Address"])
    except ValueError as error:
        raise WireGuardConfigError("wireguard_interface_address_invalid") from error
    if not isinstance(address.ip, ipaddress.IPv4Address) or not any(
        address.ip in ipaddress.ip_network(private_range)
        for private_range in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        raise WireGuardConfigError("wireguard_interface_address_invalid")

    database_network = _private_network(database_cidr, "wireguard_database_cidr_invalid")
    allowed_values = [value.strip() for value in peer["AllowedIPs"].split(",")]
    if len(allowed_values) != 1 or not allowed_values[0]:
        raise WireGuardConfigError("wireguard_allowed_ips_must_be_database_only")
    allowed_network = _private_network(
        allowed_values[0], "wireguard_allowed_ips_must_be_private"
    )
    if allowed_network != database_network:
        raise WireGuardConfigError("wireguard_allowed_ips_must_match_database_cidr")

    endpoint = urlsplit("//" + peer["Endpoint"])
    try:
        endpoint_port = endpoint.port
    except ValueError as error:
        raise WireGuardConfigError("wireguard_endpoint_invalid") from error
    if not endpoint.hostname or endpoint_port is None or not 1 <= endpoint_port <= 65535:
        raise WireGuardConfigError("wireguard_endpoint_invalid")
    if endpoint.path or endpoint.query or endpoint.fragment or endpoint.username or endpoint.password:
        raise WireGuardConfigError("wireguard_endpoint_invalid")

    if "MTU" in interface:
        try:
            mtu = int(interface["MTU"])
        except ValueError as error:
            raise WireGuardConfigError("wireguard_mtu_invalid") from error
        if not 1280 <= mtu <= 1500:
            raise WireGuardConfigError("wireguard_mtu_invalid")
    if "ListenPort" in interface:
        try:
            listen_port = int(interface["ListenPort"])
        except ValueError as error:
            raise WireGuardConfigError("wireguard_listen_port_invalid") from error
        if not 1 <= listen_port <= 65535:
            raise WireGuardConfigError("wireguard_listen_port_invalid")
    if "PersistentKeepalive" in peer:
        try:
            keepalive = int(peer["PersistentKeepalive"])
        except ValueError as error:
            raise WireGuardConfigError("wireguard_keepalive_invalid") from error
        if not 1 <= keepalive <= 120:
            raise WireGuardConfigError("wireguard_keepalive_invalid")

    return WireGuardRoute(
        interface_address=str(address),
        database_cidr=str(database_network),
        endpoint_host=endpoint.hostname,
        endpoint_port=endpoint_port,
    )


def validate_postgres_dsn_route(dsn: str, *, database_cidr: str) -> None:
    """Require a private IP-literal DSN host covered by the pinned database CIDR."""
    if not isinstance(dsn, str) or not dsn or len(dsn) > 4096:
        raise WireGuardConfigError("postgres_dsn_invalid")
    try:
        parsed = urlsplit(dsn)
        if parsed.scheme not in {"postgres", "postgresql"} or not parsed.hostname:
            raise WireGuardConfigError("postgres_dsn_must_use_private_ip")
        host_ip = ipaddress.ip_address(parsed.hostname)
        network = _private_network(database_cidr, "wireguard_database_cidr_invalid")
        if host_ip not in network:
            raise WireGuardConfigError("postgres_dsn_host_outside_database_cidr")
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise WireGuardConfigError("postgres_dsn_port_invalid")
        ssl_modes = parse_qs(parsed.query).get("sslmode", [])
        if ssl_modes and ssl_modes != ["verify-full"]:
            raise WireGuardConfigError("postgres_dsn_tls_mode_invalid")
    except (ValueError, TypeError) as error:
        if isinstance(error, WireGuardConfigError):
            raise
        raise WireGuardConfigError("postgres_dsn_invalid") from error


def validate_local_postgres_dsn(dsn: str, *, database_cidr: str) -> None:
    """Allow an unencrypted DSN only to the loopback-only job-scoped service."""
    if database_cidr != "127.0.0.1/32":
        raise WireGuardConfigError("local_postgres_cidr_must_be_loopback")
    if not isinstance(dsn, str) or not dsn or len(dsn) > 4096:
        raise WireGuardConfigError("postgres_dsn_invalid")
    try:
        parsed = urlsplit(dsn)
        if parsed.scheme not in {"postgres", "postgresql"}:
            raise WireGuardConfigError("postgres_dsn_must_use_loopback")
        if parsed.hostname != "127.0.0.1" or parsed.port != 5432:
            raise WireGuardConfigError("postgres_dsn_must_use_loopback")
        if parsed.path != "/m3_reference" or parsed.fragment or parsed.username is None:
            raise WireGuardConfigError("postgres_dsn_invalid")
        ssl_modes = parse_qs(parsed.query).get("sslmode", [])
        if ssl_modes != ["disable"]:
            raise WireGuardConfigError("local_postgres_tls_mode_invalid")
    except (ValueError, TypeError) as error:
        if isinstance(error, WireGuardConfigError):
            raise
        raise WireGuardConfigError("postgres_dsn_invalid") from error


def validate_internal_postgres_dsn(dsn: str, *, database_cidr: str) -> None:
    """Allow an unencrypted DSN only to the fixed PostgreSQL IP on the internal network."""
    if database_cidr != "172.30.0.2/32":
        raise WireGuardConfigError("internal_postgres_cidr_invalid")
    if not isinstance(dsn, str) or not dsn or len(dsn) > 4096:
        raise WireGuardConfigError("postgres_dsn_invalid")
    try:
        parsed = urlsplit(dsn)
        if parsed.scheme not in {"postgres", "postgresql"}:
            raise WireGuardConfigError("postgres_dsn_must_use_internal_service")
        if parsed.hostname != "172.30.0.2" or parsed.port != 5432:
            raise WireGuardConfigError("postgres_dsn_must_use_internal_service")
        if (
            parsed.path != "/m3_reference"
            or parsed.fragment
            or parsed.username != "m3_evaluator"
            or not parsed.password
        ):
            raise WireGuardConfigError("postgres_dsn_invalid")
        query = parse_qs(parsed.query)
        if set(query) != {"sslmode"} or query["sslmode"] != ["disable"]:
            raise WireGuardConfigError("internal_postgres_tls_mode_invalid")
    except (ValueError, TypeError) as error:
        if isinstance(error, WireGuardConfigError):
            raise
        raise WireGuardConfigError("postgres_dsn_invalid") from error
