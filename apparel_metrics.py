"""Read-only operating metrics for the seven-table apparel export contract."""
from datetime import date, timedelta
from decimal import Decimal

from relationship_tools import RELATIONSHIP_REFERENCE_TABLES, relationship_table_keys
from sqlite_helpers import quote_identifier, table_columns
from workspace_schema import PRODUCT_METADATA_TABLES


# The first column of each projection is its stable row key. No request can
# supply a column, expression, predicate, or unregistered table name.
REQUIRED_COLUMNS = {
    "skuMaster": ("sku_id", "i_id", "properties_value", "item_type", "enabled", "created"),
    "salesOutboundHeader": ("io_id", "shop_id", "shop_name", "wms_co_id", "type", "status", "modified", "is_delivery"),
    "salesOutboundItem": ("ioi_id", "io_id", "outer_oi_id", "sku_id", "qty", "amount", "cost_amount"),
    "aftersalesHeader": ("as_id", "shop_id", "status", "type", "modified"),
    "aftersalesItem": ("asi_id", "as_id", "outer_oi_id", "sku_id", "qty", "actual_refund"),
    "inventoryMovement": ("ioi_id", "sku_id", "wms_co_id", "shop_id", "source_shop_id", "target_shop_id",
                          "type", "io", "status", "modified", "qty", "is_external_valid"),
    "inventorySnapshot": ("snapshot_id", "snapshot_date", "sku_id", "wms_co_id", "status", "qty", "cost_amount", "currency"),
}
_FLAGS = {"enabled", "is_delivery", "is_external_valid"}
_NUMBERS = {"qty", "amount", "cost_amount", "actual_refund"}
_DATES = {"created", "modified", "snapshot_date"}
_DATE_BOUNDS = "BETWEEN DATE '0001-01-01' AND DATE '9999-12-31'"
_PADDING = r"^[[:space:]\p{Z}]+|[[:space:]\p{Z}]+$"
ROLE_LABELS = {
    "skuMaster": "SKU 主数据", "salesOutboundHeader": "销售出库单头", "salesOutboundItem": "销售出库明细",
    "aftersalesHeader": "售后单头", "aftersalesItem": "售后明细",
    "inventoryMovement": "库存变动", "inventorySnapshot": "库存快照",
}


def _date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (TypeError, ValueError):
        pass
    raise ValueError("请提供 YYYY-MM-DD 格式的统计起止日期")


def _number(value):
    return float(value) if isinstance(value, Decimal) else value


def shanghai_timestamp_sql(value):
    # Local export timestamps are wall-clock times. Honor offsets if supplied.
    return f"""CASE WHEN NOT regexp_matches({value}, '^[0-9]') THEN NULL
        WHEN regexp_matches({value}, '[T ][0-9]{{1,2}}:[0-9]{{2}}.*(Z|UTC|[+-][0-9]{{2}}(:?[0-9]{{2}})?)$', 'i')
        THEN timezone('Asia/Shanghai', TRY_CAST({value} AS TIMESTAMPTZ))
        ELSE TRY_CAST({value} AS TIMESTAMP) END"""


def shanghai_day_sql(value):
    return f"CAST({shanghai_timestamp_sql(value)} AS DATE)"


def _column(name):
    field = quote_identifier(name)
    value = f"NULLIF(regexp_replace(CAST({field} AS VARCHAR), '{_PADDING}', '', 'g'), '')"
    if name in _FLAGS or name == "io":
        # A rounded fractional flag must never turn a pending sale into a completed one.
        value = f"CASE WHEN regexp_full_match({value}, '[+-]?[0-9]+([.]0*)?') THEN TRY_CAST({value} AS INTEGER) END"
    elif name in _NUMBERS:
        value = f"TRY_CAST({value} AS DECIMAL(38, 12))"
    elif name in _DATES:
        value = shanghai_day_sql(value)
    return f"{value} AS {field}"


def _binding_fields(connection, bindings):
    descriptor = connection.descriptor
    if descriptor.engine != "duckdb" or not descriptor.user_workspace_key or not descriptor.workspace_key:
        raise ValueError("经营分析需要已确定的用户工作区和沙盒")
    allowed = relationship_table_keys(connection) - PRODUCT_METADATA_TABLES - RELATIONSHIP_REFERENCE_TABLES
    if any(not isinstance(key, str) or key not in allowed for key in bindings.values()):
        raise ValueError("只能选择当前沙盒中已注册的业务表")
    if len(set(bindings.values())) != len(bindings):
        raise ValueError("七个角色需要分别绑定不同的业务表")
    fields = {}
    for role, key in bindings.items():
        fields[role] = set(table_columns(connection, key))
        missing = set(REQUIRED_COLUMNS[role]) - fields[role]
        if missing:
            raise ValueError(f"{ROLE_LABELS[role]}缺少字段 {'、'.join(sorted(missing))}")
    return fields


