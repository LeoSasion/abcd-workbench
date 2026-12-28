import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from bi_metadata import (
    ensure_asset_metadata_columns,
    ensure_user_preferences_table,
    list_theme_palettes,
    load_navigation,
    load_table_views,
    list_metrics,
    list_semantics,
    load_llm_status,
    read_table_field_config_rows,
    recommend_indexes,
)
from calculated_fields import enabled_calculated_field_names_by_table, list_calculated_fields
from connector_sync import CONNECTOR_TABLE, read_connector_catalog
from asset_provenance import (
    domain_enhancement_source_from_row,
    ensure_domain_enhancement_asset_columns,
)
from dashboard_schema import read_dashboard_catalog, read_dashboard_widget_catalog_rows
from field_profiles import load_cached_field_profiles_for_tables
from import_dashboard_data import list_dashboard_import_policies, list_import_jobs
from relationship_tools import load_relationships
from security_utils import redact_sensitive_config
from stored_json import decode_json_object_or_empty
from sqlite_helpers import quote_identifier, row_to_dict, table_columns, table_count, table_exists
from storage_engine import StorageEngineError
from workspace_database import WorkspaceDatabaseConnection, workspace_database
from workspace_operation_lock import workspace_operation_lifecycle
from workspace_registry import (
    DEFAULT_USER_WORKSPACE_KEY,
    DEFAULT_WORKSPACE_KEY,
    resolve_workspace_store,
)
from workspace_schema import (
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    METRIC_TABLE,
    SEMANTIC_FIELD_TABLE,
)


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "financial_reports.sqlite"
DASHBOARD_DIR = ROOT / "dashboard"
DATA_PATH = DASHBOARD_DIR / "data.json"
DATA_JS_PATH = DASHBOARD_DIR / "data.js"
LEGACY_STATIC_EXPORT_ENV = "BI_WRITE_LEGACY_DASHBOARD_DATA"
TABLE_SAMPLE_LIMIT = 80


def select_rows(connection: sqlite3.Connection, table_name: str, columns: list[str] | None = None, limit: int | None = None) -> list[dict]:
    available_columns = table_columns(connection, table_name)
    available = set(available_columns)
    return _select_rows(connection, table_name, [column for column in columns or available_columns if column in available], limit)


def _select_rows(connection: sqlite3.Connection, table_name: str, columns: list[str], limit: int | None) -> list[dict]:
    """Read a projection whose columns were resolved by the caller on this connection."""
    if not columns:
        return []
    column_sql = ", ".join(quote_identifier(column) for column in columns)
    limit_sql = ""
    params: list[int] = []
    if limit is not None:
        limit_sql = " LIMIT ?"
        params.append(max(1, int(limit)))
    rows = connection.execute(f"SELECT {column_sql} FROM {quote_identifier(table_name)}{limit_sql}", params).fetchall()
    return [row_to_dict(row) for row in rows]


def load_app_config(
    connection: sqlite3.Connection, *, table_facts: dict[str, tuple[list[str], int]] | None = None,
) -> dict:
    config = {
        "navigation": [],
        "tableViews": [],
        "dashboards": [],
        "dashboardModules": [],
        "dashboardState": {},
        "tableFields": [],
        "tableImportPolicies": [],
        "relationships": [],
        "connectors": [],
        "fieldSemantics": [],
        "metricDefinitions": [],
        "calculatedFields": [],
        "llmStatus": {},
        "indexRecommendations": [],
        "relationshipRecommendations": [],
        "preferences": {},
        "themePalettes": [],
    }
    prepared_asset_tables = ensure_asset_metadata_columns(connection)
    ensure_domain_enhancement_asset_columns(connection, prepared_tables=prepared_asset_tables)
    config["preferences"] = ensure_user_preferences_table(connection)
    config["themePalettes"] = list_theme_palettes(connection)
    config["navigation"] = load_navigation(connection, for_dashboard_payload=True)

    config["tableViews"] = load_table_views(connection, for_dashboard_payload=True)

    if table_exists(connection, DASHBOARD_WIDGET_TABLE):
        rows = read_dashboard_widget_catalog_rows(connection, for_dashboard_payload=True)
        config["dashboardModules"] = [
            {
                "dashboardKey": row["仪表盘键"] or "default",
                "moduleKey": row["模块键"],
                "title": row["标题"],
                "chartType": row["图表类型"],
                "sourceKey": row["数据源键"],
                "config": decode_json_object_or_empty(row["配置JSON"]),
                "sort": row["排序"],
                "domainEnhancementSource": domain_enhancement_source_from_row(row),
            }
            for row in rows
        ]

    if table_exists(connection, DASHBOARD_CONFIG_TABLE):
        dashboards = []
        for dashboard, dashboard_state in read_dashboard_catalog(connection, for_dashboard_payload=True):
            dashboards.append(dashboard)
            if dashboard["key"] == "default":
                config["dashboardState"] = dashboard_state
        config["dashboards"] = sorted(dashboards, key=lambda item: (item["sort"], item["key"]))
    if not config["dashboardState"] and config["dashboards"]:
        default_dashboard = next((item for item in config["dashboards"] if item["key"] == "default"), config["dashboards"][0])
        config["dashboardState"] = {
            "schemaVersion": 1,
            "name": default_dashboard.get("name", "默认仪表盘"),
            "canvasWidthMode": default_dashboard.get("canvasWidthMode", "stretch") if default_dashboard.get("canvasWidthMode") in {"stretch", "center"} else "stretch",
            "filters": default_dashboard.get("filters", []),
        }

    config["tableFields"] = [
        {
            "tableKey": row["数据表键"],
            "name": row["字段名"],
            "label": row["显示名"],
            "type": row["字段类型"],
            "filterable": bool(row["可筛选"]),
            "sortable": bool(row["可排序"]),
            "defaultVisible": bool(row["默认显示"]),
            "width": row["宽度"],
            "sort": row["排序"],
        }
        for row in read_table_field_config_rows(connection)
    ]

    config["tableImportPolicies"] = list_dashboard_import_policies(connection)

    config["relationships"] = load_relationships(connection, for_dashboard_payload=True)
    if table_exists(connection, CONNECTOR_TABLE):
        connectors = read_connector_catalog(connection)
        for connector in connectors:
            connector["config"] = redact_sensitive_config(connector["config"])
            connector["schedule"] = redact_sensitive_config(connector["schedule"])
        config["connectors"] = connectors
    if table_exists(connection, SEMANTIC_FIELD_TABLE):
        config["fieldSemantics"] = list_semantics(connection)
    if table_exists(connection, METRIC_TABLE):
        config["metricDefinitions"] = list_metrics(connection, for_dashboard_payload=True)
    config["calculatedFields"] = list_calculated_fields(connection, enabled_only=False)
    config["llmStatus"] = load_llm_status(connection)
    config["indexRecommendations"] = recommend_indexes(connection, table_facts=table_facts)[:40]
    # Candidate generation is an explicit user action.  Payload reads must stay cheap.
    config["relationshipRecommendations"] = []
    return config


