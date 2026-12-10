from __future__ import annotations

import json
import re
from typing import Any, Mapping
from urllib import error as urllib_error
from urllib import request as urllib_request


DEEPSEEK_PROVIDER = "deepseek"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_REASONING_EFFORT = "high"
DEFAULT_DEEPSEEK_THINKING = True


def parse_json_content(
    content: str,
    *,
    fallback: str = "empty",
    summary_limit: int = 1200,
) -> Any:
    text = str(content or "").strip()
    if not text:
        return {}
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    if fallback == "summary":
        return {"summary": text[:max(1, int(summary_limit))]}
    return {}


def chat_completion(
    config: Mapping[str, Any],
    messages: list[dict[str, str]],
    *,
    max_tokens: int = 900,
    temperature: float = 0.2,
    timeout: int = 45,
    model_override: str = "",
    thinking_override: bool | None = None,
    reasoning_effort_override: str = "",
) -> dict[str, Any]:
    api_key = str(config.get("apiKey") or "")
    if not api_key:
        raise ValueError("尚未配置 LLM API key")
    base_url = str(config.get("baseUrl") or DEEPSEEK_BASE_URL).rstrip("/")
    model = str(model_override or config.get("model") or "deepseek-chat")
    thinking = config.get("thinking", DEFAULT_DEEPSEEK_THINKING) if thinking_override is None else thinking_override
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "reasoning_effort": str(
            reasoning_effort_override or config.get("reasoningEffort") or DEFAULT_DEEPSEEK_REASONING_EFFORT
        ),
        "thinking": {"type": "enabled" if thinking else "disabled"},
    }
    request = urllib_request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with urllib_request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib_error.HTTPError as error:
        message = error.read().decode("utf-8", errors="replace")
        raise ValueError(f"LLM 调用失败：HTTP {error.code} {message[:300]}") from error
    except Exception as error:
        raise ValueError(f"LLM 调用失败：{error}") from error
    choices = payload.get("choices") if isinstance(payload, dict) else None
    message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    return {
        "ok": True,
        "provider": str(config.get("provider") or DEEPSEEK_PROVIDER),
        "model": model,
        "content": str(message.get("content") or ""),
        "usage": payload.get("usage", {}) if isinstance(payload, dict) else {},
    }


def test_connection(
    config: Mapping[str, Any],
    *,
    timeout: int = 30,
) -> dict[str, Any]:
    result = chat_completion(
        config,
        [
            {"role": "system", "content": "This is an ABCD LLM connection check. Reply only with OK."},
            {"role": "user", "content": "请回复 OK。"},
        ],
        max_tokens=32,
        temperature=0,
        timeout=timeout,
    )
    return {
        "ok": True,
        "provider": result["provider"],
        "model": result["model"],
        "responsePreview": str(result.get("content") or "")[:80],
        "usage": result.get("usage") or {},
    }