def read_snapshot_dates(connection, table_key):
    """Return recent Shanghai snapshot days without inferring coverage between them."""
    _binding_fields(connection, {"inventorySnapshot": table_key})
    rows = connection.execute(f"""
        WITH parsed AS (SELECT {_column('snapshot_date')} FROM main.{quote_identifier(table_key)}),
        days AS (
            SELECT CASE WHEN snapshot_date {_DATE_BOUNDS} THEN snapshot_date END AS day_value, COUNT(*) AS n
            FROM parsed GROUP BY 1
        )
        SELECT day_value, COUNT(day_value) OVER () AS total_days,
               SUM(IF(day_value IS NULL, n, 0)) OVER () AS invalid_rows
        FROM days ORDER BY day_value DESC NULLS LAST LIMIT 400
    """).fetchall()
    return {
        "dates": [str(row[0]) for row in reversed(rows) if row[0] is not None],
        "totalDays": rows[0][1] if rows else 0,
        "invalidRows": rows[0][2] if rows else 0,
    }


def _field_errors(role, projected):
    optional = {"shop_id", "source_shop_id", "target_shop_id"} if role == "inventoryMovement" else set()
    errors = {}
    for name in projected:
        if name in optional:
            continue
        field = quote_identifier(name)
        check = f"{field} IS NULL"
        if name in _FLAGS:
            check += f" OR {field} NOT IN (0, 1)"
        elif name in _DATES:
            check += f" OR {field} NOT {_DATE_BOUNDS}"
        elif name in {"qty", "cost_amount"}:
            check += f" OR {field} < 0"
        errors[name] = check
    if role == "inventoryMovement":
        errors["shop_id"] = "type = 'OpeningAvailable' AND shop_id IS NULL"
        for side in ("source_shop_id", "target_shop_id"):
            errors[side] = f"type = 'TransferOut' AND {side} IS NULL"
        errors["io"] += """ OR (type = 'OpeningAvailable' AND io <> 1)
            OR (type = 'TransferOut' AND io <> -1)
            OR (type = 'PurchaseInbound' AND is_external_valid = 1 AND io <> 1)"""
    return errors


def _excluded_rows(role, first_day, last_day):
    # Similar labels are evidence to check the export, never permission to
    # promote a pending transaction or an unrelated movement into the totals.
    near_confirmed = "status <> 'Confirmed' AND (status ILIKE 'Confirmed' OR status = '已确认')"
    status_hint = "status 与 Confirmed 大小写不同或写作“已确认”"
    if role == "skuMaster":
        return {
            "item_type 与 normal 大小写不同，未计入可售 SKU":
                f"enabled = 1 AND created <= {last_day} AND item_type <> 'normal' AND item_type ILIKE 'normal'",
        }
    if role in {"salesOutboundHeader", "aftersalesHeader"}:
        sale = role == "salesOutboundHeader"
        required = "type = '销售出库' AND is_delivery = 1" if sale else "type = '退货退款'"
        measure = "有效销售" if sale else "成功退货"
        return {
            f"{status_hint}，未计入{measure}（统计期或近 30 天）":
                f"{near_confirmed} AND {required} AND modified BETWEEN LEAST({first_day}, {last_day} - 29) AND {last_day}",
        }
    if role == "inventoryMovement":
        opening = f"modified = {first_day} - 1 AND type ILIKE 'OpeningAvailable'"
        period = f"modified BETWEEN {first_day} AND {last_day}"
        return {
            f"{status_hint}，未计入库存变动":
                f"""{near_confirmed} AND (({opening}) OR ({period} AND (type ILIKE 'TransferOut'
                     OR (type ILIKE 'PurchaseInbound' AND is_external_valid = 1))))""",
            "type 与 OpeningAvailable 大小写不同，未计入期初库存":
                f"status = 'Confirmed' AND {opening} AND type <> 'OpeningAvailable'",
            "type 与 TransferOut 大小写不同，未计入店铺调拨":
                f"status = 'Confirmed' AND {period} AND type ILIKE 'TransferOut' AND type <> 'TransferOut'",
            "is_external_valid 为 1 但 type 不是 PurchaseInbound，未计入外部有效采购":
                f"status = 'Confirmed' AND {period} AND io = 1 AND is_external_valid = 1 AND type <> 'PurchaseInbound'",
        }
    return {}


def _require_seven_tables(bindings):
    if not isinstance(bindings, dict) or bindings.keys() != REQUIRED_COLUMNS.keys():
        raise ValueError("请完整绑定七张经营分析表")


def _projection(table, fields):
    return f"SELECT {', '.join(map(_column, fields))} FROM main.{quote_identifier(table)}"