def build_payload(connection: WorkspaceDatabaseConnection) -> dict:
    if connection.engine != "duckdb":
        raise StorageEngineError("业务数据导出仅支持 DuckDB 工作区", engine=connection.engine)
    table_facts: dict[str, tuple[list[str], int]] = {}
    config = load_app_config(connection, table_facts=table_facts)
    config["importJobs"] = list_import_jobs(connection, limit=100)
    table_data = {}
    table_counts = {}
    table_columns_map = {}
    profile_fields = {}
    calculated_fields_map = {}
    sampled_rows = {}
    table_keys = dict.fromkeys(module["tableKey"] for module in config["navigation"] if module["type"] == "table" and module["tableKey"])
    calculated_by_table = enabled_calculated_field_names_by_table(connection) if table_keys else {}
    for table_key in table_keys:
        facts = table_facts.get(table_key)
        columns = facts[0] if facts is not None else table_columns(connection, table_key)
        visible_table_columns = [column for column in columns if column != "id"]
        table_columns_map[table_key] = visible_table_columns
        calculated_fields_map[table_key] = calculated_by_table.get(table_key, [])
        table_data[table_key] = _select_rows(connection, table_key, columns, TABLE_SAMPLE_LIMIT)
        sampled_rows[table_key] = len(table_data[table_key])
        table_counts[table_key] = facts[1] if facts is not None else table_count(connection, table_key)
        profile_fields[table_key] = [*visible_table_columns, *calculated_fields_map[table_key]]

    field_profiles_map = load_cached_field_profiles_for_tables(connection, profile_fields, table_counts)

    return {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "summary": {
            "tableCounts": table_counts,
            "tableSampleRows": sampled_rows,
            "tableSampleLimit": TABLE_SAMPLE_LIMIT,
            "relationshipRecommendations": 0,
        },
        "tableData": table_data,
        "tableColumns": table_columns_map,
        "fieldProfiles": field_profiles_map,
        "calculatedFields": calculated_fields_map,
        "config": config,
    }


def write_payload_files(payload: dict, force: bool = False) -> list[str]:
    if not force and os.environ.get(LEGACY_STATIC_EXPORT_ENV) != "1":
        return []
    DASHBOARD_DIR.mkdir(exist_ok=True)
    data_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with DATA_PATH.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(data_text)
    with DATA_JS_PATH.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("window.DASHBOARD_DATA=")
        handle.write(data_text)
        handle.write(";\n")
    return [str(DATA_PATH), str(DATA_JS_PATH)]


def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"未找到数据库：{DB_PATH}")
    _, store = resolve_workspace_store(
        ROOT,
        DB_PATH,
        DEFAULT_WORKSPACE_KEY,
        expected_user_workspace_key=DEFAULT_USER_WORKSPACE_KEY,
    )
    if store.engine != "duckdb":
        raise StorageEngineError(
            "离线看板导出只支持注册为 DuckDB 的业务工作区",
            engine=store.engine,
        )
    with workspace_operation_lifecycle(ROOT, DEFAULT_USER_WORKSPACE_KEY, DEFAULT_WORKSPACE_KEY):
        with workspace_database(
            store.descriptor,
            purpose="legacy-dashboard-export",
            project_root=ROOT,
        ) as connection:
            payload = build_payload(connection)
    write_payload_files(payload, force=True)
    print(f"已导出看板数据：{DATA_PATH}")
    print(f"已导出离线数据脚本：{DATA_JS_PATH}")
    for module in payload["config"]["navigation"]:
        if module["type"] == "table":
            count = payload["summary"]["tableCounts"].get(module["tableKey"], 0)
            print(f"{module['name']}: {count}")


if __name__ == "__main__":
    main()
