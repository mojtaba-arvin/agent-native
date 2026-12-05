"""Unit tests for the physical lifecycle image's fail-closed identity checks."""
from __future__ import annotations

import unittest
from pathlib import Path

from runner import redact_sensitive_text, select_rust_test_binary, validate_image_identity


class ImageIdentityTests(unittest.TestCase):
    def test_redacts_tokens_hmac_keys_and_database_urls(self) -> None:
        raw = (
            "GH_TOKEN=ghp_supersecret "
            "AGENT_NATIVE_TOKEN_HMAC_KEY_HEX=abcdef012345 "
            "postgresql://postgres:dbpassword@127.0.0.1:5432/agent_native"
        )
        safe = redact_sensitive_text(raw)
        self.assertNotIn("ghp_supersecret", safe)
        self.assertNotIn("abcdef012345", safe)
        self.assertNotIn("dbpassword", safe)
        self.assertIn("GH_TOKEN=[REDACTED]", safe)
        self.assertIn("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX=[REDACTED]", safe)

    def test_selects_largest_rust_test_harness_once(self) -> None:
        small = Path("small")
        large = Path("large")
        self.assertEqual(select_rust_test_binary([(1, small), (104, large)]), large)

    def test_rejects_ambiguous_rust_test_harnesses(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            select_rust_test_binary([(104, Path("first")), (104, Path("second"))])

    def test_rejects_missing_rust_test_harness(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "missing"):
            select_rust_test_binary([])

    def test_accepts_exact_source_sha_and_digest_reference(self) -> None:
        validate_image_identity(
            "a" * 40,
            "ghcr.io/mojtaba-arvin/agent-native-e002-lifecycle@sha256:" + "b" * 64,
        )

    def test_rejects_short_source_sha(self) -> None:
        with self.assertRaisesRegex(ValueError, "source SHA"):
            validate_image_identity("abc", "ghcr.io/mojtaba-arvin/agent-native-e002-lifecycle@sha256:" + "b" * 64)

    def test_rejects_mutable_tag(self) -> None:
        with self.assertRaisesRegex(ValueError, "immutable image digest"):
            validate_image_identity("a" * 40, "ghcr.io/mojtaba-arvin/agent-native-e002-lifecycle:latest")

    def test_rejects_digest_for_another_image(self) -> None:
        with self.assertRaisesRegex(ValueError, "immutable image digest"):
            validate_image_identity("a" * 40, "ghcr.io/other/image@sha256:" + "b" * 64)


if __name__ == "__main__":
    unittest.main()
