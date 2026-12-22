from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from preregistration import validate_bootstrap_seed


RANDOMIZATION_SEED = "00000000000000000000000000000001"


class BootstrapSeedValidationTests(unittest.TestCase):
    def test_accepts_distinct_unsigned_64_bit_integer(self):
        self.assertEqual(validate_bootstrap_seed(42, RANDOMIZATION_SEED), 42)

    def test_rejects_boolean(self):
        with self.assertRaisesRegex(ValueError, "unsigned_64_bit_integer"):
            validate_bootstrap_seed(True, RANDOMIZATION_SEED)

    def test_rejects_negative_and_overflow_values(self):
        for value in (-1, 2**64):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "unsigned_64_bit_integer"):
                    validate_bootstrap_seed(value, RANDOMIZATION_SEED)

    def test_rejects_string_instead_of_json_integer(self):
        with self.assertRaisesRegex(ValueError, "unsigned_64_bit_integer"):
            validate_bootstrap_seed("42", RANDOMIZATION_SEED)

    def test_rejects_malformed_randomization_seed(self):
        with self.assertRaisesRegex(ValueError, "randomization_seed_must_be_32_lowercase_hex_chars"):
            validate_bootstrap_seed(42, "not-a-seed")

    def test_rejects_reuse_of_randomization_seed(self):
        with self.assertRaisesRegex(ValueError, "distinct_from_randomization_seed"):
            validate_bootstrap_seed(1, RANDOMIZATION_SEED)


class StartupMeasurementTests(unittest.TestCase):
    def test_derives_startup_ms_from_monotonic_launch_and_readiness_timestamps(self):
        from preregistration import build_startup_measurement

        result = build_startup_measurement(1_000_000, 2_500_000)
        self.assertEqual(result["startup_ms"], 1.5)
        self.assertEqual(
            result["startup_measurement"],
            {
                "clock": "CLOCK_MONOTONIC",
                "start_monotonic_ns": 1_000_000,
                "ready_monotonic_ns": 2_500_000,
                "ready_probe": "GET /health returned a successful response",
            },
        )

    def test_rejects_missing_boolean_or_non_positive_start_timestamp(self):
        from preregistration import build_startup_measurement

        for value in (None, True, 0, -1, "100"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "startup_start_monotonic_ns_must_be_positive_integer"):
                    build_startup_measurement(value, 2_000_000)

    def test_rejects_boolean_non_integer_or_non_advancing_ready_timestamp(self):
        from preregistration import build_startup_measurement

        for value in (None, True, 1_000_000, 0, -1, "2000000"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "startup_ready_monotonic_ns_must_follow_start"):
                    build_startup_measurement(1_000_000, value)


if __name__ == "__main__":
    unittest.main()
