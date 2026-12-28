import hashlib
import json
import re
import sqlite3
import tempfile
import uuid
import warnings
from contextlib import ExitStack, closing, contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

try:
    import openpyxl
except ModuleNotFoundError:
    openpyxl = None

from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from import_job_schema import IMPORT_STAGING_TABLE_PATTERN
from import_merge_review import (
    all_empty_key_sql as _all_empty_key_sql,
    fillable_column_sql as _fillable_column_sql,
    join_unique_key_sql as _join_unique_key_sql,
    merge_review_summary,
    normalized_column_sql as _normalized_column_sql,
    shop_conflict_message,
    shop_key_advice,
)
from bi_metadata import (
    ensure_asset_metadata_columns,
    infer_metric_definitions,
    infer_table_semantics,
    insert_table_view,
    list_metrics,
    list_semantics,
    recommend_indexes,
    normalize_asset_origin,
    prune_inferred_metric_definitions,
    read_registered_table_keys,
    replace_table_field_configs,
    save_inferred_metric_definitions,
    update_table_view_row,
    upsert_semantics,
)
from calculated_fields import recommend_table_calculated_fields
from dashboard_schema import (
    read_dashboard_config_catalog_rows,
    read_dashboard_config_catalog_rows_by_key,
    update_dashboard_config_json,
)
from field_equivalence_store import source_changed
from field_profiles import FIELD_PROFILE_CACHE_TABLE, invalidate_field_profiles
from formula_engine import FormulaError, ast_dependencies, parse_formula
from relationship_tools import RELATIONSHIP_REFERENCE_TABLES
from stored_json import decode_coerced_json_or_default, decode_json_array_or_empty, decode_json_object_or_empty
from sqlite_helpers import quote_identifier, table_columns, table_data_columns, table_exists
from tabular_file_utils import (
    FastexcelSheet,
    OPENPYXL_WORKBOOK_SUFFIXES,
    TABULAR_IMPORT_SUFFIXES,
    clean_cell,
    detect_csv_encoding,
    excel_header_projection,
    iter_csv_rows,
    read_csv_header,
)
from operation_runtime import OperationContext

from storage_engine import ImportEngine, StorageEngineError
from workspace_database import (
    WorkspaceDatabaseConnection,
    engine_identity_column_sql,
    execute_insert_returning_id,
)
from workspace_schema import (
    CALCULATED_FIELD_TABLE,
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    IMPORT_POLICY_TABLE,
    METRIC_TABLE,
    NAV_TABLE,
    RELATION_TABLE,
    SEMANTIC_FIELD_TABLE,
    TABLE_FIELD_TABLE,
    TABLE_VIEW_TABLE,
)


IMPORT_JOB_TABLE = "导入任务日志"
TALENT_TABLE_SYNC_JOB_TYPE = "talent-map-table-sync"
TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL = "_filledBlankVideoAccounts"
SUPPORTED_SUFFIXES = TABULAR_IMPORT_SUFFIXES
VALID_IMPORT_OPERATIONS = {"merge", "append", "replace"}
VALID_CONFLICT_RULES = {"overwrite", "keepExisting", "fillEmpty", "abort"}
DEFAULT_CONFLICT_RULE = "overwrite"
TABLE_IMPORT_REVISION_CHUNK_ROWS = 4096
TABLE_IMPORT_REVISION_SCHEMA = "abcd.table-import-revision/v3"
UploadContent = bytes | Path
REPLACE_SCHEMA_CONFIRMATION_CODE = "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED"


class ImportValidationError(Exception):
    http_status = 400

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.details = details or {}


class SystemReferenceSourceWriteForbidden(ImportValidationError):
    code = "SYSTEM_REFERENCE_SOURCE_WRITE_FORBIDDEN"
    http_status = 409


def assert_generic_import_target_writable(table_key: str) -> None:
    normalized_table_key = str(table_key or "").strip()
    if normalized_table_key in RELATIONSHIP_REFERENCE_TABLES:
        raise SystemReferenceSourceWriteForbidden(
            f"系统引用表不能通过普通导入或连接器写入：{normalized_table_key}",
            {"code": SystemReferenceSourceWriteForbidden.code, "tableKey": normalized_table_key},
        )


def require_duckdb_import_connection(
    connection: Any,
    *,
    writable: bool,
) -> WorkspaceDatabaseConnection:
    if not isinstance(connection, WorkspaceDatabaseConnection):
        raise ImportValidationError("导入必须使用已注册工作区的受控 DuckDB 连接。")
    if connection.descriptor.engine != "duckdb":
        raise ImportValidationError("业务数据导入只支持 DuckDB 工作区。")
    if writable and connection.read_only:
        raise ImportValidationError("只读工作区连接不能执行数据导入。")
    return connection


@contextmanager
def open_xlsx_table(path: Path):
    if openpyxl is None:
        raise ImportValidationError("兼容读取 XLSX/XLSM 需要安装 openpyxl。")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook[workbook.sheetnames[0]]
        # Some Excelize exports keep the worksheet dimension at A1 even when
        # sheetData contains many rows. Read-only mode trusts that metadata and
        # otherwise truncates the stream to a single cell.
        try:
            dimension = sheet.calculate_dimension()
        except ValueError:
            # Some generated workbooks omit the worksheet dimension entirely.
            # Resetting lets openpyxl discover bounds from sheetData instead of
            # rejecting an otherwise valid workbook as "unsized".
            sheet.reset_dimensions()
            dimension = sheet.calculate_dimension(force=True)
        if dimension == "A1:A1":
            sheet.reset_dimensions()
        sheet_rows = sheet.iter_rows(values_only=True)
        with ExitStack() as reading:
            close_sheet_rows = getattr(sheet_rows, "close", None)
            if close_sheet_rows is not None:
                reading.callback(close_sheet_rows)
            rows = enumerate(sheet_rows, start=1)
            header: list[str] = []
            indexes: list[int] = []
            for _, values in rows:
                header, indexes = excel_header_projection(values)
                if header:
                    break

            def data_rows():
                for source_row, values in rows:
                    normalized = [clean_cell(values[index] if index < len(values) else None) for index in indexes]
                    if any(normalized):
                        yield source_row, dict(zip(header, normalized))

            with closing(data_rows()) as projected_rows:
                yield header, projected_rows
    finally:
        workbook.close()


def _fastexcel_rows(batches, header: list[str]):
    for offset, batch in batches:
        batch_length = int(getattr(batch, "num_rows", 0))
        columns = [batch.column(index).to_pylist() for index in range(len(header))]
        for row_index in range(batch_length):
            normalized = [clean_cell(column[row_index]) for column in columns]
            if any(normalized):
                yield offset + row_index + 2, dict(zip(header, normalized))


def read_fastexcel_header(path: Path) -> list[str]:
    with closing(FastexcelSheet(path)) as sheet:
        return sheet.read_header() or []


@contextmanager
def open_fastexcel_table(path: Path):
    with closing(FastexcelSheet(path)) as sheet:
        header = sheet.read_header()
        if header is None:
            raise ValueError("Excel 工作簿缺少有效表头。")
        with closing(sheet.iter_batches()) as batches, closing(_fastexcel_rows(batches, header)) as rows:
            yield header, rows


def ensure_import_policy_table(connection: sqlite3.Connection) -> None:
    timestamp = datetime.now().isoformat(timespec="seconds")
    identity = engine_identity_column_sql(connection, IMPORT_POLICY_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(IMPORT_POLICY_TABLE)} (
            "id" {identity},
            "数据表键" TEXT NOT NULL UNIQUE,
            "唯一键JSON" TEXT NOT NULL DEFAULT '[]',
            "冲突规则" TEXT NOT NULL DEFAULT '{DEFAULT_CONFLICT_RULE}',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    # Existing tables created before this config table get an implicit default policy.
    table_keys = read_registered_table_keys(connection)
    if table_keys:
        connection.execute(
            f"""
            INSERT INTO {quote_identifier(IMPORT_POLICY_TABLE)}
            ("数据表键", "唯一键JSON", "冲突规则", "创建时间", "更新时间")
            SELECT UNNEST(?), '[]', ?, ?, ?
            ON CONFLICT("数据表键") DO NOTHING
            """,
            (table_keys, DEFAULT_CONFLICT_RULE, timestamp, timestamp),
        )


def ensure_import_job_table(connection: sqlite3.Connection) -> None:
    identity = engine_identity_column_sql(connection, IMPORT_JOB_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(IMPORT_JOB_TABLE)} (
            "id" {identity},
            "任务键" TEXT NOT NULL UNIQUE,
            "任务类型" TEXT NOT NULL DEFAULT 'file-import',
            "来源" TEXT NOT NULL DEFAULT '',
            "状态" TEXT NOT NULL,
            "文件名" TEXT NOT NULL DEFAULT '',
            "导入动作" TEXT NOT NULL DEFAULT '',
            "数据表键" TEXT NOT NULL DEFAULT '',
            "模块键" TEXT NOT NULL DEFAULT '',
            "数据表名称" TEXT NOT NULL DEFAULT '',
            "导入行数" INTEGER NOT NULL DEFAULT 0,
            "新增行数" INTEGER NOT NULL DEFAULT 0,
            "覆盖行数" INTEGER NOT NULL DEFAULT 0,
            "更新行数" INTEGER NOT NULL DEFAULT 0,
            "跳过行数" INTEGER NOT NULL DEFAULT 0,
            "文件内重复行数" INTEGER NOT NULL DEFAULT 0,
            "空唯一键行数" INTEGER NOT NULL DEFAULT 0,
            "导入前行数" INTEGER NOT NULL DEFAULT 0,
            "导入后行数" INTEGER NOT NULL DEFAULT 0,
            "唯一键JSON" TEXT NOT NULL DEFAULT '[]',
            "冲突规则" TEXT NOT NULL DEFAULT '',
            "结果JSON" TEXT NOT NULL DEFAULT '{{}}',
            "错误信息" TEXT NOT NULL DEFAULT '',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )
    connection.execute(
        f"""
        CREATE INDEX IF NOT EXISTS {quote_identifier("idx_导入任务日志_创建时间")}
        ON {quote_identifier(IMPORT_JOB_TABLE)} ("创建时间")
        """
    )
    connection.execute(
        f"""
        CREATE INDEX IF NOT EXISTS {quote_identifier("idx_导入任务日志_数据表键")}
        ON {quote_identifier(IMPORT_JOB_TABLE)} ("数据表键")
        """
    )


def safe_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def module_info_for_table(connection: sqlite3.Connection, table_key: str) -> tuple[str, str]:
    if not table_key or not table_exists(connection, NAV_TABLE):
        return "", ""
    row = connection.execute(
        f"""
        SELECT "模块键", "模块名称"
        FROM {quote_identifier(NAV_TABLE)}
        WHERE "数据表键" = ?
        ORDER BY "排序", "id"
        LIMIT 1
        """,
        (table_key,),
    ).fetchone()
    if not row:
        return table_key, table_key
    return row["模块键"], row["模块名称"]


def insert_import_job(connection: sqlite3.Connection, payload: dict) -> dict:
    ensure_import_job_table(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    job_key = payload.get("jobKey") or f"import_{uuid.uuid4().hex[:12]}"
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(IMPORT_JOB_TABLE)}
        ("任务键", "任务类型", "来源", "状态", "文件名", "导入动作",
         "数据表键", "模块键", "数据表名称", "导入行数", "新增行数", "覆盖行数",
         "更新行数", "跳过行数", "文件内重复行数", "空唯一键行数",
         "导入前行数", "导入后行数", "唯一键JSON", "冲突规则",
         "结果JSON", "错误信息", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job_key,
            str(payload.get("jobType") or "file-import"),
            str(payload.get("source") or ""),
            str(payload.get("status") or "success"),
            str(payload.get("filename") or ""),
            str(payload.get("action") or ""),
            str(payload.get("tableKey") or ""),
            str(payload.get("moduleKey") or ""),
            str(payload.get("tableName") or ""),
            safe_int(payload.get("importedRows")),
            safe_int(payload.get("insertedRows")),
            safe_int(payload.get("overwrittenRows")),
            safe_int(payload.get("updatedRows")),
            safe_int(payload.get("skippedRows")),
            safe_int(payload.get("duplicateRowsInFile")),
            safe_int(payload.get("emptyKeyRows")),
            safe_int(payload.get("beforeRows")),
            safe_int(payload.get("afterRows")),
            json.dumps(payload.get("uniqueFields") or [], ensure_ascii=False, separators=(",", ":")),
            str(payload.get("conflictRule") or ""),
            json.dumps(payload.get("result") or {}, ensure_ascii=False, separators=(",", ":")),
            str(payload.get("errorMessage") or ""),
            timestamp,
            timestamp,
        ),
    )
    payload["jobKey"] = job_key
    source_changed(connection, payload)
    payload["createdAt"] = timestamp
    payload["updatedAt"] = timestamp
    return payload


