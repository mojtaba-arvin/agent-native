"""Unit tests for the physical lifecycle image's fail-closed identity checks."""
from __future__ import annotations

import unittest

from runner import select_rust_test_binary, validate_image_identity


class ImageIdentityTests(unittest.TestCase):
    def test_selects_largest_rust_test_harness_once(self) -> None:
        small = __import__("pathlib").Path("small")
        large = __import__("pathlib").Path("large")
        self.assertEqual(select_rust_test_binary([(1, small), (104, large)]), large)

    def test_rejects_ambiguous_rust_test_harnesses(self) -> None:
        from pathlib import Path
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
