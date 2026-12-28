"""Immutable review baselines with optional notes and explicitly confirmed check-ins."""
from datetime import date, timedelta
import re

from apparel_review_plan import _digest


def validate_entry(entry, earliest):
    """User-authored fields never replace anything from the server's signed offer."""
    if not isinstance(entry, dict) or not entry or entry.keys() - {"note", "goal", "reviewDate"}:
        raise ValueError("请仅填写行动说明、预期目标和计划复查日")
    for key, label, limit in (("note", "行动说明", 240), ("goal", "预期目标", 100)):
        if key not in entry:
            continue
        value = entry[key]
        if (not isinstance(value, str) or not value or len(value) > limit or value != value.strip()
                or re.search(r"[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]", value)):
            raise ValueError(f"{label}请填写 1 至 {limit} 个字符的单行文字")
    if "reviewDate" in entry:
        try:
            day = date.fromisoformat(entry["reviewDate"])
            if str(day) != entry["reviewDate"] or day < date.fromisoformat(earliest):
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError("计划复查日不能早于登记后的首个完整统计期结束次日") from None
    return entry


def baseline(item):
    """A pending task keeps its original dates and value after the action is confirmed."""
    return {**item, **item["execution"]} if item.get("execution") else item


def next_review(item):
    points = item.get("observations")
    if points:
        return points[-1]["nextReview"]
    anchor = baseline(item)
    return anchor.get("reviewDate") or anchor.get("due")


def scheduled_result(item, result):
    """Never treat a partial repeat period or an unperformed task as an action's result."""
    item = baseline(item)
    due, points = next_review(item), item.get("observations")
    reviewed_today = points and points[-1]["checked"] == result["checked"]
    if reviewed_today:
        # A later correction can change today's calculation, never today's
        # confirmed observation or the judgment saved when closing it.
        return {k: v for k, v in points[-1].items() if k != "nextReview"}
    if (due and result["checked"] < due
            and item.get("lagDays") == 0 and item.get("clean") is True):
        return {**result, "awaitingReview": True, "comparable": False, "current": None, "change": None,
                "outcome": "等待下一完整复查期" if points else "等待计划复查日"}
    if not item.get("method") and result["comparable"]:
        return {**result, "outcome": "仅观察数值 · 未记录行动"}
    return result


def can_observe(item, result):
    """Each confirmed point covers a complete, non-overlapping post-action window."""
    try:
        item = baseline(item)
        today = date.fromisoformat(result["checked"])
        days = item["days"]
        first = today - timedelta(days=days)
        recorded = date.fromisoformat(item["recorded"])
        return (days in (1, 7) and bool(item.get("method")) and item.get("lagDays") == 0 and item.get("clean") is True
                and bool(item.get("shopCoverageDigest")) and first > recorded
                and item["start"] == str(recorded - timedelta(days=days))
                and item["end"] == str(recorded - timedelta(days=1))
                and result["startDate"] == str(first) and result["endDate"] == str(today - timedelta(days=1))
                and today >= date.fromisoformat(next_review(item)))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def signable(item, result):
    # The notes and all previous points are covered by a digest. Do not echo them
    # in every action ticket, or trust copies returned by the browser on close.
    summary = {k: v for k, v in item.items() if k not in ("note", "goal", "observations")}
    return dict(**summary, **result, recordDigest=_digest(item), nextReview=next_review(item))


def following_review(item, result):
    return str(date.fromisoformat(result["checked"]) + timedelta(days=item["days"]))


def update(item, ticket_item, *, observe):
    if ticket_item.get("recordDigest") != _digest(item):
        raise ValueError("跟进记录已变化，请重新计算")
    point = {k: ticket_item[k] for k in (
        "startDate", "endDate", "checked", "comparable", "current", "change", "outcome", "currentObjectName"
    ) if k in ticket_item}
    if not observe:
        point.update({k: ticket_item[k] for k in ("basisIssue", "changedBase", "basisVerified", "revisedComparison")
                      if k in ticket_item})
        return {**item, **point, "nextReview": next_review(item),
                **({"awaitingReview": True} if ticket_item.get("awaitingReview") else {})}
    if not can_observe(item, point):
        raise ValueError("请等到下一个完整复查期再记录")
    point["nextReview"] = following_review(item, point)
    return {**item, "observations": [*item.get("observations", []), point]}
