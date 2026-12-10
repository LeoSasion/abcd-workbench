"""Type-specific, bounded analysis of values already read by manual field profiling."""
import math
import re
from collections import Counter
from datetime import datetime
from statistics import mean


def numeric_value(value: str) -> float | None:
    try:
        result = float(value.strip().replace(",", "").lstrip("￥¥$"))
        return result if math.isfinite(result) else None
    except ValueError:
        return None


def date_value(value: str) -> datetime | None:
    text = value.strip().replace("/", "-")
    if not re.match(r"^\d{4}-\d{1,2}-\d{1,2}(?:$|[ T])", text):
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def analyze_profile(profile: dict, samples: list[str], exact_distinct: int, role: str = "", declared_type: str = "") -> dict:
    field = profile["field"]
    numeric, dates = [], []
    kind = {"measure": "number", "time": "time", "identifier": "identifier",
            "dimension": "category", "status": "category", "text": "text"}.get(role)
    if not kind:
        if declared_type in {"date", "datetime", "time"}:
            kind = "time"
        elif re.search(r"编号|编码|单号|号码|(?:^|[_\s-])(?:id|uuid|sku|spu)$", field, re.I):
            kind = "identifier"
        elif declared_type in {"boolean", "bool", "select"}:
            kind = "category"
        elif declared_type in {"number", "numeric", "currency", "percent"}:
            kind = "number"
        elif declared_type in {"text", "string"}:
            kind = "category" if profile["groupable"] else "text"
        elif samples and len(dates := [value for text in samples if (value := date_value(text)) is not None]) / len(samples) >= 0.75:
            kind = "time"
        elif samples and len(numeric := [value for text in samples if (value := numeric_value(text)) is not None]) / len(samples) >= 0.75:
            kind = "number"
        else:
            kind = "category" if profile["groupable"] else "text"
    labels = {"number": "数值字段", "time": "时间字段", "identifier": "标识字段", "category": "分类字段", "text": "文本字段"}
    sampled = f"前 {len(samples)} 个非空值（非随机样本）"
    result = {"kind": kind, "label": labels[kind], "stats": [],
              "distribution": {"title": "取值分布", "basis": "全表非空值 · 最多 8 项", "items": []},
              "details": {"title": "字段概况", "basis": sampled, "items": []}, "advice": []}

    def display(value):
        if value is None:
            return "—"
        if isinstance(value, float):
            return f"{value:,.6g}" if math.isfinite(value) else "—"
        return str(value)

    def stat(label, value, basis="全表"):
        result["stats"].append({"label": label, "value": display(value), "hint": basis})

    def detail(label, value):
        result["details"]["items"].append({"label": label, "value": display(value)})

    def percentage(numerator, denominator):
        return f"{numerator / denominator:.2%}" if denominator else "—"

    non_empty = profile["nonEmptyCount"]
    stat("非空行数", non_empty)
    stat("空值率", percentage(profile["emptyCount"], profile["rowCount"]))
    stat("唯一值", exact_distinct)
    top = profile["values"]
    distribution = result["distribution"]
    distribution["items"] = [{"label": item["value"], "count": item["count"]} for item in top]
    if kind == "number":
        if not numeric:
            numeric = [value for text in samples if (value := numeric_value(text)) is not None]
        numeric.sort()

        def quantile(percentile):
            if not numeric:
                return None
            position = (len(numeric) - 1) * percentile
            index = int(position)
            lower, upper = numeric[index], numeric[min(index + 1, len(numeric) - 1)]
            return lower * (1 - position + index) + upper * (position - index)

        stat("可解析数值", percentage(len(numeric), len(samples)), sampled)
        stat("均值", mean(numeric) if numeric else None, sampled)
        stat("中位数", quantile(0.5), sampled)
        result["details"]["title"] = "数值范围与分位数"
        for label, value in [("最小值", numeric[0] if numeric else None), ("最大值", numeric[-1] if numeric else None),
                             ("P75", quantile(0.75)), ("P95", quantile(0.95)),
                             ("零值数", numeric.count(0)), ("负值数", sum(value < 0 for value in numeric))]:
            detail(label, value)
        distribution.update(title="数值分布", basis=sampled, items=[])
        if numeric:
            low, high = numeric[0], numeric[-1]
            if low == high:
                distribution["items"] = [{"label": display(low), "count": len(numeric)}]
            else:
                # Normalize before subtracting to keep finite extreme values out of overflow.
                scale = max(abs(low), abs(high), 1)
                width = (high / scale - low / scale) / 7
                if width == 0:
                    distribution["items"] = [{"label": f"{display(low)}–{display(high)}", "count": len(numeric)}]
                else:
                    counts = Counter(min(6, int((value / scale - low / scale) / width)) for value in numeric)
                    distribution["items"] = [{"label": f"{display((low / scale + width * i) * scale)}–{display(high if i == 6 else (low / scale + width * (i + 1)) * scale)}", "count": counts[i]} for i in range(7)]
        result["advice"] = ["核对单位后用于指标；均值、分位数和分布仅描述非随机样本，不代表全表。"]
    elif kind == "time":
        if not dates:
            dates = [value for text in samples if (value := date_value(text)) is not None]
        stat("日期解析成功率", percentage(len(dates), len(samples)), sampled)
        stat("最早日期", min(dates).isoformat(sep=" ") if dates else None, sampled)
        stat("最晚日期", max(dates).isoformat(sep=" ") if dates else None, sampled)
        months = Counter(value.strftime("%Y-%m") for value in dates)
        distribution.update(title="月份分布", basis=sampled + " · 最早 8 个月", items=[{"label": month, "count": months[month]} for month in sorted(months)[:8]])
        result["details"]["title"] = "时间质量"
        detail("无法解析", len(samples) - len(dates))
        detail("覆盖月份", len(months))
        detail("日期格式", "YYYY-MM-DD / ISO 日期时间；其他格式需核对")
        result["advice"] = ["用于趋势与时间筛选；覆盖范围仅来自样本，月份缺失不等于业务断档。保留原始时区的当地时间。"]
    elif kind == "identifier":
        stat("唯一率", percentage(exact_distinct, non_empty))
        stat("额外重复行", non_empty - exact_distinct)
        stat("候选键检查", "非空且唯一" if non_empty and non_empty == profile["rowCount"] == exact_distinct else "需复核")
        distribution.update(title="重复键", items=[item for item in distribution["items"] if item["count"] > 1])
        result["details"]["title"] = "关联键质量"
        result["details"]["basis"] = "全表"
        detail("判定依据", "唯一率 = 唯一值 / 非空行数")
        detail("重复口径", "额外重复行 = 非空行数 − 唯一值")
        result["advice"] = ["编号用于匹配，不做均值或分位数；保留前导零。唯一也不代表可直接关联，仍需核对另一张表。"]
    elif kind == "category":
        stat("首位类别占比", percentage(top[0]["count"] if top else 0, non_empty))
        stat("前三类别占比", percentage(sum(item["count"] for item in top[:3]), non_empty))
        stat("其他类别行数", non_empty - sum(item["count"] for item in top))
        result["details"].update(title="类别集中度", basis="全表非空值")
        detail("首位类别", top[0]["value"] if top else None)
        detail("类别数", exact_distinct)
        result["advice"] = ["关注类别占比和集中度；状态码即使是数字也不做均值。未配置允许值时，不将低频类别判为异常。"]
    else:
        lengths = [len(value) for value in samples]
        stat("平均字符数", mean(lengths) if lengths else None, sampled)
        stat("最短字符数", min(lengths) if lengths else None, sampled)
        stat("最长字符数", max(lengths) if lengths else None, sampled)
        distribution.update(title="重复文本", items=[item for item in distribution["items"] if item["count"] > 1])
        result["details"]["title"] = "文本质量"
        detail("首尾含空白", sum(value != value.strip() for value in samples))
        detail("包含换行", sum("\n" in value or "\r" in value for value in samples))
        result["advice"] = ["用于明细检索，关注长度、重复内容与格式；不因文本较长或低频就判为异常。"]
    if not non_empty:
        result["advice"] = ["字段全为空，暂无有效值可供类型和分布判断；请先核对数据来源。"]
    return result