def record_import_job(connection: sqlite3.Connection, result: dict, source: str = "web") -> dict:
    policy = result.get("policy") if isinstance(result.get("policy"), dict) else {}
    unique_key_profile = result.get("uniqueKeyProfile") if isinstance(result.get("uniqueKeyProfile"), dict) else {}
    unique_fields = result.get("uniqueFields") or policy.get("uniqueFields") or []
    conflict_rule = result.get("conflictRule") or policy.get("conflictRule") or ""
    payload = {
        "source": source,
        "status": "success",
        "filename": result.get("filename", ""),
        "action": result.get("action", ""),
        "tableKey": result.get("tableKey", ""),
        "moduleKey": result.get("moduleKey", ""),
        "tableName": result.get("tableName", ""),
        "importedRows": result.get("importedRows", 0),
        "insertedRows": result.get("insertedRows", 0),
        "overwrittenRows": result.get("overwrittenRows", 0),
        "updatedRows": result.get("updatedRows", 0),
        "skippedRows": result.get("skippedRows", 0),
        "duplicateRowsInFile": result.get("duplicateRowsInFile", 0),
        "emptyKeyRows": result.get("emptyKeyRows", 0),
        "partialEmptyKeyRows": result.get("partialEmptyKeyRows", unique_key_profile.get("partialEmptyKeyRows", 0)),
        "beforeRows": result.get("beforeRows", 0),
        "afterRows": result.get("afterRows", 0),
        "uniqueFields": unique_fields,
        "conflictRule": conflict_rule,
        "result": result,
    }
    return insert_import_job(connection, payload)


def record_failed_import_job(
    connection: sqlite3.Connection,
    filename: str,
    action: str,
    table_key: str = "",
    source: str = "web",
    error_message: str = "",
    details: dict | None = None,
) -> dict:
    module_key, table_name = module_info_for_table(connection, table_key)
    payload = {
        "source": source,
        "status": "failed",
        "filename": filename,
        "action": action,
        "tableKey": table_key,
        "moduleKey": module_key,
        "tableName": table_name,
        "errorMessage": error_message,
        "result": {"error": error_message, **(details or {})},
    }
    return insert_import_job(connection, payload)


def build_post_import_recommendations(connection: sqlite3.Connection, table_key: str) -> dict:
    semantic_written = upsert_semantics(
        connection, infer_table_semantics(connection, table_key), overwrite_manual=False,
    )
    saved_semantics = list_semantics(connection, table_key)
    metrics = infer_metric_definitions(connection, table_key, saved_semantics=saved_semantics)
    saved_metrics = save_inferred_metric_definitions(connection, table_key, metrics)
    prune_inferred_metric_definitions(
        connection, table_key, retained_metric_keys=[str(metric["metricKey"]) for metric in saved_metrics],
    )
    index_recommendations = recommend_indexes(connection, table_key, saved_semantics=saved_semantics)[:8]
    metric_count = len(list_metrics(connection, table_key, enabled_only=True))
    return {
        "semanticFieldsUpdated": semantic_written,
        "metricsUpdated": len(saved_metrics),
        "semanticFields": len(saved_semantics),
        "metrics": metric_count,
        "calculatedFieldDrafts": recommend_table_calculated_fields(connection, table_key),
        "indexRecommendations": index_recommendations,
        # Relationship candidates are generated only when the user explicitly asks.
        "relationshipRecommendations": [],
        "nextCommands": [
            f"python bi_cli.py --json list-semantics --table {table_key}",
            f"python bi_cli.py --json list-metrics --table {table_key}",
            f"python bi_cli.py --json recommend-indexes --table {table_key} --limit 20",
            "python bi_cli.py --json recommend-relationships --limit 20",
        ],
    }


def row_to_import_job(row: sqlite3.Row, *, include_talent_sync_replay: bool = False) -> dict:
    result = decode_json_object_or_empty(row["结果JSON"])
    if row["任务类型"] == TALENT_TABLE_SYNC_JOB_TYPE and not include_talent_sync_replay:
        result.pop(TALENT_SYNC_VIDEO_FILL_COUNT_DETAIL, None)
    unique_key_profile = result.get("uniqueKeyProfile") if isinstance(result.get("uniqueKeyProfile"), dict) else {}
    has_new_unique_key_stats = bool(unique_key_profile) or "partialEmptyKeyRows" in result
    empty_key_rows = row["空唯一键行数"]
    return {
        "id": row["id"],
        "jobKey": row["任务键"],
        "jobType": row["任务类型"],
        "source": row["来源"],
        "status": row["状态"],
        "filename": row["文件名"],
        "action": row["导入动作"],
        "tableKey": row["数据表键"],
        "moduleKey": row["模块键"],
        "tableName": row["数据表名称"],
        "importedRows": row["导入行数"],
        "insertedRows": row["新增行数"],
        "overwrittenRows": row["覆盖行数"],
        "updatedRows": row["更新行数"],
        "skippedRows": row["跳过行数"],
        "duplicateRowsInFile": row["文件内重复行数"],
        "emptyKeyRows": empty_key_rows,
        "partialEmptyKeyRows": safe_int(result.get("partialEmptyKeyRows", unique_key_profile.get("partialEmptyKeyRows", 0))),
        "legacyUniqueKeyStats": bool((not has_new_unique_key_stats) and empty_key_rows),
        "beforeRows": row["导入前行数"],
        "afterRows": row["导入后行数"],
        "uniqueFields": [str(field) for field in decode_json_array_or_empty(row["唯一键JSON"])],
        "conflictRule": row["冲突规则"],
        "result": result,
        "errorMessage": row["错误信息"],
        "createdAt": row["创建时间"],
        "updatedAt": row["更新时间"],
    }


def _read_recent_import_job_rows(connection: sqlite3.Connection, columns_sql: str, limit: int) -> list[sqlite3.Row]:
    ensure_import_job_table(connection)
    return connection.execute(
        f"""
        SELECT {columns_sql}
        FROM {quote_identifier(IMPORT_JOB_TABLE)}
        ORDER BY "id" DESC
        LIMIT ?
        """,
        (max(1, min(int(limit or 100), 500)),),
    ).fetchall()


def list_import_jobs(connection: sqlite3.Connection, limit: int = 100) -> list[dict]:
    return [row_to_import_job(row) for row in _read_recent_import_job_rows(connection, "*", limit)]


def list_legacy_import_status_receipts(connection: sqlite3.Connection, limit: int = 100) -> list[dict]:
    """Read the business receipt fields reported by system status and used for task deduplication."""
    columns_sql = '''"任务键" AS "jobKey", "状态" AS "status", "文件名" AS "filename", "导入动作" AS "action",
        "数据表键" AS "tableKey", "数据表名称" AS "tableName", "导入行数" AS "importedRows", "新增行数" AS "insertedRows",
        "覆盖行数" AS "overwrittenRows", "跳过行数" AS "skippedRows", "错误信息" AS "errorMessage", "创建时间" AS "createdAt"'''
    return [dict(row) for row in _read_recent_import_job_rows(connection, columns_sql, limit)]


def load_import_commit_receipts(connection: sqlite3.Connection, job_keys: set[str]) -> dict[str, tuple[str, str]]:
    """Read target table and creation time from successful business receipts."""
    if not job_keys or not table_exists(connection, IMPORT_JOB_TABLE):
        return {}
    placeholders = ", ".join("?" for _ in job_keys)
    rows = connection.execute(
        f'SELECT "任务键", "数据表键", "创建时间" FROM {quote_identifier(IMPORT_JOB_TABLE)} '
        f"""WHERE "状态" = 'success' AND "任务键" IN ({placeholders})""",
        tuple(sorted(job_keys)),
    ).fetchall()
    return {str(row["任务键"]): (str(row["数据表键"] or ""), str(row["创建时间"] or "")) for row in rows}


def _read_import_job_log_row(connection: sqlite3.Connection, job_key: str) -> sqlite3.Row | None:
    return connection.execute(
        f"""
        SELECT *
        FROM {quote_identifier(IMPORT_JOB_TABLE)}
        WHERE "任务键" = ?
        LIMIT 1
        """,
        (job_key,),
    ).fetchone()


def get_import_job_log(
    connection: sqlite3.Connection,
    job_key: str,
    *,
    include_talent_sync_replay: bool = False,
) -> dict | None:
    """Read a persisted job from the caller's resolved workspace database."""
    ensure_import_job_table(connection)
    row = _read_import_job_log_row(connection, job_key)
    return row_to_import_job(row, include_talent_sync_replay=include_talent_sync_replay) if row is not None else None


def delete_import_job(connection: sqlite3.Connection, job_key: str) -> dict:
    ensure_import_job_table(connection)
    key = str(job_key or "").strip()
    if not key:
        raise ImportValidationError("请选择要删除的导入任务日志。")
    row = _read_import_job_log_row(connection, key)
    if row is None:
        raise ImportValidationError("未找到导入任务日志。", {"jobKey": key})
    job = row_to_import_job(row)
    connection.execute(
        f"""
        DELETE FROM {quote_identifier(IMPORT_JOB_TABLE)}
        WHERE "任务键" = ?
        """,
        (key,),
    )
    return job


def read_import_policy_row(connection: sqlite3.Connection, table_key: str) -> sqlite3.Row | None:
    """Read the stored policy fields by key from an existing table."""
    return connection.execute(
        f'SELECT "唯一键JSON", "冲突规则", "更新时间" FROM {quote_identifier(IMPORT_POLICY_TABLE)} '
        'WHERE "数据表键" = ?',
        (table_key,),
    ).fetchone()