def _sources(connection, bindings, periods):
    """Validate the export once, keeping each period's exclusions separate."""
    _require_seven_tables(bindings)
    fields = _binding_fields(connection, bindings)
    sources, counts, units = [], {}, {}
    for role, required in REQUIRED_COLUMNS.items():
        label = ROLE_LABELS[role]
        unit_columns = sorted(fields[role] & {"currency", "unit", "qty_unit", "tax_basis", "tax_included"})
        projected = dict.fromkeys([*required, *unit_columns])
        source = _projection(bindings[role], projected)
        sources.append(f"{role} AS ({source})")
        errors = _field_errors(role, projected)
        checks = ["COUNT(*)", f"COUNT(DISTINCT {required[0]})"]
        checks.extend(f"COUNT(*) FILTER (WHERE {condition})" for condition in errors.values())
        unit_start = len(checks)
        for name in unit_columns:
            checks.extend([f"MIN({name})", f"MAX({name})"])
        notice_start = len(checks)
        targets, bounds, params = [], [], []
        for index, (start, end, diagnostics) in enumerate(periods):
            first, last = f"first_day_{index}", f"last_day_{index}"
            notices = _excluded_rows(role, first, last)
            if notices:
                bounds.extend([f"?::DATE AS {first}", f"?::DATE AS {last}"])
                params.extend([start, end])
                for hint, condition in notices.items():
                    checks.append(f"COUNT(*) FILTER (WHERE {condition})")
                    targets.append((hint, diagnostics))
        sql = f"SELECT {', '.join(checks)} FROM ({source}) AS checked"
        if bounds:
            sql += f" CROSS JOIN (SELECT {', '.join(bounds)}) AS bounds"
        result = connection.execute(sql, params).fetchone()
        counts[role] = result[0]
        problems = [f"{name}（{count} 行）" for name, count in zip(errors, result[2:unit_start]) if count]
        if problems:
            raise ValueError(f"{label}的必填项、数值、日期或出入库方向有误，请核对 {'、'.join(problems)}")
        if result[0] != result[1]:
            raise ValueError(f"{label}的 {required[0]} 重复")
        for (hint, diagnostics), count in zip(targets, result[notice_start:]):
            if count:
                diagnostics.append(f"{label}有 {count} 行 {hint}，请核对源表")
        for index, name in enumerate(unit_columns):
            if result[0]:
                pos = unit_start + index * 2
                units.setdefault("unit" if name == "qty_unit" else name, set()).update(result[pos:pos + 2])
    if any(len(values) != 1 for values in units.values()):
        raise ValueError("币种、数量单位或含税口径不一致，不能合并统计")
    if units.get("tax_included", set()) - {"0", "false", "False"} or units.get("tax_basis", set()) - {"不含税", "tax_exclusive"}:
        raise ValueError("库存与销售成本必须采用相同的不含税口径")
    return ",\n".join(sources), counts, {key: next(iter(values)) for key, values in units.items()}


_SALES = """
sales AS (
    SELECT i.*, h.shop_id, h.shop_name, h.wms_co_id, h.modified AS sold_on, h.status,
           h.status = 'Confirmed' AND h.is_delivery = 1 AS completed
    FROM salesOutboundItem i JOIN salesOutboundHeader h USING (io_id)
    WHERE h.type = '销售出库'
),
return_lines AS (
    SELECT i.*, h.shop_id, h.modified AS returned_on, h.status
    FROM aftersalesItem i JOIN aftersalesHeader h USING (as_id)
    WHERE h.status = 'Confirmed' AND h.type = '退货退款' AND i.actual_refund > 0
),
refunds AS (
    SELECT outer_oi_id, sku_id, shop_id, returned_on,
           MIN(qty) AS min_line_qty, SUM(qty) AS qty, SUM(actual_refund) AS amount, COUNT(*) AS lines
    FROM return_lines GROUP BY outer_oi_id, sku_id, shop_id, returned_on
)"""


