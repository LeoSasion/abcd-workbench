"""Per-plan accounting and conservative local routing. No shared state or prompt storage."""
from __future__ import annotations

import re
from time import perf_counter
from typing import Any

# A fast route is safe only if every part of the question is accounted for.
# Unknown words, comparisons, quoted literals and confirmations take the value path.
_PLAIN_WORDS = re.compile(
    r"(?:请帮我|帮我|请|给我|展示|查看|生成|新增一个|创建|添加|制作|一个|"
    r"柱状图|条形图|折线图|饼图|趋势图|统计|分组|汇总|求和|合计|平均值|"
    r"总和|排行榜|排行|排名|的|在|按|对|中|表|，|。|、|,|\s)+"
)


def plain_field_request(prompt: str, table: dict, fields: list[str]) -> bool:
    if not fields or not table:
        return False
    names = [str(table.get(k) or "") for k in ("name", "moduleKey", "tableKey")]
    labels = sorted(set(filter(None, [*names, *fields])), key=len, reverse=True)
    # Do not remove matching substrings inside unknown expressions and then
    # accidentally reassemble a valid instruction across the removed labels.
    parts = re.split("|".join(re.escape(f) for f in labels), prompt)
    return all(not part or _PLAIN_WORDS.fullmatch(part) for part in parts)


class PlanningMeter:
    def __init__(self):
        self.started = perf_counter()
        self.calls: list[dict] = []

    def invoke(self, stage: str, call, connection, messages: list[dict], **kwargs):
        record = {"stage": stage, "inputChars": sum(len(m["content"]) for m in messages), "ok": False}
        self.calls.append(record)
        started = perf_counter()
        try:
            result = call(connection, messages, **kwargs)
            record["ok"] = bool(str(result.get("content") or "").strip())
            usage = result.get("usage")
            if isinstance(usage, dict):
                for key, aliases in (
                    ("inputTokens", ("prompt_tokens", "input_tokens")),
                    ("outputTokens", ("completion_tokens", "output_tokens")),
                    ("cacheHits", ("prompt_cache_hit_tokens",)),
                ):
                    for alias in aliases:
                        value = usage.get(alias)
                        if type(value) is int and value >= 0:
                            record[key] = value
                            break
            return result
        finally:
            record["ms"] = round((perf_counter() - started) * 1000)

    def report(self, profiles=None) -> dict[str, Any]:
        return {
            "route": "local" if not self.calls else "model",
            "elapsedMs": round((perf_counter() - self.started) * 1000),
            "profileColumns": profiles.considered if profiles else 0,
            "groupedColumns": profiles.grouped if profiles else 0,
            "calls": self.calls,
        }
