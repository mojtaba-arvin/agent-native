"""Unit tests for the physical lifecycle image's fail-closed identity checks."""
from __future__ import annotations

import unittest

from runner import validate_image_identity


class ImageIdentityTests(unittest.TestCase):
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