def list_dashboard_import_policies(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    """Project stored policies for the dashboard without seeding defaults."""
    if not table_exists(connection, IMPORT_POLICY_TABLE):
        return []
    rows = connection.execute(
        f'SELECT "数据表键", "唯一键JSON", "冲突规则", "更新时间" FROM {quote_identifier(IMPORT_POLICY_TABLE)} '
        'ORDER BY "数据表键"'
    ).fetchall()
    return [
        {
            "tableKey": row["数据表键"],
            "uniqueFields": [str(field) for field in decode_json_array_or_empty(row["唯一键JSON"])],
            "conflictRule": row["冲突规则"],
            "updatedAt": row["更新时间"],
        }
        for row in rows
    ]


def load_import_policy(connection: sqlite3.Connection, table_key: str) -> dict:
    ensure_import_policy_table(connection)
    row = read_import_policy_row(connection, table_key)
    if not row:
        return {
            "tableKey": table_key,
            "uniqueFields": [],
            "conflictRule": DEFAULT_CONFLICT_RULE,
            "updatedAt": "",
        }
    unique_fields = decode_json_array_or_empty(row["唯一键JSON"])
    return {
        "tableKey": table_key,
        "uniqueFields": [str(field) for field in unique_fields if str(field).strip()],
        "conflictRule": row["冲突规则"] if row["冲突规则"] in VALID_CONFLICT_RULES else DEFAULT_CONFLICT_RULE,
        "updatedAt": row["更新时间"],
    }


def save_import_policy(
    connection: sqlite3.Connection,
    table_key: str,
    unique_fields: list[str] | None,
    conflict_rule: str | None,
) -> dict:
    ensure_import_policy_table(connection)
    timestamp = datetime.now().isoformat(timespec="seconds")
    columns = table_data_columns(connection, table_key)
    normalized_unique_fields = sanitize_unique_fields(unique_fields or [], columns, allow_empty=True)
    normalized_conflict_rule = conflict_rule if conflict_rule in VALID_CONFLICT_RULES else DEFAULT_CONFLICT_RULE
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(IMPORT_POLICY_TABLE)}
        ("数据表键", "唯一键JSON", "冲突规则", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT("数据表键") DO UPDATE SET
            "唯一键JSON" = excluded."唯一键JSON",
            "冲突规则" = excluded."冲突规则",
            "更新时间" = excluded."更新时间"
        """,
        (
            table_key,
            json.dumps(normalized_unique_fields, ensure_ascii=False, separators=(",", ":")),
            normalized_conflict_rule,
            timestamp,
            timestamp,
        ),
    )
    return load_import_policy(connection, table_key)


def validate_upload_suffix(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ImportValidationError(
            "暂不支持该文件格式，请上传 CSV、XLS、XLSX、XLSM 或 XLSB 文件。",
            {"filename": filename},
        )
    return suffix


def validate_clean_header(header: list[str]) -> list[str]:
    normalized = [clean_cell(value) for value in header]
    if not normalized or all(not value for value in normalized):
        raise ImportValidationError("导入文件没有可识别的表头。")
    empty_indexes = [index + 1 for index, value in enumerate(normalized) if not value]
    if empty_indexes:
        raise ImportValidationError("导入文件存在空字段名，已取消导入。", {"emptyColumns": empty_indexes[:20]})
    seen: set[str] = set()
    duplicates = []
    for value in normalized:
        if value in seen and value not in duplicates:
            duplicates.append(value)
        seen.add(value)
    if duplicates:
        raise ImportValidationError("导入文件存在重复字段名，已取消导入。", {"duplicates": duplicates[:20]})
    return normalized


@contextmanager
def uploaded_table_path(filename: str, content: UploadContent):
    suffix = validate_upload_suffix(filename)
    if isinstance(content, Path):
        if not content.is_file():
            raise ImportValidationError("上传临时文件不存在。", {"filename": filename})
        yield content
        return
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
            handle.write(content)
            temp_path = Path(handle.name)
        yield temp_path
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()


def read_uploaded_table(
    filename: str,
    content: UploadContent,
    operation_context: OperationContext | None = None,
) -> tuple[list[str], list[dict[str, str]]]:
    with uploaded_table_path(filename, content) as temp_path, ExitStack() as reading:
        if operation_context:
            operation_context.progress("parsing", 5, "正在解析上传文件")
        suffix = temp_path.suffix.lower()
        if suffix == ".csv":
            raw_header = read_csv_header(temp_path)
            source_rows = reading.enter_context(closing(iter_csv_rows(temp_path)))
        elif suffix in OPENPYXL_WORKBOOK_SUFFIXES:
            raw_header, source_rows = reading.enter_context(open_xlsx_table(temp_path))
        else:
            raw_header, source_rows = reading.enter_context(open_fastexcel_table(temp_path))

        header = validate_clean_header(raw_header)
        records: list[dict[str, str]] = []
        for _, source in source_rows:
            records.append({column: clean_cell(source.get(column, "")) for column in header})
            if operation_context and len(records) % 5000 == 0:
                operation_context.progress("parsing", 15, f"已解析 {len(records):,} 行")
        if not records:
            raise ImportValidationError("导入文件没有可写入的数据行。")
        if operation_context:
            operation_context.progress("validating", 20, f"已解析 {len(records):,} 行，正在校验字段")
        return header, records


def configured_table_matches(
    connection: sqlite3.Connection,
    actual_header: list[str],
) -> list[dict]:
    if not table_exists(connection, NAV_TABLE):
        return []
    ensure_import_policy_table(connection)
    rows = connection.execute(
        f"""
        SELECT "模块键", "模块名称", "数据表键"
        FROM {quote_identifier(NAV_TABLE)}
        WHERE "模块类型" = 'table'
        ORDER BY "排序", "id"
        """
    ).fetchall()
    matches = []
    actual_set = set(actual_header)
    for row in rows:
        table_key = row["数据表键"]
        if not table_key or not table_exists(connection, table_key):
            continue
        columns = table_data_columns(connection, table_key)
        column_set = set(columns)
        matched_count = len(actual_set & column_set)
        same_count = len(actual_header) == len(columns)
        same_fields = same_count and actual_set == column_set
        if not same_fields:
            continue
        policy = load_import_policy(connection, table_key)
        unique_fields = policy["uniqueFields"]
        policy_quality = {
            "totalRows": 0,
            "uniqueFields": unique_fields,
            "validKeyRows": 0,
            "emptyKeyRows": 0,
            "partialEmptyKeyRows": 0,
            "distinctKeys": 0,
            "duplicateKeyCount": 0,
            "duplicateRowsInFile": 0,
        } if unique_fields else None
        matches.append(
            {
                "tableKey": table_key,
                "moduleKey": row["模块键"],
                "tableName": row["模块名称"],
                "matchType": "exactOrder" if actual_header == columns else "exactFields",
                "fieldCount": len(columns),
                "matchedFieldCount": matched_count,
                "score": 100 if actual_header == columns else 96,
                "missing": [column for column in columns if column not in actual_set][:20],
                "extra": [column for column in actual_header if column not in column_set][:20],
                "policy": policy,
                "policyQuality": policy_quality,
                "policyMergePlan": None,
            }
        )
    return sorted(matches, key=lambda item: (-item["score"], item["tableName"]))


def next_sort(connection: sqlite3.Connection, table_name: str, column: str = "排序") -> int:
    return int(
        connection.execute(
            f"SELECT COALESCE(MAX({quote_identifier(column)}), 0) + 10 FROM {quote_identifier(table_name)}"
        ).fetchone()[0]
        or 10
    )


def infer_field_type(column: str, records: list[dict[str, str]]) -> str:
    if "时间" in column or "日期" in column or column.endswith("月份"):
        return "date"
    samples = [clean_cell(record.get(column, "")) for record in records[:100] if clean_cell(record.get(column, ""))]
    if samples and all(value.replace(",", "").replace(".", "", 1).replace("-", "", 1).isdigit() for value in samples):
        return "number"
    return "text"


def default_sort_for_header(header: list[str]) -> dict:
    key = next((column for column in header if "时间" in column or "日期" in column), header[0] if header else "")
    return {"key": key, "dir": "desc" if key else "asc"}


def _parse_json(value: Any, fallback: Any) -> Any:
    parsed = decode_coerced_json_or_default(value, fallback)
    return parsed if parsed is not None else fallback


_REFERENCE_SCALAR_KEYS = {
    "field", "fieldName", "key", "column", "measure", "secondaryMeasure",
    "dimension", "secondaryDimension", "timeField", "leftField", "rightField",
    "sourceField", "outputField", "directionField", "amountField", "talentIdField",
    "metricField", "metricKey", "relationKey", "viewKey", "dataSourceKey", "sourceKey",
    "calculatedFieldKey", "analysisSemanticKey", "tableKey", "id", "i", "moduleKey", "widgetKey",
}
_REFERENCE_LIST_KEYS = {
    "fields", "columns", "dimensions", "measures", "uniqueFields", "dependencies",
    "moduleKeys", "widgetKeys",
}


def _structured_reference_names(value: Any) -> set[str]:
    """Return exact identifiers from known metadata reference positions.

    Arbitrary labels, descriptions and filter values are deliberately ignored:
    an exact value match there is not enough evidence to delete an asset.
    """

    references: set[str] = set()

    def visit(item: Any) -> None:
        if isinstance(item, list):
            for child in item:
                if isinstance(child, (dict, list)):
                    visit(child)
            return
        if not isinstance(item, dict):
            return
        if str(item.get("type") or "") == "field" and isinstance(item.get("name"), str):
            name = str(item["name"]).strip()
            if name:
                references.add(name)
        for key, child in item.items():
            if key in _REFERENCE_SCALAR_KEYS and isinstance(child, str):
                normalized = child.strip()
                if normalized:
                    references.add(normalized)
            elif key in _REFERENCE_LIST_KEYS and isinstance(child, list):
                references.update(str(value).strip() for value in child if isinstance(value, str) and value.strip())
            if isinstance(child, (dict, list)):
                visit(child)

    visit(value)
    return references


def _formula_reference_names(formula_text: Any, ast_value: Any, dependency_value: Any) -> set[str]:
    ast = _parse_json(ast_value, {})
    dependencies = _parse_json(dependency_value, {})
    references = _structured_reference_names(ast) | _structured_reference_names(dependencies)
    if references or not str(formula_text or "").strip():
        return references
    try:
        return set(ast_dependencies(parse_formula(str(formula_text))))
    except (FormulaError, KeyError, TypeError, ValueError):
        # Invalid legacy formula text is not deletion evidence. Its sealed AST or
        # dependency metadata must identify a field before automatic cleanup.
        return set()


def _rows_for_table(connection: Any, table_name: str, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
    if not table_exists(connection, table_name):
        return []
    return connection.execute(sql, params).fetchall()


def replace_schema_impact(
    connection: Any,
    table_key: str,
    removed_fields: list[str],
    incoming_fields: list[str] | None = None,
) -> dict[str, list[Any]]:
    """Describe metadata invalidated by removed fields or new raw-field collisions.

    This deliberately never reads target table rows.  It is used while sealing a
    replace plan, so a schema-only check stays proportional to field/metadata
    counts instead of the size of the old source. Calculated-field dependencies
    are expanded to a fixed point before downstream metrics, views, relationships,
    and widgets are inspected, so the sealed cleanup cannot leave a transitive
    dangling reference.
    """

    removed = {str(field) for field in removed_fields if str(field)}
    incoming = {str(field) for field in incoming_fields or [] if str(field)}
    impact: dict[str, list[Any]] = {
        "fieldConfigs": [],
        "semantics": [],
        "fieldProfiles": [],
        "importPolicies": [],
        "relationships": [],
        "views": [],
        "widgets": [],
        "dashboardConfigs": [],
        "calculatedFields": [],
        "metrics": [],
    }

    if table_exists(connection, IMPORT_POLICY_TABLE):
        columns = set(table_columns(connection, IMPORT_POLICY_TABLE))
        if {"数据表键", "唯一键JSON"}.issubset(columns):
            row = connection.execute(
                f'SELECT "唯一键JSON" FROM {quote_identifier(IMPORT_POLICY_TABLE)} WHERE "数据表键" = ?',
                (table_key,),
            ).fetchone()
            unique_fields = _parse_json(row[0], []) if row else []
            impact["importPolicies"] = [str(field) for field in unique_fields if str(field) in removed]

    calculated_rows = _rows_for_table(
        connection,
        CALCULATED_FIELD_TABLE,
        f'SELECT "字段键", "字段名", "公式文本", "公式ASTJSON", "依赖字段JSON" '
        f'FROM {quote_identifier(CALCULATED_FIELD_TABLE)} WHERE "数据表键" = ? ORDER BY "字段键"',
        (table_key,),
    )
    affected_field_names = set(removed)
    affected_object_keys: set[str] = set()
    pending_calculated_rows = list(calculated_rows)
    while pending_calculated_rows:
        next_pending: list[Any] = []
        changed = False
        dependency_targets = affected_field_names | affected_object_keys
        for row in pending_calculated_rows:
            field_key = str(row[0])
            name = str(row[1])
            references = _formula_reference_names(row[2], row[3], row[4])
            referenced = (
                name in incoming
                or bool(references & dependency_targets)
            )
            if not referenced:
                next_pending.append(row)
                continue
            impact["calculatedFields"].append({"fieldKey": field_key, "name": name})
            affected_field_names.add(name)
            affected_object_keys.add(field_key)
            changed = True
        if not changed:
            break
        pending_calculated_rows = next_pending

    deleted_calculated_names = {
        str(item["name"])
        for item in impact["calculatedFields"]
        if str(item["name"]) not in incoming
    }
    metadata_targets = removed | deleted_calculated_names
    for key, table_name in (("fieldConfigs", TABLE_FIELD_TABLE), ("semantics", SEMANTIC_FIELD_TABLE)):
        if not table_exists(connection, table_name) or "字段名" not in table_columns(connection, table_name):
            continue
        rows = connection.execute(
            f'SELECT "字段名" FROM {quote_identifier(table_name)} WHERE "数据表键" = ?',
            (table_key,),
        ).fetchall()
        impact[key] = sorted({str(row[0]) for row in rows if str(row[0]) in metadata_targets})
    if table_exists(connection, FIELD_PROFILE_CACHE_TABLE) and "字段名" in table_columns(connection, FIELD_PROFILE_CACHE_TABLE):
        rows = connection.execute(
            f'SELECT "字段名" FROM {quote_identifier(FIELD_PROFILE_CACHE_TABLE)} WHERE "数据表键" = ?',
            (table_key,),
        ).fetchall()
        # Every profile is data-derived and becomes stale after a full-table
        # replacement, even when its field name survives unchanged.
        impact["fieldProfiles"] = sorted({str(row[0]) for row in rows if str(row[0])})

    metric_rows = _rows_for_table(
        connection,
        METRIC_TABLE,
        f'SELECT "指标键", "指标名称", "指标字段", "时间字段", "公式文本", "公式ASTJSON", "依赖JSON", "筛选JSON" '
        f'FROM {quote_identifier(METRIC_TABLE)} WHERE "数据表键" = ? ORDER BY "指标键"',
        (table_key,),
    )
    field_dependency_targets = affected_field_names | affected_object_keys
    for row in metric_rows:
        formula_references = _formula_reference_names(row[4], row[5], row[6])
        filter_references = _structured_reference_names(_parse_json(row[7], []))
        referenced = (
            str(row[2]) in field_dependency_targets
            or str(row[3]) in field_dependency_targets
            or bool((formula_references | filter_references) & field_dependency_targets)
        )
        if referenced:
            impact["metrics"].append({"metricKey": str(row[0]), "name": str(row[1])})

    relation_rows = _rows_for_table(
        connection,
        RELATION_TABLE,
        f'SELECT "关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON", "关系作用域JSON" '
        f'FROM {quote_identifier(RELATION_TABLE)} WHERE "左数据表键" = ? OR "右数据表键" = ? '
        f'ORDER BY "关系键"',
        (table_key, table_key),
    )
    for row in relation_rows:
        mappings = _parse_json(row[4], [])
        left = str(row[2]) == table_key
        right = str(row[3]) == table_key
        mapping_hit = any(
            isinstance(mapping, dict)
            and ((left and str(mapping.get("leftField") or "") in affected_field_names)
                 or (right and str(mapping.get("rightField") or "") in affected_field_names))
            for mapping in mappings if isinstance(mappings, list)
        )
        scope_hit = bool(
            _structured_reference_names(_parse_json(row[5], {})) & field_dependency_targets
        )
        if mapping_hit or scope_hit:
            impact["relationships"].append({"relationKey": str(row[0]), "name": str(row[1])})

    downstream_targets = {
        *field_dependency_targets,
        *(str(item["metricKey"]) for item in impact["metrics"]),
        *(str(item["name"]) for item in impact["metrics"]),
        *(str(item["relationKey"]) for item in impact["relationships"]),
    }
    view_rows = _rows_for_table(
        connection,
        TABLE_VIEW_TABLE,
        f'SELECT "视图键", "视图名称", "配置JSON" FROM {quote_identifier(TABLE_VIEW_TABLE)} '
        f'WHERE "数据表键" = ? ORDER BY "视图键"',
        (table_key,),
    )
    for row in view_rows:
        if _structured_reference_names(_parse_json(row[2], {})) & downstream_targets:
            impact["views"].append({"viewKey": str(row[0]), "name": str(row[1])})

    widget_targets = {
        *downstream_targets,
        *(str(item["viewKey"]) for item in impact["views"]),
    }
    widget_rows = _rows_for_table(
        connection,
        DASHBOARD_WIDGET_TABLE,
        f'SELECT "仪表盘键", "模块键", "标题", "数据源键", "配置JSON" '
        f'FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} ORDER BY "仪表盘键", "模块键"',
    )
    for row in widget_rows:
        config = _parse_json(row[4], {})
        source_key = str(row[3] or "")
        belongs_to_target = (
            source_key == table_key
            or source_key in widget_targets
            or table_key in _structured_reference_names(config)
        )
        config_references = _structured_reference_names(config)
        if belongs_to_target and (source_key in widget_targets or bool(config_references & widget_targets)):
            impact["widgets"].append({
                "dashboardKey": str(row[0] or "default"),
                "moduleKey": str(row[1]),
                "title": str(row[2]),
            })

    dashboard_targets = {*widget_targets, *(str(item["moduleKey"]) for item in impact["widgets"])}
    for row in read_dashboard_config_catalog_rows_by_key(connection):
        if _structured_reference_names(_parse_json(row[1], {})) & dashboard_targets:
            impact["dashboardConfigs"].append({"dashboardKey": str(row[0] or "default")})
    return impact


def build_replace_schema_change(
    connection: Any,
    table_key: str,
    target_fields: list[str],
    incoming_fields: list[str],
) -> dict[str, Any]:
    target_set = set(target_fields)
    incoming_set = set(incoming_fields)
    retained = [field for field in incoming_fields if field in target_set]
    added = [field for field in incoming_fields if field not in target_set]
    removed = [field for field in target_fields if field not in incoming_set]
    return {
        "kind": "replace-schema",
        "confirmationRequired": True,
        "targetTableKey": table_key,
        "targetFieldCount": len(target_fields),
        "incomingFieldCount": len(incoming_fields),
        "targetFields": list(target_fields),
        "incomingFields": list(incoming_fields),
        "addedFields": added,
        "removedFields": removed,
        "retainedFields": retained,
        "orderChanged": [field for field in target_fields if field in incoming_set] != retained,
        "impact": replace_schema_impact(connection, table_key, removed, incoming_fields),
        "cleanupActions": {
            "fieldConfigs": "delete-removed-field-metadata",
            "semantics": "delete-removed-field-metadata",
            "fieldProfiles": "invalidate-table-profiles",
            "importPolicies": "remove-invalid-unique-fields",
            "relationships": "delete-affected-assets",
            "calculatedFields": "delete-affected-assets",
            "metrics": "delete-affected-assets",
            "widgets": "delete-affected-assets",
            "views": "remove-invalid-references",
            "dashboardConfigs": "remove-invalid-references",
        },
    }


def replace_schema_plan_revision(connection: Any, table_key: str, schema_change: dict[str, Any]) -> str:
    """Seal schema and affected metadata without hashing disposable target rows."""

    if not table_exists(connection, table_key):
        raise ImportValidationError("未找到要导入的数据表。", {"tableKey": table_key})
    columns = table_columns(connection, table_key)
    target_fields = [column for column in columns if column != "id"]
    incoming_fields = [str(field) for field in schema_change.get("incomingFields") or [] if str(field)]
    if not incoming_fields:
        incoming_fields = [
            *[str(field) for field in schema_change.get("retainedFields") or [] if str(field)],
            *[str(field) for field in schema_change.get("addedFields") or [] if str(field)],
        ]
    current_schema_change = build_replace_schema_change(
        connection,
        table_key,
        target_fields,
        incoming_fields,
    )
    module = None
    if table_exists(connection, NAV_TABLE):
        row = connection.execute(
            f'SELECT "模块键", "模块名称", "数据表键" FROM {quote_identifier(NAV_TABLE)} WHERE "数据表键" = ? LIMIT 1',
            (table_key,),
        ).fetchone()
        if row:
            module = {"moduleKey": str(row[0]), "name": str(row[1]), "tableKey": str(row[2])}
    sealed = {
        "revision": 1,
        "tableKey": table_key,
        "columns": columns,
        "module": module,
        "schemaChange": current_schema_change,
    }
    return sha256_compact_sorted_json(sealed)


def validate_staging_table_name(table_name: str) -> str:
    normalized = str(table_name or "").strip()
    if not IMPORT_STAGING_TABLE_PATTERN.fullmatch(normalized):
        raise ImportValidationError("导入暂存表名无效")
    return normalized


def staging_columns(connection: sqlite3.Connection, staging_table: str) -> list[str]:
    table_name = validate_staging_table_name(staging_table)
    if not table_exists(connection, table_name):
        raise ImportValidationError("导入暂存数据不存在或已过期")
    return [column for column in table_columns(connection, table_name) if column != "__row_no"]


@contextmanager
def _temporary_import_table(connection: Any, name: str) -> Iterator[None]:
    """Drop only an owned temporary table without masking a failed DuckDB statement."""
    drop_sql = f"DROP TABLE IF EXISTS temp.{quote_identifier(name)}"
    try:
        yield
    except BaseException:
        # An aborted transaction rejects DROP until its owner rolls back. Keep
        # the original parse/merge error and its structured diagnostics intact.
        with suppress(Exception):
            connection.execute(drop_sql)
        raise
    else:
        connection.execute(drop_sql)


def stage_uploaded_table(
    connection: Any,
    staging_table: str,
    filename: str,
    content: UploadContent,
    operation_context: OperationContext | None = None,
    *,
    import_engine: ImportEngine | None = None,
    allowed_root: Path | None = None,
) -> dict:
    """Parse an upload once into a durable DuckDB staging table."""

    active_connection = require_duckdb_import_connection(connection, writable=True)
    table_name = validate_staging_table_name(staging_table)
    with uploaded_table_path(filename, content) as path:
        if operation_context:
            operation_context.progress("parsing", 5, "正在解析并暂存上传文件")
        if not isinstance(import_engine, ImportEngine) or import_engine.engine != "duckdb":
            raise ImportValidationError("DuckDB 导入未配置受控 ImportEngine。")
        root = Path(allowed_root or path.parent).resolve()
        try:
            if path.suffix.lower() == ".csv":
                try:
                    csv_encoding = detect_csv_encoding(path)
                except UnicodeError as error:
                    raise ImportValidationError(
                        "CSV 编码无法严格识别，请另存为 UTF-8、UTF-16、GB18030 或 Big5 后重试。"
                    ) from error
                staged = import_engine.create_csv_staging(
                    active_connection,
                    path,
                    root,
                    table_name,
                    numbered=True,
                    encoding=csv_encoding,
                )
                parser = "duckdb-csv-arrow"
            else:
                staged = import_engine.create_excel_staging(
                    active_connection,
                    path,
                    root,
                    table_name,
                    numbered=True,
                )
                parser = "fastexcel-arrow"
            header = validate_clean_header(list(staged.columns))
            if header != list(staged.columns):
                raise ImportValidationError("暂存表头与解析结果不一致")
            selected = ", ".join(quote_identifier(column) for column in header)
            row_count = int(staged.row_count)
            sample_rows = active_connection.execute(
                f"SELECT {selected} FROM {quote_identifier(table_name)} "
                f"ORDER BY {quote_identifier('__row_no')} LIMIT 100"
            ).fetchall()
            samples = [
                {column: clean_cell(row[column]) for column in header}
                for row in sample_rows
            ]
        except StorageEngineError as error:
            raise ImportValidationError(str(error), dict(error.details or {})) from error
        if row_count <= 0:
            raise ImportValidationError("导入文件没有可写入的数据行。")
        if operation_context:
            operation_context.progress("staging", 30, f"已暂存 {row_count:,} 行，正在计算导入计划")
        return {
            "filename": filename,
            "headers": header,
            "fieldCount": len(header),
            "rowCount": row_count,
            "samples": samples,
            "stagingTable": table_name,
            "parser": parser,
            "warnings": [],
        }


def insert_records_from_staging(
    connection: Any,
    target_table: str,
    columns: list[str],
    staging_table: str,
    *,
    where_sql: str = "",
    operation_context: OperationContext | None = None,
) -> int:
    stage_name = validate_staging_table_name(staging_table)
    if operation_context:
        operation_context.check_canceled()
    predicate = f" WHERE {where_sql}" if where_sql else ""
    inserted = int(connection.execute(
        f"SELECT COUNT(*) FROM {quote_identifier(stage_name)}{predicate}"
    ).fetchone()[0] or 0)
    connection.execute(
        f"INSERT INTO {quote_identifier(target_table)} ({', '.join(quote_identifier(column) for column in columns)}) "
        f"SELECT {', '.join(quote_identifier(column) for column in columns)} "
        f"FROM {quote_identifier(stage_name)}{predicate} ORDER BY {quote_identifier('__row_no')}"
    )
    return inserted


def create_custom_table(
    connection: sqlite3.Connection,
    filename: str,
    header: list[str],
    samples: list[dict[str, str]],
    source: str = "web",
    operation_context: OperationContext | None = None,
    *,
    total_records: int,
    staging_table: str,
) -> dict:
    if operation_context:
        operation_context.progress("writing", 30, "正在创建数据源结构")
    timestamp = datetime.now().isoformat(timespec="seconds")
    table_name = Path(filename).stem.strip() or "新数据表"
    placeholder_key = f"pending_{uuid.uuid4().hex[:10]}"
    ensure_asset_metadata_columns(connection)
    created_by = "agent" if normalize_asset_origin(source) == "agent" else "manual"
    agent_managed = 1 if created_by == "agent" else 0
    nav_id = execute_insert_returning_id(
        connection,
        f"""
        INSERT INTO {quote_identifier(NAV_TABLE)}
        ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建来源", "Agent可管理", "创建时间", "更新时间")
        VALUES (?, ?, 'table', ?, ?, ?, ?, ?, ?)
        """,
        (placeholder_key, table_name, placeholder_key, next_sort(connection, NAV_TABLE), created_by, agent_managed, timestamp, timestamp),
    )
    table_key = f"table_{nav_id}"
    connection.execute(
        f"""
        UPDATE {quote_identifier(NAV_TABLE)}
        SET "模块键" = ?,
            "数据表键" = ?,
            "更新时间" = ?
        WHERE "id" = ?
        """,
        (table_key, table_key, timestamp, nav_id),
    )

    table_identity = engine_identity_column_sql(connection, table_key)
    column_sql = [f'"id" {table_identity}']
    column_sql.extend(f"{quote_identifier(column)} TEXT" for column in header)
    connection.execute(f"CREATE TABLE {quote_identifier(table_key)} ({', '.join(column_sql)})")
    record_count = int(total_records)
    inserted = insert_records_from_staging(
        connection,
        table_key,
        header,
        staging_table,
        operation_context=operation_context,
    )
    if inserted != record_count:
        raise ImportValidationError(
            "导入暂存行数与写入行数不一致，已回滚。",
            {"stagedRows": record_count, "writtenRows": inserted},
        )
    view_columns = header

    view_config = {
        "filters": {},
        "sort": default_sort_for_header(header),
        "group": {"key": ""},
        "rowHeight": "standard",
        "columns": view_columns,
        "columnsCustomized": False,
    }
    # A default view is rebuildable presentation metadata, not part of the
    # imported table's transaction boundary.  Older/minimal registered
    # workspaces may legitimately lack the view catalog; keep the raw source,
    # navigation entry and durable receipt writable instead of coupling the
    # import to an optional product surface.
    if table_exists(connection, TABLE_VIEW_TABLE):
        insert_table_view(
            connection,
            f"{table_key}-default",
            module_key=table_key,
            name=f"{table_name}明细",
            tag_name="",
            table_key=table_key,
            config_json=json.dumps(view_config, ensure_ascii=False, separators=(",", ":")),
            sort=10,
            created_by=created_by,
            agent_managed=agent_managed,
            timestamp=timestamp,
        )

    field_rows = [
        (table_key, column, column, infer_field_type(column, samples), 1, 1, 1, 160, index * 10 + 10, timestamp, timestamp)
        for index, column in enumerate(header)
    ]
    if table_exists(connection, TABLE_FIELD_TABLE):
        connection.executemany(
            f"""
            INSERT INTO {quote_identifier(TABLE_FIELD_TABLE)}
            ("数据表键", "字段名", "显示名", "字段类型", "可筛选", "可排序",
             "默认显示", "宽度", "排序", "创建时间", "更新时间")
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            field_rows,
        )
    return {
        "action": "created",
        "tableKey": table_key,
        "moduleKey": table_key,
        "tableName": table_name,
        "filename": filename,
        "importedRows": record_count,
        "insertedRows": record_count,
        "overwrittenRows": 0,
        "beforeRows": 0,
        "afterRows": record_count,
    }


