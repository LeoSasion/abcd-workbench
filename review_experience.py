"""Aggregate completed actions and locate excluded comparisons in the same review."""

import json

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from query_cache import BoundedTtlCache
from sqlite_helpers import quote_identifier


VERIFIED = """json_extract(closed, 'comparable') = 'true'::JSON
              AND json_extract(closed, 'basisVerified') = 'true'::JSON"""
PAGE_SIZE = 20
# Only identifiers and reason codes for this signed review. Serialize per page
# so a lookup copies no business rows and decodes at most PAGE_SIZE identifiers.
_HELD = BoundedTtlCache(max_entries=256, ttl_seconds=1800)


def comparable_actions(db, table, scope, revision):
    """Project only the two periods and their evidence, never notes or observation histories."""
    basis = dict.fromkeys(("start", "end", "recorded", "base", "unit", "shopCoverageDigest",
                           "objectCoverageDigest"), "VARCHAR")
    basis.update(clean="BOOLEAN", lagDays="INTEGER")
    fields = dict.fromkeys(("source", "kind", "objectType", "objectKey", "shop", "changedBase",
                            "startDate", "endDate", "checked", "current"), "VARCHAR")
    fields.update(**basis, days="INTEGER", execution=basis)
    rows = db.execute(f"""
        SELECT item_key, from_json(closed, ?) AS action
        FROM {quote_identifier(table)}
        WHERE owner_key=? AND workspace_key=? AND revision=? AND closed IS NOT NULL
          AND {VERIFIED} AND json_extract_string(closed, 'method') IS NOT NULL
    """, (json.dumps(fields), *scope, revision))
    return {key: action for key, action in rows}


def summarize(db, table, scope, revision, methods, *, checks=None, token=None):
    if not revision:
        return []
    # Archives retain the historical judgement. A live report must explicitly
    # verify each comparable closure, including records outside the recent six.
    evidence = checks or {}
    # The six recent entries in the UI are not a representative sample. Group every
    # closed action, including adverse outcomes and those without valid comparisons.
    rows = db.execute(f"""
        WITH checked_items AS (
            SELECT UNNEST(?::VARCHAR[]) AS item_key, UNNEST(?::VARCHAR[]) AS issue
        ), actions AS (
            SELECT item_key, finished,
                   json_extract_string(closed, ['source','days','kind','method','objectType','unit',
                                               'outcome','checked','objectKey','shop']) AS fields,
                   {VERIFIED} AS comparable,
                   IF(? AND comparable, COALESCE(issue,'结案依据待核对'), '') AS hold
            FROM {quote_identifier(table)} LEFT JOIN checked_items USING (item_key)
            WHERE owner_key=? AND workspace_key=? AND revision=? AND closed IS NOT NULL
        ), observations AS (
            SELECT item_key, finished, COUNT(*) OVER () AS population,
                   fields[1] AS source, fields[2] AS days, fields[3] AS kind, fields[4] AS method,
                   COALESCE(fields[5], IF(fields[3]='shop','shop','all')) AS dimension,
                   fields[6] AS unit, IF(comparable AND hold='',fields[7],NULL) AS result,
                   NULLIF(hold,'') AS issue,
                   TRY_CAST(fields[8] AS DATE) AS checked,
                   NULLIF(CASE WHEN fields[3]='shop' THEN fields[10]
                               WHEN fields[5] IS NULL THEN 'all' ELSE fields[9] END, '') AS object_key
            FROM actions
        )
        SELECT source, days, kind, method, dimension, unit, MAX(checked) AS latest, COUNT(*),
               COUNT(*) FILTER (WHERE result='改善'), COUNT(*) FILTER (WHERE result='持平'),
               COUNT(*) FILTER (WHERE result='恶化'),
               IF(COUNT(object_key)=COUNT(*), COUNT(DISTINCT object_key), NULL),
               COUNT(issue), string_agg(DISTINCT issue, '、' ORDER BY issue),
               MAX(checked) FILTER (WHERE issue IS NOT NULL), MAX(population),
               list(item_key ORDER BY finished DESC, item_key) FILTER (WHERE issue IS NOT NULL)
        FROM observations WHERE method IS NOT NULL GROUP BY ALL
        ORDER BY latest DESC NULLS LAST, kind, dimension, method, source, days, unit
    """, (list(evidence), list(evidence.values()), checks is not None, *scope, revision))
    result = []
    for (source, days, kind, code, dimension, unit, latest, total, better, same, worse,
         objects, held, reasons, recent, count, keys) in rows:
        task = methods.get(kind, {}).get(code)
        if (not task or source not in ("platform", "apparel") or days not in ("1", "7")
                or dimension not in ("all", "product", "shop", "host") or not unit):
            continue
        result.append(dict(source=source, days=int(days), kind=kind, method=code, objectType=dimension,
                           unit=unit, task=task, latest=latest.isoformat() if latest else None, total=total,
                           objects=objects, improved=better, stable=same, worsened=worse,
                           unavailable=total-better-same-worse))
        if held:
            lookup = f"最近受影响结案日 {recent}。" if recent else ""
            result[-1]["held"] = f"其中 {held} 次仅保留结案判断，{reasons}，暂不计入可比经验。{lookup}"
            if token:
                metric = "netSalesQty" if kind == "shop" else kind
                pages = tuple(compact_sorted_json([(k, evidence.get(k) or "结案依据待核对")
                                                   for k in keys[i:i+PAGE_SIZE]])
                              for i in range(0, held, PAGE_SIZE))
                group = sha256_compact_sorted_json([count, pages])
                _HELD.set((scope, revision, token, metric, group), (count, held, pages))
                result[-1]["heldKey"] = group
    return result


def held_page(db, table, scope, revision, body):
    page, group = body["page"], body["group"]
    entry = _HELD.get((scope, revision, body["evidence"]["token"], body["metric"], group))
    if not entry or page > len(entry[2]):
        raise ValueError("结案核对范围已变化，请重新计算复盘")
    count, total, pages = entry
    issues = dict(json.loads(pages[page-1]))
    # As in review_history, closures are immutable. A new one invalidates the
    # group even if the source version and saved plan revision are unchanged.
    rows = db.execute(f"""
        WITH selected AS (
            SELECT item_key, IF(item_key IN (SELECT UNNEST(?::VARCHAR[])), closed, NULL) AS payload
            FROM {quote_identifier(table)}
            WHERE owner_key=? AND workspace_key=? AND revision=? AND closed IS NOT NULL
        ), items AS (
            SELECT item_key, payload, count(*) OVER () AS population FROM selected
        )
        SELECT item_key, json_extract_string(payload, ['label','checked','outcome','start','end',
                            '$.execution.start','$.execution.end','startDate','endDate'])
        FROM items WHERE population=? AND payload IS NOT NULL
    """, (list(issues), *scope, revision, count)).fetchall()
    records = {}
    for key, (label, checked, outcome, start, end, began, ended, since, until) in rows:
        records[key] = dict(key=key, label=label, checked=checked, outcome=outcome, issue=issues[key],
                            start=began or start, end=ended or end, startDate=since, endDate=until)
    if records.keys() != issues.keys():
        raise ValueError("结案记录已更新，请重新计算复盘")
    return dict(action="held", metric=body["metric"], group=group, page=page, pageSize=PAGE_SIZE,
                total=total, rows=[records[key] for key in issues])