def _check_grain(connection, sources, diagnostics):
    checks = {
        "出库单头或明细缺少对应记录": "SELECT 1 FROM salesOutboundHeader h FULL JOIN salesOutboundItem i USING (io_id) WHERE h.io_id IS NULL OR i.io_id IS NULL",
        "售后单头或明细缺少对应记录": "SELECT 1 FROM aftersalesHeader h FULL JOIN aftersalesItem i USING (as_id) WHERE h.as_id IS NULL OR i.as_id IS NULL",
        "销售明细的外部订单行和 SKU 组合不唯一": "SELECT 1 FROM sales WHERE completed GROUP BY outer_oi_id, sku_id HAVING COUNT(*) > 1",
        "已完成的销售明细数量必须大于零": "SELECT 1 FROM sales WHERE completed AND qty <= 0",
        "成功退货的每条售后明细 qty 必须大于零": "SELECT 1 FROM refunds WHERE min_line_qty <= 0",
        "成功退货无法对应原销售、完成日早于销售或退货数量超出原销售": """
            SELECT 1 FROM refunds r LEFT JOIN (SELECT * FROM sales WHERE completed) s USING (outer_oi_id, sku_id, shop_id)
            GROUP BY r.outer_oi_id, r.sku_id, r.shop_id
            HAVING COUNT(*) FILTER (WHERE s.completed) = 0 OR MIN(r.returned_on) < MIN(s.sold_on)
                OR SUM(r.qty) > MAX(s.qty)""",
        "快照日、SKU 和仓库组合重复": "SELECT 1 FROM inventorySnapshot GROUP BY snapshot_date, sku_id, wms_co_id HAVING COUNT(*) > 1",
        "明细、库存或变动存在未登记 SKU": """SELECT 1 FROM (
            SELECT sku_id FROM salesOutboundItem UNION ALL SELECT sku_id FROM aftersalesItem
            UNION ALL SELECT sku_id FROM inventorySnapshot UNION ALL SELECT sku_id FROM inventoryMovement
            ) AS facts ANTI JOIN skuMaster USING (sku_id)""",
    }
    query = ", ".join(f"EXISTS ({statement})" for statement in checks.values())
    flags = connection.execute(f"WITH {sources}, {_SALES} SELECT {query}").fetchone()
    for error, invalid in zip(checks, flags):
        if invalid:
            # A misspelled sale status can itself orphan a valid return.
            raise ValueError("。".join([error, *diagnostics]))


_EVENTS = """
refund_progress AS (
    -- The refund grain is one row per sale line, SKU, shop and return day.
    -- Include every earlier return even when no activity occurred on intervening days.
    SELECT r.*, s.shop_name, s.wms_co_id, s.sold_on, s.cost_amount, s.qty AS original_qty,
           (SELECT SUM(p.qty) FROM refunds p
            WHERE p.outer_oi_id = r.outer_oi_id AND p.sku_id = r.sku_id AND p.shop_id = r.shop_id
              AND p.returned_on <= r.returned_on) AS returned_to_date
    FROM refunds r JOIN sales s USING (outer_oi_id, sku_id, shop_id) WHERE s.completed
),
refund_costs AS (
    -- Allocate the change in cumulative cost before slicing the report window.
    -- The last return reverses exactly the unallocated balance of the original cost.
    SELECT *, IF(returned_to_date = original_qty, cost_amount,
                 CAST((returned_to_date / original_qty) * cost_amount AS DECIMAL(38, 12))) AS cost_to_date,
           CAST(((returned_to_date - qty) / original_qty) * cost_amount AS DECIMAL(38, 12)) AS prior_cost
    FROM refund_progress
),
events AS (
    SELECT sold_on AS event_day, sold_on, sku_id, shop_id, shop_name, wms_co_id,
           completed::INT AS sales_lines, (status = 'Cancelled')::INT AS cancelled_lines, 0 AS return_lines,
           IF(completed, qty, 0) AS sold, 0 AS returned, IF(completed, amount, 0) AS gross, 0 AS refunded,
           IF(completed, cost_amount, 0) AS sale_cost, 0 AS reversed_cost
    FROM sales WHERE completed OR status = 'Cancelled'
    UNION ALL
    SELECT returned_on, sold_on, sku_id, shop_id, shop_name, wms_co_id,
           0, 0, lines, 0, qty, 0, amount, 0,
           cost_to_date - prior_cost
    FROM refund_costs
),
selected AS (
    SELECT *, event_day >= first_day AS in_period, event_day >= last_day - 29 AS in_recent,
           CASE WHEN event_day < first_day THEN 0 WHEN event_day <= midpoint THEN 1 ELSE 2 END AS window_no
    FROM events CROSS JOIN bounds WHERE event_day BETWEEN least(first_day, last_day - 29) AND last_day
),
moving AS (
    SELECT sku_id, SUM(sold - returned) AS net FROM selected WHERE in_period GROUP BY sku_id
),
sku_totals AS (
    SELECT COUNT(*) AS eligible, COUNT(*) FILTER (WHERE net > 0) AS moving_count
    FROM skuMaster LEFT JOIN moving USING (sku_id) CROSS JOIN bounds
    WHERE enabled = 1 AND item_type = 'normal' AND created <= last_day
)
SELECT CASE WHEN GROUPING(window_no) = 0 THEN 'window'
            WHEN GROUPING(shop_id) = 0 THEN 'shop'
            WHEN GROUPING(wms_co_id) = 0 THEN 'warehouse' ELSE 'total' END AS rollup_level,
       window_no, shop_id, wms_co_id,
       ARG_MAX(shop_name, (sold_on, shop_name)) FILTER (WHERE in_period) AS shop_name,
       (SELECT eligible FROM sku_totals) AS eligible,
       (SELECT moving_count FROM sku_totals) AS moving_count,
       SUM(IF(in_period, sales_lines, 0)) AS validCompletedSalesLines,
       SUM(IF(in_period, cancelled_lines, 0)) AS cancelledSalesLines,
       SUM(IF(in_period, return_lines, 0)) AS successfulReturnLines,
       SUM(IF(in_period, sold, 0)) AS grossSalesQty, SUM(IF(in_period, returned, 0)) AS returnedQty,
       SUM(IF(in_period, gross, 0)) AS grossSalesAmount, SUM(IF(in_period, refunded, 0)) AS refundAmount,
       SUM(IF(in_period, sale_cost, 0)) AS grossSalesCost, SUM(IF(in_period, reversed_cost, 0)) AS reversedSalesCost,
       grossSalesQty - returnedQty AS netSalesQty, grossSalesAmount - refundAmount AS netSalesAmount,
       grossSalesCost - reversedSalesCost AS netSalesCost,
       SUM(IF(in_recent, sold - returned, 0)) AS last30NetSalesQty
FROM selected GROUP BY GROUPING SETS ((), (window_no), (shop_id), (wms_co_id))
HAVING (GROUPING(shop_id) = 1 OR BOOL_OR(in_period))
   AND (GROUPING(wms_co_id) = 1 OR BOOL_OR(in_recent AND (sales_lines > 0 OR return_lines > 0)))
"""


