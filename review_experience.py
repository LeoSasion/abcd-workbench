"""Aggregate completed actions in the current saved plan without exposing individual records."""

import json

from sqlite_helpers import quote_identifier


VERIFIED = """json_extract(closed, 'comparable') = 'true'::JSON
              AND json_extract(closed, 'basisVerified') = 'true'::JSON"""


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


def summarize(db, table, scope, revision, methods, *, checks=None):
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
            SELECT json_extract_string(closed, ['source','days','kind','method','objectType','unit',
                                               'outcome','checked','objectKey','shop']) AS fields,
                   {VERIFIED} AS comparable,
                   IF(? AND comparable, COALESCE(issue,'结案依据待核对'), '') AS hold
            FROM {quote_identifier(table)} LEFT JOIN checked_items USING (item_key)
            WHERE owner_key=? AND workspace_key=? AND revision=? AND closed IS NOT NULL
        ), observations AS (
            SELECT fields[1] AS source, fields[2] AS days, fields[3] AS kind, fields[4] AS method,
                   COALESCE(fields[5], IF(fields[3]='shop','shop','all')) AS dimension,
                   fields[6] AS unit, IF(comparable AND hold='',fields[7],NULL) AS result,
                   NULLIF(hold,'') AS issue,
                   TRY_CAST(fields[8] AS DATE) AS checked,
                   NULLIF(CASE WHEN fields[3]='shop' THEN fields[10]
                               WHEN fields[5] IS NULL THEN 'all' ELSE fields[9] END, '') AS object_key
            FROM actions WHERE fields[4] IS NOT NULL
        )
        SELECT source, days, kind, method, dimension, unit, MAX(checked) AS latest, COUNT(*),
               COUNT(*) FILTER (WHERE result='改善'), COUNT(*) FILTER (WHERE result='持平'),
               COUNT(*) FILTER (WHERE result='恶化'),
               IF(COUNT(object_key)=COUNT(*), COUNT(DISTINCT object_key), NULL),
               COUNT(issue), string_agg(DISTINCT issue, '、' ORDER BY issue),
               MAX(checked) FILTER (WHERE issue IS NOT NULL)
        FROM observations GROUP BY ALL
        ORDER BY latest DESC NULLS LAST, kind, dimension, method, source, days, unit
    """, (list(evidence), list(evidence.values()), checks is not None, *scope, revision))
    result = []
    for source, days, kind, code, dimension, unit, latest, total, better, same, worse, objects, held, reasons, recent in rows:
        task = methods.get(kind, {}).get(code)
        if (not task or source not in ("platform", "apparel") or days not in ("1", "7")
                or dimension not in ("all", "product", "shop", "host") or not unit):
            continue
        result.append(dict(source=source, days=int(days), kind=kind, method=code, objectType=dimension,
                           unit=unit, task=task, latest=latest.isoformat() if latest else None, total=total,
                           objects=objects, improved=better, stable=same, worsened=worse,
                           unavailable=total-better-same-worse))
        if held:
            lookup = f"可按结案日 {recent} 查找最近一笔。" if recent else ""
            result[-1]["held"] = f"其中 {held} 次仅保留结案判断，{reasons}，暂不计入可比经验。{lookup}"
    return result
