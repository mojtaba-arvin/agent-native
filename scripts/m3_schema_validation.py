#!/usr/bin/env python3
"""Small fail-closed validator for the repository's constrained JSON schemas."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


class SchemaValidationError(ValueError):
    """Stable schema failure without echoing private document values."""


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "null":
        return value is None
    raise SchemaValidationError("schema_type_unsupported")


def validate_schema(instance: Any, schema: dict[str, Any], path: str = "$") -> None:
    expected_type = schema.get("type")
    if expected_type and not _matches_type(instance, expected_type):
        raise SchemaValidationError(f"schema_type_mismatch:{path}")
    if "const" in schema and instance != schema["const"]:
        raise SchemaValidationError(f"schema_constant_mismatch:{path}")
    if expected_type == "object":
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list):
            raise SchemaValidationError("schema_definition_invalid")
        missing = [key for key in required if key not in instance]
        if missing:
            raise SchemaValidationError(f"schema_required_property_missing:{path}")
        if schema.get("additionalProperties") is False:
            if set(instance) - set(properties):
                raise SchemaValidationError(f"schema_additional_property_forbidden:{path}")
        for key, child_schema in properties.items():
            if key in instance:
                validate_schema(instance[key], child_schema, f"{path}.{key}")
    if expected_type == "string":
        if "minLength" in schema and len(instance) < schema["minLength"]:
            raise SchemaValidationError(f"schema_string_too_short:{path}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            raise SchemaValidationError(f"schema_string_too_long:{path}")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], instance):
            raise SchemaValidationError(f"schema_pattern_mismatch:{path}")
    if expected_type in {"integer", "number"}:
        if "minimum" in schema and instance < schema["minimum"]:
            raise SchemaValidationError(f"schema_number_too_small:{path}")
        if "maximum" in schema and instance > schema["maximum"]:
            raise SchemaValidationError(f"schema_number_too_large:{path}")


def validate_document(document_path: str | Path, schema_path: str | Path) -> dict[str, Any]:
    try:
        document = json.loads(Path(document_path).read_text(encoding="utf-8"))
        schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SchemaValidationError("schema_document_unreadable") from error
    if not isinstance(schema, dict):
        raise SchemaValidationError("schema_definition_invalid")
    validate_schema(document, schema)
    return document