def sanitize_unique_fields(fields: list[str], columns: list[str], allow_empty: bool = False) -> list[str]:
    column_set = set(columns)
    normalized = []
    invalid = []
    for field in fields:
        field_name = clean_cell(field)
        if not field_name:
            continue
        if field_name not in column_set:
            invalid.append(field_name)
            continue
        if field_name not in normalized:
            normalized.append(field_name)
    if invalid:
        raise ImportValidationError("唯一键字段不在目标表字段中。", {"invalidUniqueFields": invalid[:20]})
    if not normalized and not allow_empty:
        raise ImportValidationError("覆盖合并前需要先设置唯一键字段。")
    return normalized


def staged_unique_key_quality(
    connection: sqlite3.Connection,
    staging_table: str,
    unique_fields: list[str],
) -> dict:
    stage_name = validate_staging_table_name(staging_table)
    columns = staging_columns(connection, stage_name)
    selected = sanitize_unique_fields(unique_fields, columns)
    all_empty = _all_empty_key_sql("s", selected)
    any_empty = " OR ".join(f"{_normalized_column_sql('s', field)} = ''" for field in selected)
    grouped_fields = ", ".join(_normalized_column_sql("s", field) for field in selected)
    stats = connection.execute(
        f"""
        WITH key_groups AS (
            SELECT COUNT(*) AS key_count,
                   ({all_empty}) AS all_empty,
                   ({any_empty}) AS any_empty
            FROM {quote_identifier(stage_name)} s
            GROUP BY {grouped_fields}
        )
        SELECT COALESCE(SUM(key_count), 0) AS total_rows,
               COALESCE(SUM(key_count) FILTER (WHERE all_empty), 0) AS empty_rows,
               COALESCE(SUM(key_count) FILTER (WHERE NOT all_empty AND any_empty), 0) AS partial_empty_rows,
               COUNT(*) FILTER (WHERE NOT all_empty) AS distinct_keys,
               COUNT(*) FILTER (WHERE NOT all_empty AND key_count > 1) AS duplicate_keys,
               COALESCE(SUM(key_count - 1) FILTER (WHERE NOT all_empty), 0) AS duplicate_rows
        FROM key_groups
        """
    ).fetchone()
    total_rows = int(stats["total_rows"])
    empty_rows = int(stats["empty_rows"])
    return {
        "totalRows": total_rows,
        "uniqueFields": selected,
        "validKeyRows": total_rows - empty_rows,
        "emptyKeyRows": empty_rows,
        "partialEmptyKeyRows": int(stats["partial_empty_rows"]),
        "distinctKeys": int(stats["distinct_keys"]),
        "duplicateKeyCount": int(stats["duplicate_keys"]),
        "duplicateRowsInFile": int(stats["duplicate_rows"]),
    }


