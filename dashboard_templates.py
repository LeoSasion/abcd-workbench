"""Scoped, transactional conflict checks for dashboard edits, copies and templates."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone

from calculated_fields import list_calculated_fields
from dashboard_schema import rolling_filter_value
from product_hardening import DASHBOARD_VERSION_TABLE
from deterministic_json import compact_sorted_json
from sqlite_helpers import quote_identifier, table_columns, table_exists
from workspace_schema import DASHBOARD_CONFIG_TABLE, DASHBOARD_WIDGET_TABLE, NAV_TABLE


class TemplateConflict(ValueError):
    pass


def formula_revision(fields):
    # An expression may transitively depend on another calculated field.
    return hashlib.sha256(compact_sorted_json(fields).encode()).hexdigest()


def annotate_template_targets(connection, config):
    if config["dashboards"]:
        revisions = template_revisions(connection)
        for page in config["dashboards"]:
            page.update(revisions.get(page["key"], {}))
    formulas = {}
    for field in config["calculatedFields"]:
        if field["enabled"]:
            formulas.setdefault(field["tableKey"], []).append(field)
    for source in config["navigation"]:
        if source["type"] == "table" and source["tableKey"] in formulas:
            source["formulaRevision"] = formula_revision(formulas[source["tableKey"]])


def template_revisions(connection):
    """Bind one rendered page to its saved definition, including hidden cards and version history."""
    descriptor = connection.descriptor
    scope = (descriptor.user_workspace_key, descriptor.workspace_key)
    if not all(scope):
        return {}
    # Old workspaces may have no version table until their first write.
    version = (f'(SELECT MAX(v."id") FROM {quote_identifier(DASHBOARD_VERSION_TABLE)} v '
               'WHERE v."仪表盘键"=d."配置键")') if table_exists(connection, DASHBOARD_VERSION_TABLE) else "NULL"
    if "仪表盘键" not in table_columns(connection, DASHBOARD_WIDGET_TABLE):
        return {}
    rows = connection.execute(f'''
        SELECT d."配置键", sha256(CAST(to_json(d) AS VARCHAR)), {version}, cards.digest, COALESCE(cards.n, 0)
        FROM {quote_identifier(DASHBOARD_CONFIG_TABLE)} d
        LEFT JOIN (
            SELECT w."仪表盘键", COUNT(*) AS n,
                   sha256(string_agg(sha256(CAST(to_json(w) AS VARCHAR)), '' ORDER BY w."id")) AS digest
            FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} w GROUP BY w."仪表盘键"
        ) cards ON cards."仪表盘键"=d."配置键"
    ''').fetchall()
    return {row[0]: {"templateRevision": hashlib.sha256(compact_sorted_json([*scope, *row]).encode()).hexdigest(),
                     "templateWidgetCount": int(row[4])} for row in rows}


class DashboardEditConflict(ValueError):
    """No dashboard changes have been committed for this request."""


def validate_dashboard_edit(connection, payload, key):
    # Older clients and controlled integrations have their own write contracts.
    # Once a revision is supplied, never downgrade an invalid one to an unguarded write.
    if "expectedDashboardRevision" not in payload:
        return
    revision = payload["expectedDashboardRevision"]
    if (not isinstance(revision, str) or not revision or payload.get("dashboardKey", key) != key
            or template_revisions(connection).get(key, {}).get("templateRevision") != revision):
        raise DashboardEditConflict("仪表盘已在其他页面更新或删除，本次操作未写入。请核对最新版本。")


def validate_dashboard_copy(connection, payload, key, exists):
    intent = payload["copyIntent"]
    descriptor = connection.descriptor
    if (not isinstance(intent, dict)
            or set(intent) != {"userWorkspaceKey", "workspaceKey", "sourceKey", "revision", "mode"}
            or not descriptor.user_workspace_key or not descriptor.workspace_key
            or intent["userWorkspaceKey"] != descriptor.user_workspace_key
            or intent["workspaceKey"] != descriptor.workspace_key
            or not isinstance(intent["sourceKey"], str) or not intent["sourceKey"]
            or key == intent["sourceKey"] or not key.startswith(("dashboard_", "dashboard-"))
            or payload.get("dashboardKey") != key or not str(payload.get("dashboardName") or "").strip()
            or "templateIntent" in payload or "expectedDashboardRevision" in payload
            or payload.get("preserveWidgetIds") or payload.get("changeSource", "human") != "human"):
        raise DashboardEditConflict("请核对副本名称、目标和工作区。")
    if exists or connection.execute(
            f'SELECT 1 FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "仪表盘键"=? LIMIT 1', (key,)
    ).fetchone():
        raise DashboardEditConflict("副本标识已使用，请先检查已保存的看板。")
    if intent["mode"] == "saved":
        validate_dashboard_edit(connection, {"expectedDashboardRevision": intent["revision"]}, intent["sourceKey"])
    elif intent["mode"] != "draft" or intent["revision"] != "":
        raise DashboardEditConflict("请核对复制来源。")


def validate_template_save(connection, payload, key, exists):
    """Check only after acquiring the same transaction that will replace the cards."""
    intent = payload["templateIntent"]
    descriptor = connection.descriptor
    if (not isinstance(intent, dict)
            or set(intent) != {"userWorkspaceKey", "workspaceKey", "revision", "sources", "mode"}
            or intent["userWorkspaceKey"] != descriptor.user_workspace_key
            or intent["workspaceKey"] != descriptor.workspace_key
            or not descriptor.workspace_key or not descriptor.user_workspace_key
            or payload.get("dashboardKey") != key or not payload.get("dashboardName")
            or not payload.get("widgets") or payload.get("preserveWidgetIds")):
        raise TemplateConflict("看板目标或工作区不一致，请刷新后重新预览")
    if intent["mode"] == "create":
        occupied = exists or connection.execute(
            f'SELECT 1 FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "仪表盘键"=? LIMIT 1', (key,)
        ).fetchone()
        if occupied or intent["revision"] != "" or not key.startswith(("dashboard_", "dashboard-")):
            raise TemplateConflict("新看板标识无效或已占用，请刷新后重新预览")
    elif (intent["mode"] != "overwrite" or not exists or not intent["revision"]
          or template_revisions(connection).get(key, {}).get("templateRevision") != intent["revision"]):
        raise TemplateConflict("预览后看板已变化，请刷新后重新确认覆盖")

    sources = intent["sources"]
    required = {}
    for widget in payload["widgets"]:
        if widget.get("type") == "text":
            continue
        table = widget.get("tableKey")
        if not isinstance(table, str) or not table or widget.get("dataMode", "table") != "table":
            raise TemplateConflict("经营模板需要明确的数据表")
        required.setdefault(table, set()).update(
            str(widget[k]) for k in ("dimension", "secondaryDimension", "measure", "secondaryMeasure") if widget.get(k))
    if not required or not isinstance(sources, list) or len(sources) != len(required):
        raise TemplateConflict("请核对经营模板使用的数据表")
    # The preview shows concrete dates. A dialog left open across midnight must
    # not silently apply a different window, even when handling a discard prompt.
    for rule in payload.get("filters", []):
        table, field = rule.get("sourceTableKey"), rule.get("field")
        if not isinstance(table, str) or table not in required or not isinstance(field, str):
            raise TemplateConflict("筛选条件与模板来源不符，请重新预览")
        required[table].add(field)
        if "rollingDays" in rule:
            today = datetime.now(timezone(timedelta(hours=8))).date()
            if json.loads(rule["value"]) != json.loads(rolling_filter_value(rule["rollingDays"], today)):
                raise TemplateConflict("上海日期已变化，请重新预览滚动范围")
    for source in sources:
        if not isinstance(source, Mapping) or not isinstance(source.get("tableKey"), str) or source["tableKey"] not in required:
            raise TemplateConflict("数据表与模板不一致，请重新预览")
        table = source["tableKey"]
        nav = connection.execute(
            f'SELECT "id", "模块键", "模块名称" FROM "{NAV_TABLE}" WHERE "模块类型"=\'table\' AND "数据表键"=?', (table,)
        ).fetchall()
        if len(nav) != 1 or tuple(nav[0]) != (source.get("id"), source.get("moduleKey"), source.get("name")):
            raise TemplateConflict("预览后数据表已变更，请刷新并核对来源")
        raw = [column for column in table_columns(connection, table) if column != "id"]
        fields = required.pop(table)
        if source.get("columns") != raw:
            raise TemplateConflict("预览后字段已变化，请刷新并核对来源")
        extra = fields.difference(raw)
        if extra:
            formulas = list_calculated_fields(connection, table, enabled_only=True)
            if not extra.issubset(item["name"] for item in formulas) or source.get("formulaRevision") != formula_revision(formulas):
                raise TemplateConflict("看板引用的附加字段已变化，请重新预览")
