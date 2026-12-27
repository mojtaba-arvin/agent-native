from __future__ import annotations

import unittest

try:
    from .wireguard_config import (
        WireGuardConfigError,
        validate_internal_postgres_dsn,
        validate_postgres_dsn_route,
        validate_wireguard_config,
    )
except ImportError:
    from wireguard_config import (
        WireGuardConfigError,
        validate_postgres_dsn_route,
        validate_wireguard_config,
    )


PRIVATE_KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
VALID_CONFIG = f"""[Interface]
PrivateKey = {PRIVATE_KEY}
Address = 10.77.0.2/32
MTU = 1420

[Peer]
PublicKey = {PRIVATE_KEY}
Endpoint = 198.51.100.10:51820
AllowedIPs = 10.77.0.10/32
PersistentKeepalive = 25
"""


class WireGuardConfigTests(unittest.TestCase):
    def test_accepts_single_private_database_route(self):
        route = validate_wireguard_config(
            VALID_CONFIG, database_cidr="10.77.0.10/32"
        )
        self.assertEqual(route.interface_address, "10.77.0.2/32")
        self.assertEqual(route.database_cidr, "10.77.0.10/32")
        self.assertEqual(route.endpoint_host, "198.51.100.10")
        self.assertEqual(route.endpoint_port, 51820)

    def test_rejects_full_tunnel_and_multiple_routes(self):
        full_tunnel = VALID_CONFIG.replace(
            "10.77.0.10/32", "0.0.0.0/0"
        )
        multiple_routes = VALID_CONFIG.replace(
            "10.77.0.10/32", "10.77.0.10/32,10.88.0.0/24"
        )
        for config in (full_tunnel, multiple_routes):
            with self.subTest(config=config), self.assertRaises(WireGuardConfigError):
                validate_wireguard_config(config, database_cidr="10.77.0.10/32")

    def test_rejects_public_route_and_database_cidr_mismatch(self):
        public_route = VALID_CONFIG.replace(
            "10.77.0.10/32", "8.8.8.8/32"
        )
        mismatch = VALID_CONFIG.replace(
            "10.77.0.10/32", "10.77.0.11/32"
        )
        for config, cidr in (
            (public_route, "8.8.8.8/32"),
            (mismatch, "10.77.0.10/32"),
        ):
            with self.subTest(config=config), self.assertRaises(WireGuardConfigError):
                validate_wireguard_config(config, database_cidr=cidr)

    def test_rejects_shell_hooks_unknown_settings_and_multiple_peers(self):
        hook = VALID_CONFIG.replace(
            "MTU = 1420", "PostUp = curl https://example.invalid"
        )
        second_peer = VALID_CONFIG + "\n[Peer]\nPublicKey = " + PRIVATE_KEY + "\n"
        unknown = VALID_CONFIG.replace("MTU = 1420", "DNS = 8.8.8.8")
        for config in (hook, second_peer, unknown):
            with self.subTest(config=config), self.assertRaises(WireGuardConfigError):
                validate_wireguard_config(config, database_cidr="10.77.0.10/32")

    def test_rejects_invalid_keys_and_addresses(self):
        invalid_key = VALID_CONFIG.replace(PRIVATE_KEY, "not-a-key", 1)
        invalid_address = VALID_CONFIG.replace("10.77.0.2/32", "192.0.2.2/32")
        for config in (invalid_key, invalid_address):
            with self.subTest(config=config), self.assertRaises(WireGuardConfigError):
                validate_wireguard_config(config, database_cidr="10.77.0.10/32")

    def test_requires_a_private_ip_literal_postgres_host(self):
        validate_postgres_dsn_route(
            "postgresql://evaluator:private@10.77.0.10:5432/m3?sslmode=verify-full",
            database_cidr="10.77.0.10/32",
        )
        for dsn in (
            "postgresql://evaluator:private@db.internal:5432/m3",
            "postgresql://evaluator:private@8.8.8.8:5432/m3",
            "postgresql://evaluator:private@10.77.0.10:5432/m3?sslmode=disable",
        ):
            with self.subTest(dsn=dsn), self.assertRaises(WireGuardConfigError):
                validate_postgres_dsn_route(
                    dsn, database_cidr="10.77.0.10/32"
                )

    def test_internal_postgres_dsn_is_bound_to_fixed_service_ip(self):
        valid = "postgresql://m3_evaluator:ephemeral@172.30.0.2:5432/m3_reference?sslmode=disable"
        validate_internal_postgres_dsn(valid, database_cidr="172.30.0.2/32")
        with self.assertRaisesRegex(WireGuardConfigError, "postgres_dsn_must_use_internal_service"):
            validate_internal_postgres_dsn(
                valid.replace("172.30.0.2", "172.30.0.3"),
                database_cidr="172.30.0.2/32",
            )
        with self.assertRaisesRegex(WireGuardConfigError, "internal_postgres_tls_mode_invalid"):
            validate_internal_postgres_dsn(
                valid.replace("sslmode=disable", "sslmode=require"),
                database_cidr="172.30.0.2/32",
            )
        with self.assertRaisesRegex(WireGuardConfigError, "internal_postgres_cidr_invalid"):
            validate_internal_postgres_dsn(valid, database_cidr="172.30.0.0/28")

    def test_rejects_invalid_or_missing_config(self):
        for config in ("", None, "not a wireguard config"):
            with self.subTest(config=config), self.assertRaises(WireGuardConfigError):
                validate_wireguard_config(config, database_cidr="10.77.0.10/32")


if __name__ == "__main__":
    unittest.main()