# Grouping an ordered string_agg over an entire import retains all sorted
# values until the query finishes. Batch whole chunks without changing the
# chunk size, row order or any digest already stored in a sealed plan.
_DIGEST_CHUNKS_PER_QUERY = 128


def import_digest_chunks(
    connection: WorkspaceDatabaseConnection,
    table_name: str,
    columns: list[str],
    chunk_rows: int,
    *,
    staging_rows: int | None = None,
) -> list[tuple[int, int, str]]:
    """Read sealed v1 chunks on the caller's snapshot, ordered by the first column."""
    table = quote_identifier(table_name)
    key = quote_identifier(columns[0])
    batch_rows = chunk_rows * _DIGEST_CHUNKS_PER_QUERY
    if staging_rows is None:
        # A target's physical IDs can have gaps. Find chunk-aligned bounds
        # using just the key, before sorting and hashing any wide rows.
        windows = connection.execute(f"""
            SELECT MIN(k), MAX(k), COUNT(*) FROM (
                SELECT {key} AS k, (ROW_NUMBER() OVER (ORDER BY {key}) - 1) // {batch_rows} AS batch
                FROM {table}
            ) GROUP BY batch ORDER BY batch
        """).fetchall()
        ordinal = f"ROW_NUMBER() OVER (ORDER BY {key})"
    else:
        # The caller verified that staging row numbers are exactly 1..N.
        windows = []
        for low in range(1, staging_rows + 1, batch_rows):
            high = min(low + batch_rows - 1, staging_rows)
            windows.append((low, high, high - low + 1))
        ordinal = key

    packed = ", ".join(f"{quote_identifier(c)} := {quote_identifier(c)}" for c in columns)
    chunks = []
    for low, high, expected in windows:
        offset = len(chunks) if staging_rows is None else 0
        rows = connection.execute(f"""
            WITH row_digests AS (
                SELECT {ordinal} AS pos, sha256(to_json(struct_pack({packed}))) AS h
                FROM {table} WHERE {key} BETWEEN ? AND ?
            )
            SELECT (pos - 1) // {chunk_rows} AS part, COUNT(*),
                   sha256(string_agg(h, '' ORDER BY pos))
            FROM row_digests GROUP BY 1 ORDER BY 1
        """, (low, high)).fetchall()
        if sum(row[1] for row in rows) != expected:
            raise ImportValidationError("导入摘要的行序或记录数已变化，请重新预演。")
        chunks.extend((offset + row[0], row[1], row[2]) for row in rows)
    return chunks


