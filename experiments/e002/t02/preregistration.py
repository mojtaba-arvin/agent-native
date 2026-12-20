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
