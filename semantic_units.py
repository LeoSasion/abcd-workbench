from __future__ import annotations

import re
from typing import Any, Literal

from semantic_vocabulary import semantic_keywords


SemanticUnit = Literal[
    "currency",
    "count",
    "ratio",
    "percent",
    "date",
    "duration",
    "text",
    "identifier",
    "unknown",
]


UNIT_LABELS: dict[SemanticUnit, str] = {
    "currency": "金额",
    "count": "数量",
    "ratio": "比例（0-1）",
    "percent": "百分比",
    "date": "日期",
    "duration": "时长",
    "text": "文本",
    "identifier": "标识符",
    "unknown": "未识别",
}


def infer_field_unit(field_name: str, value_format: str = "") -> SemanticUnit:
    name = str(field_name or "").strip().lower()
    format_name = str(value_format or "").strip().lower()
    if format_name == "percent":
        return "ratio"
    if any(token.lower() in name for token in semantic_keywords("ratio")):
        return "ratio"
    if format_name == "currency" or any(token.lower() in name for token in semantic_keywords("amount")):
        return "currency"
    if any(token.lower() in name for token in semantic_keywords("quantity")):
        return "count"
    if any(token.lower() in name for token in semantic_keywords("time")):
        return "date"
    if any(token.lower() in name for token in semantic_keywords("duration")):
        return "duration"
    if any(token.lower() in name for token in (*semantic_keywords("identifier"), *semantic_keywords("uniqueIdentifier"))):
        return "identifier"
    return "unknown"


def _chinese_number(text: str) -> float | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        pass
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if raw == "十":
        return 10.0
    if "十" in raw:
        left, right = raw.split("十", 1)
        tens = digits.get(left, 1) if left else 1
        ones = digits.get(right, 0) if right else 0
        return float(tens * 10 + ones)
    if all(character in digits for character in raw):
        return float("".join(str(digits[character]) for character in raw))
    return None


def normalize_ratio_threshold(raw_value: str | float | int, *, explicit_percent: bool = False) -> dict[str, Any]:
    raw = str(raw_value).strip()
    chinese_percent = raw.startswith("百分之")
    percent = explicit_percent or chinese_percent or raw.endswith("%") or raw.endswith("％")
    numeric_text = raw.removeprefix("百分之").rstrip("%％").strip()
    numeric = _chinese_number(numeric_text)
    if numeric is None:
        raise ValueError(f"无法识别比例阈值：{raw_value}")
    internal = numeric / 100 if percent else numeric
    if percent and not 0 <= numeric <= 100:
        raise ValueError("百分比阈值必须在 0% 到 100% 之间")
    if not percent and not 0 <= internal <= 1:
        raise ValueError("比例内部值必须在 0 到 1 之间；如需输入百分数请加 %")
    return {
        "raw": raw,
        "internalValue": internal,
        "displayValue": f"{numeric:g}%" if percent else f"{internal:g}",
        "unit": "percent" if percent else "ratio",
    }


def extract_normalized_threshold(text: str) -> dict[str, Any] | None:
    source = str(text or "")
    chinese_match = re.search(r"百分之\s*([零一二两三四五六七八九十\d.]+)", source)
    if chinese_match:
        return normalize_ratio_threshold(chinese_match.group(1), explicit_percent=True)
    percent_match = re.search(r"(-?\d+(?:\.\d+)?)\s*[%％]", source)
    if percent_match:
        return normalize_ratio_threshold(percent_match.group(1), explicit_percent=True)
    return None


def infer_formula_unit(formula: str, field_units: dict[str, SemanticUnit] | None = None) -> SemanticUnit:
    text = str(formula or "").upper()
    units = field_units or {}
    if "SAFE_DIVIDE(" in text:
        return "ratio"
    referenced = re.findall(r"\[([^\]]+)\]", str(formula or ""))
    referenced_units = {units.get(field, infer_field_unit(field)) for field in referenced}
    referenced_units.discard("unknown")
    if len(referenced_units) == 1:
        return next(iter(referenced_units))
    if any(function in text for function in ("COUNT(", "COUNT_DISTINCT(")):
        return "count"
    return "unknown"


def validate_formula_units(
    formula: str,
    *,
    expected_unit: SemanticUnit | None = None,
    field_units: dict[str, SemanticUnit] | None = None,
) -> dict[str, Any]:
    inferred = infer_formula_unit(formula, field_units)
    errors: list[str] = []
    if expected_unit and expected_unit != "unknown":
        compatible = inferred == expected_unit or {inferred, expected_unit} == {"ratio", "percent"}
        if inferred != "unknown" and not compatible:
            errors.append(f"公式结果是{UNIT_LABELS[inferred]}，不能保存为{UNIT_LABELS[expected_unit]}")
    if inferred == "ratio":
        for match in re.finditer(r"(?:>=|<=|=|>|<)\s*(-?\d+(?:\.\d+)?)\b", str(formula or "")):
            value = float(match.group(1))
            if not 0 <= value <= 1:
                errors.append(f"比例公式比较值 {value:g} 超出 0-1；20% 应写为 0.2")
    if re.search(r"\bSUM\s*\(", str(formula or ""), flags=re.IGNORECASE) and inferred in {"identifier", "text", "date"}:
        errors.append(f"{UNIT_LABELS[inferred]}字段不能求和")
    return {"ok": not errors, "unit": inferred, "unitLabel": UNIT_LABELS[inferred], "errors": errors}


def require_formula_units(
    formula: str,
    *,
    expected_unit: SemanticUnit | None = None,
    field_units: dict[str, SemanticUnit] | None = None,
) -> dict[str, Any]:
    result = validate_formula_units(formula, expected_unit=expected_unit, field_units=field_units)
    if not result["ok"]:
        raise ValueError("；".join(result["errors"]))
    return result