def _duckdb_table_import_revision(
    connection: Any,
    table_name: str,
    selected: list[str],
) -> str:
    ordered_columns = ["id", *selected]
    table = quote_identifier(table_name)
    chunks = import_digest_chunks(connection, table_name, ordered_columns, TABLE_IMPORT_REVISION_CHUNK_ROWS)
    schema_rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
    schema_by_name = {
        str(row[1]): {
            "type": str(row[2] or ""),
            "notNull": bool(row[3]),
            "primaryKey": bool(row[5]),
        }
        for row in schema_rows
    }
    digest = hashlib.sha256()
    digest.update(compact_sorted_json(
        {
            "schema": TABLE_IMPORT_REVISION_SCHEMA,
            "codec": "duckdb-merkle-sha256-v1",
            "engine": "duckdb",
            "table": table_name,
            "chunkRows": TABLE_IMPORT_REVISION_CHUNK_ROWS,
            "columns": [
                {"name": column, **schema_by_name.get(column, {})}
                for column in ordered_columns
            ],
        },
    ).encode("utf-8"))
    digest.update(b"\n")
    row_count = 0
    for expected_chunk, row in enumerate(chunks):
        chunk_number = int(row[0])
        chunk_count = int(row[1] or 0)
        chunk_digest = str(row[2] or "")
        if (
            chunk_number != expected_chunk
            or chunk_count < 1
            or re.fullmatch(r"[0-9a-f]{64}", chunk_digest) is None
        ):
            raise ImportValidationError("DuckDB 目标数据版本分块无效。")
        digest.update(f"{chunk_number}:{chunk_count}:{chunk_digest}\n".encode("ascii"))
        row_count += chunk_count
    digest.update(f"rows:{row_count}".encode("ascii"))
    return digest.hexdigest()


def table_import_revision(connection: Any, table_name: str, columns: list[str] | None = None) -> str:
    active_connection = require_duckdb_import_connection(connection, writable=False)
    if not table_name:
        return "new-table"
    with active_connection.consistent_read():
        if not table_exists(active_connection, table_name):
            raise ImportValidationError("未找到要导入的数据表。", {"tableKey": table_name})
        selected = columns or table_data_columns(active_connection, table_name)
        return _duckdb_table_import_revision(active_connection, table_name, selected)


def _create_deduped_staging(
    connection: sqlite3.Connection,
    staging_table: str,
    columns: list[str],
    unique_fields: list[str],
) -> str:
    stage_name = validate_staging_table_name(staging_table)
    digest = hashlib.sha256((stage_name + "|" + "|".join(unique_fields)).encode("utf-8")).hexdigest()[:20]
    dedup_table = f"__abcd_import_dedup_{digest}"
    connection.execute(f"DROP TABLE IF EXISTS temp.{quote_identifier(dedup_table)}")
    all_empty = _all_empty_key_sql("s", unique_fields)
    partition = ", ".join(_normalized_column_sql("s", field) for field in unique_fields)
    selected_sql = ", ".join([quote_identifier("__row_no"), *[quote_identifier(column) for column in columns]])
    connection.execute(
        f"""
        CREATE TEMP TABLE {quote_identifier(dedup_table)} AS
        SELECT {selected_sql}
        FROM (
            SELECT s.*,
                   ROW_NUMBER() OVER (
                       PARTITION BY CASE WHEN {all_empty} THEN s.{quote_identifier('__row_no')} END,
                                    {partition}
                       ORDER BY s.{quote_identifier('__row_no')} DESC
                   ) AS __rank
            FROM {quote_identifier(stage_name)} s
        ) ranked
        WHERE __rank = 1
        """
    )
    return dedup_table


def preview_staged_merge_plan(
    connection: sqlite3.Connection,
    staging_table: str,
    target_table: str,
    unique_fields: list[str],
    conflict_rule: str,
    *,
    compute_target_revision: bool = True,
    prepared_dedup_table: str = "",
) -> tuple[dict, dict, str]:
    require_duckdb_import_connection(connection, writable=False)
    columns = staging_columns(connection, staging_table)
    if not table_exists(connection, target_table):
        raise ImportValidationError("未找到要导入的数据表。", {"tableKey": target_table})
    expected = table_data_columns(connection, target_table)
    if set(columns) != set(expected) or len(columns) != len(expected):
        raise ImportValidationError(
            "导入文件字段与目标表不匹配，已取消导入。",
            {
                "expectedCount": len(expected),
                "actualCount": len(columns),
                "missing": [column for column in expected if column not in set(columns)][:20],
                "extra": [column for column in columns if column not in set(expected)][:20],
            },
        )
    selected = sanitize_unique_fields(unique_fields, expected)
    normalized_rule = conflict_rule if conflict_rule in VALID_CONFLICT_RULES else DEFAULT_CONFLICT_RULE
    quality = staged_unique_key_quality(connection, staging_table, selected)
    target_all_empty = _all_empty_key_sql("t", selected)
    target_group = ", ".join(_normalized_column_sql("t", field) for field in selected)
    duplicate_target = connection.execute(
        f"SELECT 1 FROM {quote_identifier(target_table)} t WHERE NOT ({target_all_empty}) "
        f"GROUP BY {target_group} HAVING COUNT(*) > 1 LIMIT 1"
    ).fetchone()
    if duplicate_target is not None:
        details = {"code": "IMPORT_TARGET_KEY_AMBIGUOUS", "tableKey": target_table, "uniqueFields": selected}
        message = "目标表唯一键存在重复，无法安全覆盖合并。"
        advice = shop_key_advice(connection, staging_table, target_table, expected, selected)
        if advice:
            details["shopCheck"] = advice
        if advice and advice["suggestedFields"]:
            message += f"可按“{' ＋ '.join(advice['suggestedFields'])}”重新预演。"
        else:
            message += "请先修复目标表唯一键。"
        raise ImportValidationError(message, details)
    owns_dedup_table = not prepared_dedup_table
    if prepared_dedup_table and not re.fullmatch(r"__abcd_import_dedup_[0-9a-f]{20}", prepared_dedup_table):
        raise ImportValidationError("导入去重临时表标识无效。")
    dedup_table = prepared_dedup_table or _create_deduped_staging(
        connection, staging_table, expected, selected
    )
    with ExitStack() as cleanup:
        if owns_dedup_table:
            cleanup.enter_context(_temporary_import_table(connection, dedup_table))
        deduped_rows = int(connection.execute(f"SELECT COUNT(*) FROM temp.{quote_identifier(dedup_table)}").fetchone()[0])
        before_rows = int(connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(target_table)}").fetchone()[0])
        matched_rows, changed_rows, review = merge_review_summary(
            connection, staging_table, dedup_table, target_table, expected, selected, normalized_rule,
            duplicate_rows=quality["duplicateRowsInFile"], preview=compute_target_revision,
        )
        blocked = bool(review and (review["shopCheck"] or {}).get("blocked"))
        inserted_rows = max(0, deduped_rows - matched_rows)
        updated_rows = 0
        overwritten_rows = 0
        will_abort = blocked or normalized_rule == "abort" and (
            quality["duplicateRowsInFile"] > 0 or matched_rows > 0
        )
        if normalized_rule == "overwrite" and not will_abort:
            overwritten_rows = matched_rows
        elif normalized_rule == "fillEmpty" and not will_abort:
            updated_rows = changed_rows
        skipped_rows = (
            quality["totalRows"]
            if will_abort
            else max(0, quality["totalRows"] - inserted_rows - overwritten_rows - updated_rows)
        )
        after_rows = before_rows if will_abort else before_rows + inserted_rows
        plan = {
            "operation": "merge",
            "conflictRule": normalized_rule,
            "canEstimate": True,
            "beforeRows": before_rows,
            "afterRows": after_rows,
            "importedRows": quality["totalRows"],
            "dedupedRows": deduped_rows,
            "insertedRows": 0 if will_abort else inserted_rows,
            "overwrittenRows": overwritten_rows,
            "updatedRows": updated_rows,
            "skippedRows": skipped_rows,
            "duplicateRowsInFile": quality["duplicateRowsInFile"],
            "emptyKeyRows": quality["emptyKeyRows"],
            "existingConflictRows": matched_rows,
            "willAbort": will_abort,
            "recoveryRequired": not will_abort and normalized_rule in {"overwrite", "fillEmpty"} and changed_rows > 0,
        }
        if review is not None:
            plan["review"] = review
        target_revision = (
            table_import_revision(connection, target_table, expected)
            if compute_target_revision or (blocked and owns_dedup_table)
            else "locked-direct"
        )
        return quality, plan, target_revision