def _has_activity(values):
    return values["validCompletedSalesLines"] > 0 or values["successfulReturnLines"] > 0


def _sales_metrics(connection, sources, start, midpoint, end, *, review):
    windows = {1: f"{start}/{midpoint}"}
    if midpoint < end:
        windows[2] = f"{midpoint + timedelta(days=1)}/{end}"
    window_fields = ("grossSalesQty", "returnedQty", "netSalesQty", "netSalesAmount", "netSalesCost")
    output = {key: dict.fromkeys(window_fields, None if review else 0) for key in windows.values()}
    shops, warehouses = {}, {}
    sql = f"WITH {sources}, {_SALES}, bounds AS (SELECT ?::DATE first_day, ?::DATE midpoint, ?::DATE last_day), {_EVENTS}"
    dimensions = {"rollup_level", "window_no", "shop_id", "wms_co_id", "shop_name", "eligible", "moving_count"}
    for row in connection.execute(sql, [start, midpoint, end]):
        values = {k: _number(v) or 0 for k, v in row.items() if k not in dimensions}
        # An empty export window is not evidence of zero sales. Keep event
        # counts and the independent 30-day rollup, including genuine net zero.
        missing = review and not _has_activity(values)
        if missing:
            values.update(dict.fromkeys((*window_fields, "grossSalesAmount", "refundAmount",
                                         "grossSalesCost", "reversedSalesCost")))
        if row["rollup_level"] == "total":
            metrics = {**values, "eligibleSkuCount": row["eligible"],
                       "movingSkuCount": None if missing else row["moving_count"]}
        elif row["rollup_level"] == "window" and row["window_no"]:
            output[windows[row["window_no"]]] = {key: values[key] for key in window_fields}
        elif row["rollup_level"] == "shop":
            shops[row["shop_id"]] = {"shopName": row["shop_name"], **{key: values[key] for key in window_fields[:3]}}
        elif row["rollup_level"] == "warehouse":
            warehouses[row["wms_co_id"]] = values["last30NetSalesQty"]
    if review and not warehouses:
        metrics["last30NetSalesQty"] = None
    metrics["windows"] = output
    return metrics, shops, warehouses


_MOVEMENTS = """
movements AS (
    SELECT * FROM inventoryMovement WHERE status = 'Confirmed' AND modified BETWEEN ? AND ?
),
opening_lines AS (
    SELECT * FROM movements WHERE type = 'OpeningAvailable' AND modified = ?
),
opening_by_sku AS (
    SELECT wms_co_id, sku_id, SUM(qty) AS recorded FROM opening_lines GROUP BY wms_co_id, sku_id
),
opening_snapshot AS (
    SELECT wms_co_id, sku_id, IF(status = 'Available', qty, 0) AS available
    FROM inventorySnapshot WHERE snapshot_date = ?
),
ledger AS (
    SELECT shop_id AS shop, qty AS opening, 0 AS inbound, 0 AS incoming, 0 AS outgoing
    FROM opening_lines
    UNION ALL
    SELECT NULL, NULL, qty, 0, 0 FROM movements
    WHERE modified >= ? AND type = 'PurchaseInbound' AND is_external_valid = 1
    UNION ALL
    SELECT source_shop_id, NULL, 0, 0, qty FROM movements WHERE modified >= ? AND type = 'TransferOut'
    UNION ALL
    SELECT target_shop_id, NULL, 0, qty, 0 FROM movements WHERE modified >= ? AND type = 'TransferOut'
)
SELECT shop, SUM(opening), SUM(inbound), SUM(incoming), SUM(outgoing),
       EXISTS (SELECT 1 FROM opening_snapshot) AND EXISTS (
           SELECT 1 FROM opening_by_sku FULL JOIN opening_snapshot USING (wms_co_id, sku_id)
           WHERE COALESCE(recorded, 0) <> COALESCE(available, 0)
       ) AS inconsistent
FROM ledger GROUP BY shop
"""

