"""Validation helpers for immutable T02 preregistration inputs."""
from __future__ import annotations

import re


def validate_bootstrap_seed(value: object, randomization_seed: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= (2**64 - 1):
        raise ValueError("bootstrap_seed_must_be_an_unsigned_64_bit_integer")
    if not re.fullmatch(r"[0-9a-f]{32}", randomization_seed):
        raise ValueError("randomization_seed_must_be_32_lowercase_hex_chars")
    if value == int(randomization_seed, 16):
        raise ValueError("bootstrap_seed_must_be_distinct_from_randomization_seed")
    return value



def build_startup_measurement(start_monotonic_ns: object, ready_monotonic_ns: object) -> dict[str, object]:
    """Build decision-grade startup evidence from the exact monotonic launch/readiness gate."""
    if (
        isinstance(start_monotonic_ns, bool)
        or not isinstance(start_monotonic_ns, int)
        or start_monotonic_ns <= 0
    ):
        raise ValueError("startup_start_monotonic_ns_must_be_positive_integer")
    if (
        isinstance(ready_monotonic_ns, bool)
        or not isinstance(ready_monotonic_ns, int)
        or ready_monotonic_ns <= start_monotonic_ns
    ):
        raise ValueError("startup_ready_monotonic_ns_must_follow_start")
    return {
        "startup_ms": (ready_monotonic_ns - start_monotonic_ns) / 1_000_000,
        "startup_measurement": {
            "clock": "CLOCK_MONOTONIC",
            "start_monotonic_ns": start_monotonic_ns,
            "ready_monotonic_ns": ready_monotonic_ns,
            "ready_probe": "GET /health returned a successful response",
        },
    }
