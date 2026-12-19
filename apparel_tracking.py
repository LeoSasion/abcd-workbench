"""Evaluate optional targets and decline thresholds on one completed two-period review."""
from decimal import Decimal
from math import isfinite


_TARGETS = {"dailyNetSales": "netSalesAmount", "dailyNetQty": "netSalesQty"}
_THRESHOLDS = {"salesDropPct", "shopDropPct"}


def validate_rules(rules):
    if not isinstance(rules, dict) or rules.keys() - _TARGETS.keys() - _THRESHOLDS:
        raise ValueError("目标与预警仅支持日净销售额、日净销量和两项降幅阈值")
    for key, value in rules.items():
        limit = 100 if key in _THRESHOLDS else 999_999_999_999.99
        if (type(value) not in (int, float) or not 0 < value <= limit or not isfinite(value)
                or Decimal(str(value)).as_tuple().exponent < -2):
            raise ValueError(f"请输入大于 0 且不超过 {limit} 的数值，最多两位小数。留空可停用该项")


def _decline(current, previous, threshold):
    result = {"actual": current, "previous": previous, "threshold": threshold,
              "dropPct": None, "triggered": None}
    if current is not None and previous is not None and previous > 0:
        base = Decimal(str(previous))
        loss = (base - Decimal(str(current))) * 100
        result.update(dropPct=float(loss / base), triggered=loss >= Decimal(str(threshold)) * base)
    return result


def _delta(now, before, field):
    if now.get(field) is None or before.get(field) is None:
        return None
    return float(Decimal(str(now[field])) - Decimal(str(before[field])))


def evaluate(report, rules):
    """Compare before presentation rounding. Only matched shops with a positive base qualify."""
    validate_rules(rules)
    review = report["review"]
    current = report["metrics"] if review["hasActivity"] and not review.get("partialCurrent") else {}
    previous = report["previous"]["metrics"] if review["previousHasActivity"] and not review.get("partial") else {}
    targets = []
    result = {"targets": targets}
    for key, metric in _TARGETS.items():
        if key not in rules:
            continue
        goal = Decimal(str(rules[key])) * review["days"]
        actual = current.get(metric)
        row = {"metric": metric, "daily": rules[key], "goal": float(goal), "actual": actual,
               "difference": None, "attainment": None, "met": None}
        if actual is not None:
            amount = Decimal(str(actual))
            row.update(difference=float(amount - goal), attainment=float(amount * 100 / goal), met=amount >= goal)
        targets.append(row)
    if "salesDropPct" in rules:
        result["salesAlert"] = _decline(current.get("netSalesAmount"), previous.get("netSalesAmount"),
                                         rules["salesDropPct"])
    if "shopDropPct" in rules:
        now = report["metrics"]["channelSellThrough"]
        before = report["previous"]["metrics"]["channelSellThrough"]
        ids = now.keys() | before.keys()
        items = []
        comparable = 0
        for key in ids:
            a, b = now.get(key, {}), before.get(key, {})
            change = _decline(a.get("netSalesQty") if current else None,
                              b.get("netSalesQty") if previous else None, rules["shopDropPct"])
            if change["triggered"] is None:
                continue
            comparable += 1
            if change["triggered"]:
                loss = Decimal(str(change["previous"])) - Decimal(str(change["actual"]))
                items.append({**change, "id": key, "name": a.get("shopName") or key, "loss": float(loss),
                              "soldChange": _delta(a, b, "grossSalesQty"),
                              "returnChange": _delta(a, b, "returnedQty")})
        items.sort(key=lambda x: (-x["loss"], x["id"]))
        result["shopAlerts"] = {"threshold": rules["shopDropPct"], "comparable": comparable,
                                "excluded": len(ids) - comparable, "items": items}
    return result