# Bind the same two dates directly throughout the plan. In DuckDB 1.5.4
# repeated joins to a one-row bounds CTE can fail on adjacent sparse periods.
_SNAPSHOTS = """
stock AS (
    SELECT * FROM inventorySnapshot WHERE snapshot_date BETWEEN $1::DATE - 1 AND $2::DATE
),
-- A warehouse/SKU can be missing from the entire snapshot feed. Only use
-- confirmed events with an explicit warehouse. No shop-to-warehouse inference.
known_stock AS (
    SELECT wms_co_id, sku_id, snapshot_date AS seen_on, FALSE AS purchase FROM stock
    UNION ALL
    SELECT wms_co_id, sku_id, modified, type = 'PurchaseInbound'
    FROM inventoryMovement
    WHERE status = 'Confirmed' AND (
        (type = 'OpeningAvailable' AND modified = $1::DATE - 1)
        OR (type = 'PurchaseInbound' AND is_external_valid = 1 AND io = 1 AND qty > 0
            AND modified BETWEEN $1::DATE AND $2::DATE)
    )
    UNION ALL
    SELECT wms_co_id, sku_id, sold_on, FALSE FROM sales
    WHERE completed AND wms_co_id IS NOT NULL AND sold_on BETWEEN $1::DATE AND $2::DATE
),
-- When a purchase is the first evidence of a new pair, its earlier absence
-- does not invalidate a snapshot. Never invent a missing warehouse balance.
required_from AS (
    SELECT wms_co_id, sku_id,
           IF(MIN(seen_on) = MIN(seen_on) FILTER (WHERE purchase), MIN(seen_on), $1::DATE - 1) AS snapshot_date
    FROM known_stock GROUP BY wms_co_id, sku_id
),
coverage AS (
    SELECT wms_co_id, snapshot_date, COUNT(*) AS added FROM required_from GROUP BY wms_co_id, snapshot_date
),
observed AS (
    SELECT wms_co_id, snapshot_date, COUNT(*) AS observed_count, COUNT(*) FILTER (WHERE status <> 'Available') AS excluded,
           SUM(IF(status = 'Available', qty, 0)) AS available, SUM(cost_amount) AS cost
    FROM stock GROUP BY wms_co_id, snapshot_date
),
-- _check_grain establishes unique warehouse/SKU/day rows, so cumulative
-- expected counts suffice without expanding a warehouse × SKU × day grid.
daily AS (
    SELECT *, observed_count = SUM(added) OVER (PARTITION BY wms_co_id ORDER BY snapshot_date) AS complete
    FROM observed FULL JOIN coverage USING (wms_co_id, snapshot_date)
)
SELECT wms_co_id, COALESCE(SUM(excluded), 0) AS other_status_rows,
       SUM(available) FILTER (WHERE complete AND snapshot_date = $2::DATE) AS ending,
       SUM(cost) FILTER (WHERE complete AND snapshot_date = $1::DATE - 1) AS opening_cost,
       SUM(cost) FILTER (WHERE complete AND snapshot_date = $2::DATE) AS ending_cost,
       COUNT(*) FILTER (WHERE complete AND snapshot_date >= $1::DATE) AS days,
       AVG(cost) FILTER (WHERE complete AND snapshot_date >= $1::DATE) AS daily_cost
FROM daily GROUP BY wms_co_id
"""


def _ratio(numerator, denominator, label, diagnostics):
    if denominator is None or numerator is None:
        diagnostics.append(f"{label}缺少必要数据，未计算")
        return None
    if denominator == 0:
        diagnostics.append(f"{label}分母为零，未计算")
        return None
    return numerator / denominator