def build_staged_import_preview(
    connection: sqlite3.Connection,
    staging_table: str,
    filename: str,
    *,
    action: str,
    target_table_key: str = "",
    unique_fields: list[str] | None = None,
    conflict_rule: str = "",
    compute_target_revision: bool = True,
) -> tuple[dict, str]:
    columns = staging_columns(connection, staging_table)
    row_count = int(connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(staging_table)}").fetchone()[0])
    matches = configured_table_matches(connection, columns)
    custom_rule_preview = None
    schema_change = None
    if action == "merge":
        quality, merge_plan, target_revision = preview_staged_merge_plan(
            connection,
            staging_table,
            target_table_key,
            unique_fields or [],
            conflict_rule,
            compute_target_revision=compute_target_revision,
        )
        custom_rule_preview = {
            "tableKey": target_table_key,
            "uniqueFields": quality["uniqueFields"],
            "conflictRule": merge_plan["conflictRule"],
            "quality": quality,
            "mergePlan": merge_plan,
        }
    elif action in {"append", "replace"}:
        expected = table_data_columns(connection, target_table_key) if table_exists(connection, target_table_key) else []
        if not expected:
            raise ImportValidationError("未找到要导入的数据表。", {"tableKey": target_table_key})
        schema_mismatch = set(columns) != set(expected) or len(columns) != len(expected)
        if schema_mismatch and action != "replace":
            raise ImportValidationError(
                "导入文件字段与目标表不匹配，已取消导入。",
                {"missing": [column for column in expected if column not in set(columns)][:20],
                 "extra": [column for column in columns if column not in set(expected)][:20]},
            )
        before_rows = int(connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(target_table_key)}").fetchone()[0])
        schema_change = (
            build_replace_schema_change(connection, target_table_key, expected, columns)
            if schema_mismatch and action == "replace"
            else None
        )
        custom_rule_preview = {
            "tableKey": target_table_key,
            "operation": action,
            "beforeRows": before_rows,
            "afterRows": row_count if action == "replace" else before_rows + row_count,
            "importedRows": row_count,
            "insertedRows": row_count,
            "overwrittenRows": before_rows if action == "replace" else 0,
            "skippedRows": 0,
        }
        target_revision = replace_schema_plan_revision(connection, target_table_key, schema_change) if schema_change else (
            table_import_revision(connection, target_table_key, expected) if compute_target_revision else "locked-direct"
        )
    else:
        target_revision = "new-table"
    preview = {
        "filename": filename,
        "fieldCount": len(columns),
        "rowCount": row_count,
        "rowCountExact": True,
        "headers": columns,
        "matches": matches,
        "customRulePreview": custom_rule_preview,
        "requiresChoice": bool(schema_change or (action == "merge" and merge_plan["willAbort"])),
    }
    if schema_change:
        preview["schemaChange"] = schema_change
    return preview, target_revision


def _staging_samples(connection: sqlite3.Connection, staging_table: str, columns: list[str]) -> list[dict[str, str]]:
    rows = connection.execute(
        f"SELECT {', '.join(quote_identifier(column) for column in columns)} "
        f"FROM {quote_identifier(validate_staging_table_name(staging_table))} "
        f"ORDER BY {quote_identifier('__row_no')} LIMIT 100"
    ).fetchall()
    return [{column: clean_cell(row[column]) for column in columns} for row in rows]


def _sanitize_removed_field_references(
    value: Any,
    removed_fields: set[str],
    removed_object_keys: set[str] | None = None,
) -> Any:
    removed_keys = removed_object_keys or set()
    if isinstance(value, str) and (value in removed_fields or value in removed_keys):
        return None
    if isinstance(value, list):
        cleaned = []
        for item in value:
            if isinstance(item, str) and (item in removed_fields or item in removed_keys):
                continue
            normalized = _sanitize_removed_field_references(item, removed_fields, removed_keys)
            if normalized is not None:
                cleaned.append(normalized)
        return cleaned
    if not isinstance(value, dict):
        return value
    identity_keys = {
        "id", "i", "moduleKey", "widgetKey", "metricKey", "relationKey", "viewKey",
        "dataSourceKey", "sourceKey", "calculatedFieldKey", "analysisSemanticKey",
    }
    field_keys = {
        "field", "fieldName", "key", "column", "measure", "secondaryMeasure", "dimension",
        "secondaryDimension", "timeField", "leftField", "rightField", "sourceField",
        "outputField", "directionField", "amountField", "talentIdField", "metricField",
    }
    if str(value.get("type") or "") == "field" and str(value.get("name") or "") in removed_fields:
        return None
    if any(str(value.get(key) or "") in removed_keys for key in identity_keys):
        return None
    if any(str(value.get(key) or "") in removed_fields for key in field_keys):
        return None
    cleaned: dict[str, Any] = {}
    for key, item in value.items():
        normalized = _sanitize_removed_field_references(item, removed_fields, removed_keys)
        if normalized is not None:
            cleaned[key] = normalized
    return cleaned


def apply_replace_schema_metadata_cleanup(
    connection: Any,
    table_key: str,
    incoming_fields: list[str],
    schema_change: dict[str, Any],
) -> None:
    """Apply the sealed field-removal impact in the replace transaction."""

    timestamp = datetime.now().isoformat(timespec="seconds")
    removed = {str(field) for field in schema_change.get("removedFields") or []}
    incoming = {str(field) for field in incoming_fields}
    impact = schema_change.get("impact") if isinstance(schema_change.get("impact"), dict) else {}
    affected_calculated = [
        item for item in impact.get("calculatedFields") or [] if isinstance(item, dict)
    ]
    affected_metrics = [item for item in impact.get("metrics") or [] if isinstance(item, dict)]
    affected_relationships = [
        item for item in impact.get("relationships") or [] if isinstance(item, dict)
    ]
    invalid_field_names = {
        *removed,
        *(
            str(item.get("name") or "")
            for item in affected_calculated
            if str(item.get("name") or "") and str(item.get("name") or "") not in incoming
        ),
    }
    invalid_object_keys = {
        *(
            str(item.get("fieldKey") or "")
            for item in affected_calculated if str(item.get("fieldKey") or "")
        ),
        *(
            str(item.get(key) or "")
            for item in affected_metrics
            for key in ("metricKey", "name")
            if str(item.get(key) or "")
        ),
        *(
            str(item.get("relationKey") or "")
            for item in affected_relationships if str(item.get("relationKey") or "")
        ),
    }

    if table_exists(connection, TABLE_FIELD_TABLE):
        existing_rows = connection.execute(
            f'''SELECT "字段名", "显示名", "字段类型", "可筛选", "可排序",
                       "默认显示", "宽度", "创建时间"
                FROM {quote_identifier(TABLE_FIELD_TABLE)} WHERE "数据表键" = ?''',
            (table_key,),
        ).fetchall()
        existing = {str(row[0]): row for row in existing_rows}
        rows = []
        for index, field in enumerate(incoming_fields):
            current = existing.get(field)
            rows.append((
                table_key,
                field,
                str(current[1] or field) if current else field,
                str(current[2] or "text") if current else "text",
                int(current[3]) if current else 1,
                int(current[4]) if current else 1,
                int(current[5]) if current else 1,
                int(current[6] or 160) if current else 160,
                (index + 1) * 10,
                str(current[7] or timestamp) if current else timestamp,
                timestamp,
            ))
        replace_table_field_configs(connection, table_key, rows)

    invalid_semantics = {
        str(field) for field in impact.get("semantics") or [] if str(field)
    }
    if table_exists(connection, SEMANTIC_FIELD_TABLE) and invalid_semantics:
        placeholders = ", ".join("?" for _ in invalid_semantics)
        connection.execute(
            f'DELETE FROM {quote_identifier(SEMANTIC_FIELD_TABLE)} '
            f'WHERE "数据表键" = ? AND "字段名" IN ({placeholders})',
            (table_key, *sorted(invalid_semantics)),
        )
    invalidate_field_profiles(connection, table_key)

    if table_exists(connection, IMPORT_POLICY_TABLE):
        policy = load_import_policy(connection, table_key)
        surviving_unique_fields = [field for field in policy.get("uniqueFields") or [] if field in incoming_fields]
        save_import_policy(connection, table_key, surviving_unique_fields, str(policy.get("conflictRule") or DEFAULT_CONFLICT_RULE))

    for table_name, key_column, impact_key in (
        (CALCULATED_FIELD_TABLE, "字段键", "calculatedFields"),
        (METRIC_TABLE, "指标键", "metrics"),
        (RELATION_TABLE, "关系键", "relationships"),
    ):
        keys = [
            str(item.get({"calculatedFields": "fieldKey", "metrics": "metricKey", "relationships": "relationKey"}[impact_key]) or "")
            for item in impact.get(impact_key) or [] if isinstance(item, dict)
        ]
        keys = [key for key in keys if key]
        if keys and table_exists(connection, table_name):
            placeholders = ", ".join("?" for _ in keys)
            connection.execute(
                f'DELETE FROM {quote_identifier(table_name)} WHERE {quote_identifier(key_column)} IN ({placeholders})',
                keys,
            )

    if table_exists(connection, TABLE_VIEW_TABLE):
        remaining_calculated_names = {
            str(row[0])
            for row in connection.execute(
                f'SELECT "字段名" FROM {quote_identifier(CALCULATED_FIELD_TABLE)} WHERE "数据表键" = ?',
                (table_key,),
            ).fetchall()
        } if table_exists(connection, CALCULATED_FIELD_TABLE) else set()
        allowed_view_fields = incoming | remaining_calculated_names
        for item in impact.get("views") or []:
            if not isinstance(item, dict) or not item.get("viewKey"):
                continue
            row = connection.execute(
                f'SELECT "配置JSON" FROM {quote_identifier(TABLE_VIEW_TABLE)} WHERE "视图键" = ?',
                (str(item["viewKey"]),),
            ).fetchone()
            config = _parse_json(row[0], {}) if row else {}
            cleaned = _sanitize_removed_field_references(
                config,
                invalid_field_names,
                invalid_object_keys,
            ) or {}
            if isinstance(cleaned, dict):
                columns = cleaned.get("columns")
                if isinstance(columns, list):
                    cleaned["columns"] = [field for field in columns if field in allowed_view_fields]
                if not cleaned.get("columns"):
                    cleaned["columns"] = list(incoming_fields)
                sort_config = cleaned.get("sort")
                sort_field = (
                    str(sort_config.get("field") or sort_config.get("key") or "")
                    if isinstance(sort_config, dict)
                    else ""
                )
                if not sort_field or sort_field not in allowed_view_fields:
                    cleaned["sort"] = default_sort_for_header(incoming_fields)
                cleaned.setdefault("group", {"key": ""})
            update_table_view_row(
                connection,
                str(item["viewKey"]),
                timestamp,
                config_json=json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")),
            )

    removed_widget_keys = {
        str(item.get("moduleKey") or "")
        for item in impact.get("widgets") or [] if isinstance(item, dict) and item.get("moduleKey")
    }
    if removed_widget_keys and table_exists(connection, DASHBOARD_WIDGET_TABLE):
        placeholders = ", ".join("?" for _ in removed_widget_keys)
        connection.execute(
            f'DELETE FROM {quote_identifier(DASHBOARD_WIDGET_TABLE)} WHERE "模块键" IN ({placeholders})',
            sorted(removed_widget_keys),
        )
    dashboard_invalid_keys = {
        *invalid_object_keys,
        *removed_widget_keys,
        *(
            str(item.get("viewKey") or "")
            for item in impact.get("views") or []
            if isinstance(item, dict) and str(item.get("viewKey") or "")
        ),
    }
    if table_exists(connection, DASHBOARD_CONFIG_TABLE) and (invalid_field_names or dashboard_invalid_keys):
        for row in read_dashboard_config_catalog_rows(connection, order_by_id=False):
            config = _parse_json(row[1], {})
            cleaned = _sanitize_removed_field_references(
                config,
                invalid_field_names,
                dashboard_invalid_keys,
            ) or {}
            if cleaned != config:
                update_dashboard_config_json(
                    connection, str(row[0]), json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")), timestamp,
                )


