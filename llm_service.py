from __future__ import annotations

import sqlite3
from typing import Any

from bi_metadata import load_llm_private_config
from llm_client import chat_completion, test_connection


def chat_llm(
    connection: sqlite3.Connection,
    messages: list[dict[str, str]],
    *,
    max_tokens: int = 900,
    temperature: float = 0.2,
    timeout: int = 45,
    model_override: str = "",
    thinking_override: bool | None = None,
    reasoning_effort_override: str = "",
) -> dict[str, Any]:
    return chat_completion(
        load_llm_private_config(connection),
        messages,
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=timeout,
        model_override=model_override,
        thinking_override=thinking_override,
        reasoning_effort_override=reasoning_effort_override,
    )


def test_llm_connection(connection: sqlite3.Connection) -> dict[str, Any]:
    return test_connection(load_llm_private_config(connection))