def _inventory(connection, sources, metrics, warehouses, start, end, diagnostics, *, review):
    opening = start - timedelta(days=1)
    rows = {row["wms_co_id"]: row for row in connection.execute(
        f"WITH {sources}, {_SALES}, {_SNAPSHOTS}", [start, end],
    )}
    warehouse_ids = sorted(rows.keys() | warehouses.keys())
    other_status = sum(row["other_status_rows"] for row in rows.values())
    if other_status:
        diagnostics.append(f"库存快照中 {other_status} 行 status 非 Available，未计入可售数量，请核对状态。库存成本仍按完整快照计算")

    def total(field):
        if not warehouse_ids or any(key not in rows or rows[key][field] is None for key in warehouse_ids):
            return None
        return float(sum(rows[key][field] for key in warehouse_ids))

    opening_cost, ending_cost = total("opening_cost"), total("ending_cost")
    average, method = None, "无完整快照"
    # A single closing balance cannot establish an average without the opening balance.
    days = (end - start).days + 1
    if days > 1 and warehouse_ids and all(key in rows and rows[key]["days"] == days for key in warehouse_ids):
        average, method = total("daily_cost"), "逐日平均"
    elif opening_cost is not None and ending_cost is not None:
        average, method = (opening_cost + ending_cost) / 2, "期初与期末均值"
    if average is None:
        diagnostics.append(f"缺少完整的逐日库存成本或 {opening} 与 {end} 两端库存成本")
    inventory = total("ending")
    if inventory is None:
        diagnostics.append(f"{end} 期末库存快照缺失或未覆盖所有经营仓及 SKU")
    drilldown = {}
    for key in warehouse_ids:
        available = rows[key]["ending"] if key in rows else None
        qty = float(available) if available is not None else None
        sales = warehouses.get(key, None if review else 0)
        drilldown[key] = {"endingAvailableInventoryQty": qty, "netSalesQty": sales,
                          "stockSalesRatio": _ratio(qty, sales, f"{key} 库销比", diagnostics)}
    metrics.update(
        warehouseDrilldown=drilldown, endingAvailableInventoryQty=inventory,
        stockSalesRatio=_ratio(inventory, metrics["last30NetSalesQty"], "库销比", diagnostics),
        openingInventoryCost=opening_cost, endingInventoryCost=ending_cost, averageInventoryCost=average,
        inventoryTurnoverRate=_ratio(metrics["netSalesCost"], average, "库存周转率", diagnostics),
    )
    return method


def _sell_through(connection, sources, metrics, shops, start, end, diagnostics, *, review):
    opening = start - timedelta(days=1)
    ledger, inbound, inconsistent = {}, 0, False
    for key, initial, external, incoming, outgoing, inconsistent in connection.execute(
        f"WITH {sources}, {_MOVEMENTS}", [opening, end, opening, opening, start, start, start],
    ):
        if key is None:
            inbound = external
        else:
            ledger[key] = (initial, incoming, outgoing)
    first = sum(item[0] for item in ledger.values()) if ledger and all(v[0] is not None for v in ledger.values()) else None
    if inconsistent:
        first = None
        diagnostics.append("期初可售库存变动与库存快照不一致，请核对仓库和 SKU 的期初数量")
    elif first is None:
        diagnostics.append(f"缺少 {opening} 的完整期初可售库存变动")
    company = _number(first + inbound) if first is not None else None
    channels = {}
    for key in sorted(shops.keys() | ledger.keys()):
        sale = shops.get(key)
        if sale is None:
            sale = {"shopName": key, **dict.fromkeys(("grossSalesQty", "returnedQty", "netSalesQty"), None if review else 0)}
        initial, incoming, outgoing = ledger.get(key, (None, 0, 0))
        # Net balances in decimal first. 0.1 + 0.2 - 0.3 must be a zero denominator.
        denominator = _number(initial + incoming - outgoing) if initial is not None and not inconsistent else None
        channels[key] = {
            **sale, "openingAvailableQty": _number(initial),
            "transferInQty": _number(incoming), "transferOutQty": _number(outgoing),
            "sellThroughDenominator": denominator,
            "sellThroughRate": _ratio(sale["netSalesQty"], denominator, f"{key} 店铺售罄率", diagnostics),
        }
    metrics.update(
        channelSellThrough=channels, companyOpeningAvailableQty=_number(first), companyExternalValidInboundQty=_number(inbound),
        companySellThroughDenominator=company,
        companySellThroughRate=_ratio(metrics["netSalesQty"], company, "公司售罄率", diagnostics),
    )


def build_apparel_metrics(connection, bindings, start, end):
    """Summarize a local seven-table export using the caller's authorized DuckDB connection."""
    start, end = _date(start), _date(end)
    if start > end or start == date.min or (end - date.min).days < 29:
        raise ValueError("统计日期范围无效，请检查开始日和结束日")
    period = (start, end, [])
    export = _sources(connection, bindings, [period])
    _check_grain(connection, export[0], period[2])
    return _period_report(connection, bindings, export, *period, review=False)


def _shanghai_today(connection):
    return connection.execute("SELECT CAST(timezone('Asia/Shanghai', CURRENT_TIMESTAMP) AS DATE)").fetchone()[0]


