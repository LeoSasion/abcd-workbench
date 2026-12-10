"""Stable compact JSON representation for persisted values and digest inputs."""

import hashlib
import json
from typing import Any, Callable


def compact_sorted_json(
    value: Any, *, default: Callable[[Any], Any] | None = None, allow_nan: bool = True,
) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=default, allow_nan=allow_nan,
    )


def sha256_compact_sorted_json(
    value: Any, *, default: Callable[[Any], Any] | None = None, allow_nan: bool = True,
) -> str:
    encoded = compact_sorted_json(value, default=default, allow_nan=allow_nan).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