def replace_table_schema_from_staging(
    connection: Any,
    table_key: str,
    staging_table: str,
    incoming_fields: list[str],
    schema_change: dict[str, Any],
    operation_context: OperationContext | None = None,
) -> int:
    """Atomically rebuild a replace target while preserving table/nav identity."""

    if operation_context:
        operation_context.check_canceled()
    connection.execute(f"DROP TABLE {quote_identifier(table_key)}")
    table_identity = engine_identity_column_sql(connection, table_key)
    definitions = [f'{quote_identifier("id")} {table_identity}']
    definitions.extend(f"{quote_identifier(field)} TEXT" for field in incoming_fields)
    connection.execute(f"CREATE TABLE {quote_identifier(table_key)} ({', '.join(definitions)})")
    inserted = insert_records_from_staging(
        connection,
        table_key,
        incoming_fields,
        staging_table,
        operation_context=operation_context,
    )
    apply_replace_schema_metadata_cleanup(connection, table_key, incoming_fields, schema_change)
    return inserted


def merge_staged_table(
    connection: sqlite3.Connection,
    table_key: str,
    filename: str,
    staging_table: str,
    *,
    operation: str,
    unique_fields: list[str] | None = None,
    conflict_rule: str = "",
    operation_context: OperationContext | None = None,
    confirm_replace_schema: bool = False,
    merge_recovery_ready: bool = False,
) -> dict:
    require_duckdb_import_connection(connection, writable=True)
    assert_generic_import_target_writable(table_key)
    columns = staging_columns(connection, staging_table)
    expected = table_data_columns(connection, table_key) if table_exists(connection, table_key) else []
    schema_mismatch = bool(expected) and (set(columns) != set(expected) or len(columns) != len(expected))
    if not expected or (schema_mismatch and operation != "replace"):
        raise ImportValidationError("导入文件字段与目标表不匹配，已取消导入。")
    if operation not in VALID_IMPORT_OPERATIONS:
        raise ImportValidationError("未知的导入操作。", {"operation": operation})
    if schema_mismatch and operation == "replace" and not confirm_replace_schema:
        raise ImportValidationError(
            "替换整表检测到字段变化，必须先查看差异并显式确认后才能覆盖。",
            {
                "code": REPLACE_SCHEMA_CONFIRMATION_CODE,
                "schemaChange": build_replace_schema_change(connection, table_key, expected, columns),
            },
        )
    total_rows = int(connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(staging_table)}").fetchone()[0])
    before_rows = int(connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(table_key)}").fetchone()[0])
    inserted_rows = overwritten_rows = updated_rows = skipped_rows = duplicate_rows = empty_rows = existing_rows = 0
    selected_fields: list[str] = []
    selected_rule = conflict_rule if conflict_rule in VALID_CONFLICT_RULES else DEFAULT_CONFLICT_RULE
    quality = None
    if operation == "append":
        inserted_rows = insert_records_from_staging(
            connection, table_key, expected, staging_table, operation_context=operation_context
        )
    elif operation == "replace":
        if schema_mismatch:
            schema_change = build_replace_schema_change(connection, table_key, expected, columns)
            inserted_rows = replace_table_schema_from_staging(
                connection,
                table_key,
                staging_table,
                columns,
                schema_change,
                operation_context,
            )
            expected = columns
        else:
            schema_change = None
            connection.execute(f"DELETE FROM {quote_identifier(table_key)}")
            inserted_rows = insert_records_from_staging(
                connection, table_key, expected, staging_table, operation_context=operation_context
            )
        overwritten_rows = before_rows
    else:
        selected_fields = sanitize_unique_fields(unique_fields or [], expected)
        dedup_table = _create_deduped_staging(connection, staging_table, expected, selected_fields)
        with _temporary_import_table(connection, dedup_table):
            quality, plan, _ = preview_staged_merge_plan(
                connection,
                staging_table,
                table_key,
                selected_fields,
                selected_rule,
                compute_target_revision=False,
                prepared_dedup_table=dedup_table,
            )
            if plan["willAbort"]:
                check = (plan.get("review") or {}).get("shopCheck")
                if check and check.get("blocked"):
                    raise ImportValidationError(
                        shop_conflict_message(check),
                        {"code": "IMPORT_MERGE_SHOP_CONFLICT", "tableKey": table_key,
                         "uniqueFields": selected_fields, "conflictRule": selected_rule, "shopCheck": check},
                    )
                raise ImportValidationError(
                    "检测到重复唯一键，已按策略终止导入。",
                    {"duplicateRowsInFile": plan["duplicateRowsInFile"],
                     "existingConflictRows": plan["existingConflictRows"],
                     "emptyKeyRows": plan["emptyKeyRows"]},
                )
            if plan["recoveryRequired"] and not merge_recovery_ready:
                raise ImportValidationError(
                    "合并将修改已有记录，未核实写入前恢复点。请重新预演。",
                    {"code": "WORKSPACE_SNAPSHOT_REQUIRED", "tableKey": table_key},
                )
            join_sql = _join_unique_key_sql("t", "s", selected_fields)
            existing_rows = int(plan["existingConflictRows"])
            duplicate_rows = int(plan["duplicateRowsInFile"])
            empty_rows = int(plan["emptyKeyRows"])
            if selected_rule == "overwrite" and plan["recoveryRequired"]:
                assignments = ", ".join(
                    f"{quote_identifier(column)} = s.{quote_identifier(column)}"
                    for column in expected
                )
                connection.execute(
                    f"UPDATE {quote_identifier(table_key)} AS t SET {assignments} "
                    f"FROM temp.{quote_identifier(dedup_table)} AS s WHERE {join_sql}"
                )
            elif selected_rule == "fillEmpty" and plan["recoveryRequired"]:
                assignments = [
                    f"{quote_identifier(column)} = CASE WHEN {_fillable_column_sql(column)} "
                    f"THEN s.{quote_identifier(column)} ELSE t.{quote_identifier(column)} END"
                    for column in expected
                ]
                connection.execute(
                    f"UPDATE {quote_identifier(table_key)} AS t SET {', '.join(assignments)} "
                    f"FROM temp.{quote_identifier(dedup_table)} AS s WHERE {join_sql}"
                )
                updated_rows = int(plan["updatedRows"])
            overwritten_rows = int(plan["overwrittenRows"])
            not_exists = (
                f"NOT EXISTS (SELECT 1 FROM {quote_identifier(table_key)} t WHERE "
                f"{_join_unique_key_sql('t', 's', selected_fields)})"
            )
            insert_sql = (
                f"INSERT INTO {quote_identifier(table_key)} ({', '.join(quote_identifier(column) for column in expected)}) "
                f"SELECT {', '.join('s.' + quote_identifier(column) for column in expected)} "
                f"FROM temp.{quote_identifier(dedup_table)} s WHERE {not_exists} "
                f"ORDER BY s.{quote_identifier('__row_no')}"
            )
            connection.execute(insert_sql)
            inserted_rows = int(plan["insertedRows"])
            skipped_rows = max(0, total_rows - inserted_rows - overwritten_rows - updated_rows)
    if operation == "merge":
        policy = save_import_policy(connection, table_key, selected_fields, selected_rule)
    else:
        saved_policy = load_import_policy(connection, table_key)
        policy = saved_policy or save_import_policy(connection, table_key, [], DEFAULT_CONFLICT_RULE)
    after_rows = int(connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(table_key)}").fetchone()[0])
    module = connection.execute(
        f"SELECT \"模块键\", \"模块名称\" FROM {quote_identifier(NAV_TABLE)} WHERE \"数据表键\" = ? LIMIT 1",
        (table_key,),
    ).fetchone()
    result = {
        "action": operation,
        "tableKey": table_key,
        "moduleKey": module["模块键"] if module else table_key,
        "tableName": module["模块名称"] if module else table_key,
        "filename": filename,
        "importedRows": total_rows,
        "insertedRows": inserted_rows,
        "overwrittenRows": overwritten_rows,
        "updatedRows": updated_rows,
        "skippedRows": skipped_rows,
        "duplicateRowsInFile": duplicate_rows,
        "emptyKeyRows": empty_rows,
        "existingConflictRows": existing_rows,
        "partialEmptyKeyRows": quality.get("partialEmptyKeyRows", 0) if quality else 0,
        "uniqueKeyProfile": quality,
        "beforeRows": before_rows,
        "afterRows": after_rows,
        "uniqueFields": selected_fields,
        "conflictRule": selected_rule,
        "policy": policy,
    }
    if operation == "replace" and schema_mismatch and schema_change:
        result["schemaChange"] = {
            **schema_change,
            "confirmationRequired": False,
            "confirmed": True,
        }
    return result


def execute_staged_import(
    connection: sqlite3.Connection,
    *,
    staging_table: str,
    filename: str,
    action: str,
    table_key: str = "",
    unique_fields: list[str] | None = None,
    conflict_rule: str = "",
    source: str = "web",
    operation_context: OperationContext | None = None,
    request_key: str = "",
    include_recommendations: bool = True,
    confirm_replace_schema: bool = False,
    merge_recovery_ready: bool = False,
) -> dict:
    columns = staging_columns(connection, staging_table)
    total_rows = int(connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(staging_table)}").fetchone()[0])
    if action == "create":
        result = create_custom_table(
            connection,
            filename,
            columns,
            _staging_samples(connection, staging_table, columns),
            source=source,
            operation_context=operation_context,
            staging_table=staging_table,
            total_records=total_rows,
        )
        result["policy"] = save_import_policy(connection, result["tableKey"], unique_fields or [], conflict_rule)
    else:
        result = merge_staged_table(
            connection,
            table_key,
            filename,
            staging_table,
            operation=action,
            unique_fields=unique_fields,
            conflict_rule=conflict_rule,
            operation_context=operation_context,
            confirm_replace_schema=confirm_replace_schema,
            merge_recovery_ready=merge_recovery_ready,
        )
        # Profiles are derived data.  A write can also change calculated fields
        # in other tables, so invalidate the workspace cache and let users
        # explicitly request the next analysis.
        invalidate_field_profiles(connection)
    if operation_context:
        operation_context.progress("metadata", 88, "正在刷新字段语义和导入收据")
    if include_recommendations:
        result["postImportRecommendations"] = build_post_import_recommendations(connection, result["tableKey"])
    if request_key:
        result["requestKey"] = str(request_key).strip()
    receipt = record_import_job(connection, result, source=source)
    result["jobKey"] = receipt["jobKey"]
    return result
