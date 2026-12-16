"""Provider-neutral telemetry normalization. Missing data remains unknown."""
from __future__ import annotations
import hashlib, json, math
from dataclasses import dataclass
from typing import Any, Mapping

class TelemetryError(ValueError):
    pass

@dataclass(frozen=True)
class Usage:
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    tool_calls: int | None
    retries: int | None
    interventions: int | None
    raw_sha256: str
    def as_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens if self.input_tokens is not None and self.output_tokens is not None else None,
            "cost_usd": self.cost_usd, "tool_calls": self.tool_calls,
            "retries": self.retries, "interventions": self.interventions,
            "raw_sha256": self.raw_sha256,
        }

def _integer(value: Any, field: str) -> int | None:
    if value is None: return None
    if type(value) is not int or value < 0: raise TelemetryError(f"invalid_{field}")
    return value

def _number(value: Any, field: str) -> float | None:
    if value is None: return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise TelemetryError(f"invalid_{field}")
    return float(value)

def _digest(record: Mapping[str, Any]) -> str:
    try: raw = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except (TypeError, ValueError) as error: raise TelemetryError("provider_record_not_json_safe") from error
    return hashlib.sha256(raw).hexdigest()

def normalize_usage(record: Mapping[str, Any], *, input_tokens="input_tokens", output_tokens="output_tokens", cost="cost_usd", tool_calls="tool_calls", retries="retries", interventions="interventions", _raw_record: Mapping[str, Any] | None = None) -> Usage:
    if not isinstance(record, Mapping): raise TelemetryError("provider_record_must_be_object")
    return Usage(_integer(record.get(input_tokens), "input_tokens"), _integer(record.get(output_tokens), "output_tokens"), _number(record.get(cost), "cost_usd"), _integer(record.get(tool_calls), "tool_calls"), _integer(record.get(retries), "retries"), _integer(record.get(interventions), "interventions"), _digest(_raw_record if _raw_record is not None else record))

def normalize_openai_compatible(record: Mapping[str, Any]) -> Usage:
    usage = record.get("usage")
    if usage is not None and not isinstance(usage, Mapping): raise TelemetryError("invalid_usage_object")
    usage = usage or {}
    for canonical, provider in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
        direct = record.get(canonical)
        nested = usage.get(provider)
        if direct is not None and nested is not None and direct != nested:
            raise TelemetryError(f"contradictory_{canonical}")
    return normalize_usage({"input_tokens": usage.get("prompt_tokens", record.get("input_tokens")), "output_tokens": usage.get("completion_tokens", record.get("output_tokens")), "cost_usd": record.get("cost_usd"), "tool_calls": record.get("tool_calls"), "retries": record.get("retries"), "interventions": record.get("interventions")}, _raw_record=record)

def normalize_ollama(record: Mapping[str, Any]) -> Usage:
    return normalize_usage({"input_tokens": record.get("prompt_eval_count"), "output_tokens": record.get("eval_count"), "cost_usd": record.get("cost_usd"), "tool_calls": record.get("tool_calls"), "retries": record.get("retries"), "interventions": record.get("interventions")}, _raw_record=record)


def preserve_raw_trace(source, destination, *, max_bytes: int = 64 * 1024 * 1024) -> dict[str, Any]:
    """Copy raw trace bytes exactly to a create-once evidence file."""
    from pathlib import Path
    source_path, destination_path = Path(source), Path(destination)
    if source_path.is_symlink() or destination_path.is_symlink():
        raise TelemetryError("raw_trace_symlink_forbidden")
    try:
        raw = source_path.read_bytes()
    except OSError as error:
        raise TelemetryError("raw_trace_unavailable") from error
    if len(raw) > max_bytes:
        raise TelemetryError("raw_trace_too_large")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination_path.open("xb") as stream:
            stream.write(raw)
            stream.flush()
    except FileExistsError as error:
        raise TelemetryError("raw_trace_destination_exists") from error
    except OSError as error:
        raise TelemetryError("raw_trace_preservation_failed") from error
    if __import__("os").name == "posix":
        destination_path.chmod(0o600)
    return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "path": str(destination_path)}