def build_apparel_review(connection, bindings, review, *, as_of=None, check_canceled=None, add_decision_brief=None):
    """Read two adjacent periods in the caller's single authorized read snapshot."""
    if review not in ("latest", "yesterday", "last7"):
        raise ValueError("请选择最近快照日、昨日或近七日复盘")
    if as_of is not None and review != "latest":
        raise ValueError("仅最近快照日复盘可指定回看日期")
    today = _shanghai_today(connection)
    yesterday = today - timedelta(days=1)
    selected = _date(as_of) if as_of is not None else None
    if selected and selected > yesterday:
        raise ValueError(f"回看日期必须是上海时间已结束的日期，最晚可选 {yesterday}")
    _require_seven_tables(bindings)
    table = bindings["inventorySnapshot"]
    _binding_fields(connection, {"inventorySnapshot": table})
    # The calendar's display limit must not hide older dates from exact replays.
    latest, found = connection.execute(f"""
        WITH parsed AS (SELECT {_column('snapshot_date')} FROM main.{quote_identifier(table)})
        SELECT MAX(snapshot_date), COUNT(*) FILTER (WHERE snapshot_date = ?)
        FROM parsed WHERE snapshot_date BETWEEN DATE '0001-01-01' AND ?
    """, [selected or yesterday, yesterday]).fetchone()
    if selected and not found:
        raise ValueError(f"{selected} 没有库存快照，请选择有快照的已结束日期")
    if review == "latest" and latest is None:
        raise ValueError(f"截至上海昨日 {yesterday} 没有已结束日期的库存快照，请先核对快照表")
    end = (selected or latest) if review == "latest" else yesterday
    days = 7 if review == "last7" else 1
    if (end - date.min).days < days + 29:
        raise ValueError("复盘日期过早，无法计算上期及近 30 日指标")
    previous_end = end - timedelta(days=days)
    diagnostics = []
    if latest is None:
        diagnostics.append(f"截至上海昨日 {yesterday} 没有库存快照，请核对销售和库存数据是否已更新")
    elif latest < yesterday:
        diagnostics.append(f"最新已结束库存快照为 {latest}，落后上海昨日 {yesterday} 共 {(yesterday - latest).days} 天，请核对销售和库存数据是否已更新")
    if selected and selected != latest:
        diagnostics.append(f"正在回看 {selected}，最新已结束库存快照为 {latest}")
    current = (previous_end + timedelta(days=1), end, diagnostics)
    previous = (previous_end - timedelta(days=days - 1), previous_end, [])
    export = _sources(connection, bindings, [current, previous])
    _check_grain(connection, export[0], list(dict.fromkeys([*diagnostics, *previous[2]])))
    if check_canceled:
        check_canceled()
    result = _period_report(connection, bindings, export, *current, review=True)
    if check_canceled:
        check_canceled()
    prior = _period_report(connection, bindings, export, *previous, review=True)
    result["previous"] = prior
    result["review"] = {
        "mode": review, "today": today.isoformat(), "asOf": end.isoformat(), "days": days,
        "lagDays": (yesterday - end).days, "latestSnapshot": latest.isoformat() if latest else None,
        "hasActivity": _has_activity(result["metrics"]), "previousHasActivity": _has_activity(prior["metrics"]),
    }
    if add_decision_brief is not None:
        if check_canceled:
            check_canceled()
        add_decision_brief(connection, result, export[0], current[0], end)
    return result


def _period_report(connection, bindings, export, start, end, diagnostics, *, review):
    sources, row_counts, units = export
    midpoint = start + timedelta(days=(end - start).days // 2)
    metrics, shops, warehouses = _sales_metrics(connection, sources, start, midpoint, end, review=review)
    if review and not _has_activity(metrics):
        diagnostics.append(f"{start} 至 {end} 未发现有效成交或成功退货，销售指标留空，请核对数据是否已更新")
    metrics["dynamicSalesRate"] = _ratio(metrics["movingSkuCount"], metrics["eligibleSkuCount"], "动销率", diagnostics)
    method = _inventory(connection, sources, metrics, warehouses, start, end, diagnostics, review=review)
    _sell_through(connection, sources, metrics, shops, start, end, diagnostics, review=review)
    return {
        "analysisWindow": {"start": start.isoformat(), "end": end.isoformat(), "inclusive": True},
        "timezone": "Asia/Shanghai", "bindings": dict(bindings), "rowCounts": row_counts,
        "metrics": metrics, "diagnostics": diagnostics,
        "definition": {
            "units": units, "grain": "商家 SKU", "scope": "全部经营仓合并，按原销售店铺和仓库归属退货",
            "eligible": "以期内经营范围主数据中已创建、启用的普通商品为准",
            "sales": "已确认且已发货的销售出库，按单头 modified 计入明细 amount 和 cost_amount",
            "returns": "已确认退货退款按单头 modified 冲回正向 actual_refund，按 outer_oi_id 和 sku_id 对应原销售成本",
            "lateData": "按当前绑定表重新计算，迟到单据按业务完成日落期",
            "company": "期初可售库存加已确认的外部有效采购入库",
            "shop": "期初可售库存加内部调入减内部调出，以已确认的调出单记录双向变动",
            "openingSnapshot": (start - timedelta(days=1)).isoformat(), "endingSnapshot": end.isoformat(),
            "stockSalesStart": (end - timedelta(days=29)).isoformat(), "averageInventoryMethod": method,
            "cost": "以不含税销售和库存成本计，成功退货按原销售单位成本冲回",
        },
    }
