"""Safe, provider-neutral exception-code extraction for evaluator boundaries."""
from __future__ import annotations

import re
from typing import Type


def safe_error_code(
    error: BaseException,
    stable_exception_types: tuple[Type[BaseException], ...] = (),
) -> str:
    """Return a bounded stable code without leaking arbitrary exception details."""
    if stable_exception_types and isinstance(error, stable_exception_types):
        return str(error)
    if isinstance(error, RuntimeError) and re.fullmatch(
        r"[a-z][a-z0-9_]{2,119}", str(error)
    ):
        return str(error)
    return type(error).__name__
