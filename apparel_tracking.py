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


def _decline(current, previous, threshold, *, coverage_changed):
    result = {"actual": current, "previous": previous, "threshold": threshold,
              "dropPct": None, "triggered": None}
    if not coverage_changed and current is not None and previous is not None and previous > 0:
        base = Decimal(str(previous))
        loss = (base - Decimal(str(current))) * 100
        result.update(dropPct=float(loss / base), triggered=loss >= Decimal(str(threshold)) * base)
    return result


def _delta(now, before, field):
    if now.get(field) is None or before.get(field) is None:
        return None
    return float(Decimal(str(now[field])) - Decimal(str(before[field])))


def shop_comparisons(report, evidence, comparable):
    """One row per store, including inventory-only stores and non-ranked stores."""
    now = report["metrics"]["channelSellThrough"]
    before = report["previous"]["metrics"]["channelSellThrough"]
    review = report["review"]
    gap = review.get("shopPause") or ("两期店铺范围不同" if review.get("shopCoverageChanged") else
                                      "交易日期覆盖不足" if review.get("partial") else "")
    rows = []
    for key in sorted(now.keys() | before.keys()):
        a, b = now.get(key, {}), before.get(key, {})
        item = evidence.get(key, {})
        current, prior = a.get("netSalesQty"), b.get("netSalesQty")
        d1, d0 = item.get("currentDays", 0), item.get("priorDays", 0)
        reason = gap
        if not gap:
            if current is None or prior is None:
                reason = ("两期" if current is prior else "本期" if current is None else "前期") + "缺少交易"
            elif not comparable:
                reason = "指标暂不可比"
            elif (current, prior) != (item.get("current"), item.get("prior")):
                reason = "净销量依据待核对"
            elif not item.get("comparable") or d1 != review["days"] or d0 != review["days"]:
                reason = item.get("reason") or "日期覆盖不全"
        delta = None if reason else _delta(a, b, "netSalesQty")
        rate = None
        rate_reason = reason
        if delta is not None and prior > 0:
            base = Decimal(str(prior))
            rate = float((Decimal(str(current)) - base) * 100 / base)
        elif not reason:
            rate_reason = "前期净销量为零" if prior == 0 else "前期净销量为负"
        rows.append(dict(id=key, current=current, prior=prior, currentDays=d1, priorDays=d0,
                         comparable=not reason, reason=reason, delta=delta, rate=rate, rateReason=rate_reason,
                         objectCoverageDigest=item.get("shopCoverageDigest"),
                         soldChange=None if reason else _delta(a, b, "grossSalesQty"),
                         returnChange=None if reason else _delta(a, b, "returnedQty")))
    return rows


def evaluate(report, rules):
    """Compare before presentation rounding. Only matched shops with a positive base qualify."""
    validate_rules(rules)
    review = report["review"]
    coverage_changed = review.get("shopCoverageChanged", False)
    pauses = review.get("pauses", {})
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
        if actual is not None and not coverage_changed and metric not in pauses:
            amount = Decimal(str(actual))
            row.update(difference=float(amount - goal), attainment=float(amount * 100 / goal), met=amount >= goal)
        targets.append(row)
    if "salesDropPct" in rules:
        result["salesAlert"] = _decline(current.get("netSalesAmount"), previous.get("netSalesAmount"),
                                         rules["salesDropPct"],
                                         coverage_changed=coverage_changed or "netSalesAmount" in pauses)
    if "shopDropPct" in rules:
        now = report["metrics"]["channelSellThrough"]
        before = report["previous"]["metrics"]["channelSellThrough"]
        ids = now.keys() | before.keys()
        items = []
        comparable = 0
        for row in report.get("shopComparisons", ()):
            if not row["comparable"] or not current or not previous:
                continue
            key = row["id"]
            change = _decline(row["current"], row["prior"], rules["shopDropPct"],
                              coverage_changed=coverage_changed)
            if change["triggered"] is None:
                continue
            comparable += 1
            if change["triggered"]:
                items.append({**change, "id": key, "name": now[key].get("shopName") or key, "loss": -row["delta"],
                              "soldChange": row["soldChange"], "returnChange": row["returnChange"]})
        items.sort(key=lambda x: (-x["loss"], x["id"]))
        result["shopAlerts"] = {"threshold": rules["shopDropPct"], "comparable": comparable,
                                "excluded": len(ids) - comparable, "items": items}
    return result
