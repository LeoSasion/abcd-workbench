"""JSON policies for persisted workspace values."""

import json
from collections.abc import Container, Iterator
from typing import Any


def encode_compact_stored_json(value: Any) -> str:
    """Write compact JSON in insertion order with string fallback for unsupported values."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def decode_stored_json(value: Any) -> Any:
    if not isinstance(value, (str, bytes, bytearray)):
        raise TypeError("持久化 JSON 必须是字符串")
    return json.loads(value)


def decode_json_or_default(value: Any, default: Any) -> Any:
    try:
        return json.loads(value or "")
    except (json.JSONDecodeError, TypeError):
        return default


def decode_coerced_json_or_default(value: Any, default: Any) -> Any:
    """Decode legacy values through their string form, preserving explicit JSON null."""
    try:
        return json.loads(str(value or ""))
    except (TypeError, ValueError):
        return default


def decode_coerced_json_object_or_empty(value: Any) -> dict[str, Any]:
    decoded = decode_coerced_json_or_default(value, None)
    return decoded if isinstance(decoded, dict) else {}


def decode_nonnull_json_or_default(value: Any, default: Any) -> Any:
    decoded = decode_json_or_default(value, None)
    return default if decoded is None else decoded


def decode_json_object_or_empty(value: Any) -> dict[str, Any]:
    try:
        decoded = json.loads(value or "{}")
    except json.JSONDecodeError:
        return {}
    return decoded if isinstance(decoded, dict) else {}


def decode_json_array_or_empty(value: Any) -> list[Any]:
    try:
        decoded = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    return decoded if isinstance(decoded, list) else []


def iter_matching_json_strings(value: Any, targets: Container[str]) -> Iterator[str]:
    """Yield matching complete string values in nested JSON objects and arrays."""
    if isinstance(value, dict):
        for item in value.values():
            yield from iter_matching_json_strings(item, targets)
    elif isinstance(value, list):
        for item in value:
            yield from iter_matching_json_strings(item, targets)
    elif isinstance(value, str) and value in targets:
        yield value


def contains_any_json_string(value: Any, targets: set[str]) -> bool:
    return next(iter_matching_json_strings(value, targets), None) is not None
