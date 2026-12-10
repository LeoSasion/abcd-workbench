from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

from deterministic_json import compact_sorted_json
from analysis_planner import build_analysis_plan
from business_knowledge import KNOWLEDGE_TABLE
from operation_runtime import OperationValidationError, TaskHandlerDefinition
from settings_registry import load_settings_state
from sqlite_helpers import quote_identifier
from storage_engine import WorkspaceStorageDescriptor
from workspace_database import database_table_columns, database_table_names, workspace_database
from web_agent.application_service import execute_web_agent_workflow_step
from web_agent.context import (
    WebAgentContextReceipt,
    activate_web_agent_context_receipt,
    build_web_agent_context_receipt,
    validate_web_agent_context_receipt,
)
from workspace_schema import (
    CALCULATED_FIELD_TABLE,
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    METRIC_TABLE,
    NAV_TABLE,
    RELATION_TABLE,
    SEMANTIC_FIELD_TABLE,
    TABLE_FIELD_TABLE,
    TABLE_VIEW_TABLE,
    TALENT_MAP_TABLE,
)


class WebAgentWorkerContext(Protocol):
    trusted_context: Mapping[str, Any]
    task_spec: Any

    def check_canceled(self) -> None: ...

    def progress(
        self,
        stage: str,
        progress: int | None,
        message: str,
        data: Mapping[str, Any] | None = None,
    ) -> None: ...


WebAgentWorkerHandler = Callable[
    [WebAgentWorkerContext, Mapping[str, Any]],
    Mapping[str, Any] | None,
]

WEB_AGENT_CONTEXT_METADATA_TABLES = tuple(dict.fromkeys((
    NAV_TABLE,
    TABLE_VIEW_TABLE,
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    TABLE_FIELD_TABLE,
    SEMANTIC_FIELD_TABLE,
    METRIC_TABLE,
    CALCULATED_FIELD_TABLE,
    TALENT_MAP_TABLE,
    RELATION_TABLE,
    KNOWLEDGE_TABLE,
)))


def _context_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _context_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_context_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        normalized = [_context_value(item) for item in value]
        return sorted(normalized, key=_canonical_context_json)
    if isinstance(value, bytes):
        return {
            "bytes": len(value),
            "digest": f"sha256:{hashlib.sha256(value).hexdigest()}",
        }
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _canonical_context_json(value: Any) -> str:
    return compact_sorted_json(_context_value(value))


def _context_digest(value: Any) -> str:
    return f"sha256:{hashlib.sha256(_canonical_context_json(value).encode('utf-8')).hexdigest()}"


def _metadata_rows_digest(rows: Iterable[Iterable[Any]]) -> tuple[int, str]:
    encoded_rows = sorted(_canonical_context_json(list(row)) for row in rows)
    # Hash the same compact JSON array without re-encoding its sorted rows.
    digest = hashlib.sha256(b"[")
    separator = b""
    for row in encoded_rows:
        digest.update(separator)
        digest.update(row.encode("utf-8"))
        separator = b","
    digest.update(b"]")
    return len(encoded_rows), f"sha256:{digest.hexdigest()}"


def load_web_agent_operation_context(
    project_root: Path,
    default_db_path: Path,
    *,
    user_workspace_key: str,
    workspace_key: str,
) -> tuple[dict[str, Any], WebAgentContextReceipt]:
    settings = load_settings_state(project_root, default_db_path, user_workspace_key, workspace_key)
    receipt = build_web_agent_context_receipt(
        str(settings["effective"]["domainEnhancementPackKey"]),
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
    )
    return settings, receipt


def build_web_agent_operation_context_digest(
    database_path: Path | str,
    *,
    settings: Mapping[str, Any],
    web_agent_context_receipt: Mapping[str, Any],
) -> str:
    path = Path(database_path).resolve()
    if not path.is_file():
        raise OperationValidationError(f"任务上下文数据库不存在：{path.name}")
    if path.suffix.lower() != ".duckdb":
        raise OperationValidationError("WebAgent 任务上下文只支持 DuckDB 业务工作区")
    receipt = validate_web_agent_context_receipt(web_agent_context_receipt)
    receipt_scope = receipt["scope"]
    descriptor = WorkspaceStorageDescriptor(
        engine="duckdb",
        database_path=path,
        user_workspace_key=receipt_scope["userWorkspaceKey"],
        workspace_key=receipt_scope["workspaceKey"],
    )
    with workspace_database(
        descriptor,
        read_only=True,
        purpose="query",
        project_root=Path(__file__).resolve().parents[1],
    ) as connection:
        if connection.engine != "duckdb":
            raise OperationValidationError("WebAgent 任务上下文拒绝非 DuckDB 业务连接")
        table_schema_rows = connection.execute(
            """
            SELECT 'table', table_name, table_name, COALESCE(sql, '')
            FROM duckdb_tables()
            WHERE internal = false AND temporary = false AND schema_name = current_schema()
            ORDER BY table_name
            """
        ).fetchall()
        index_schema_rows = connection.execute(
            """
            SELECT 'index', index_name, table_name, COALESCE(sql, '')
            FROM duckdb_indexes()
            WHERE schema_name = current_schema()
            ORDER BY index_name, table_name
            """
        ).fetchall()
        schema_rows = [list(row) for row in (*table_schema_rows, *index_schema_rows)]
        existing_tables = set(database_table_names(connection))
        metadata_summary: list[dict[str, Any]] = []
        for table_name in WEB_AGENT_CONTEXT_METADATA_TABLES:
            if table_name not in existing_tables:
                continue
            columns = database_table_columns(connection, table_name)
            selected_columns = ", ".join(
                quote_identifier(column)
                for column in columns
            )
            rows = connection.execute(f"SELECT {selected_columns} FROM {quote_identifier(table_name)}") if columns else ()
            row_count, rows_digest = _metadata_rows_digest(rows)
            metadata_summary.append({
                "table": table_name,
                "columns": columns,
                "rowCount": row_count,
                "digest": rows_digest,
            })

    settings_value = (
        settings.get("effective")
        if isinstance(settings.get("effective"), Mapping)
        else settings
    )
    return _context_digest({
        "schemaVersion": 2,
        "databaseSchemaDigest": _context_digest(schema_rows),
        "metadata": metadata_summary,
        "settings": settings_value,
        "webAgentContext": receipt,
    })


def _trusted_web_agent_context(
    context: WebAgentWorkerContext,
) -> tuple[Path, str, dict[str, Any], dict[str, Any]]:
    trusted = (
        context.trusted_context
        if isinstance(context.trusted_context, Mapping)
        else {}
    )
    database_path = str(trusted.get("databasePath") or "").strip()
    if not database_path:
        raise OperationValidationError("受控 Worker 缺少可信数据库上下文")
    workspace_key = str(trusted.get("workspaceKey") or "").strip()
    user_workspace_key = str(trusted.get("userWorkspaceKey") or "").strip()
    if workspace_key and workspace_key != context.task_spec.scope.workspace_key:
        raise OperationValidationError("可信工作区与 TaskSpec.scope 不一致")
    if (
        user_workspace_key
        and user_workspace_key != context.task_spec.scope.user_workspace_key
    ):
        raise OperationValidationError("可信用户工作区与 TaskSpec.scope 不一致")
    receipt = validate_web_agent_context_receipt(
        trusted.get("webAgentContextReceipt")
    )
    receipt_scope = receipt["scope"]
    if (
        receipt_scope["userWorkspaceKey"]
        != context.task_spec.scope.user_workspace_key
        or receipt_scope["workspaceKey"]
        != context.task_spec.scope.workspace_key
    ):
        raise OperationValidationError(
            "WebAgent 上下文回执与 TaskSpec.scope 不一致"
        )
    workspace_info = (
        trusted.get("workspaceInfo")
        if isinstance(trusted.get("workspaceInfo"), Mapping)
        else {}
    )
    return (
        Path(database_path).resolve(),
        workspace_key or context.task_spec.scope.workspace_key,
        dict(workspace_info),
        receipt,
    )


def plan_web_agent_analysis(
    context: WebAgentWorkerContext,
    payload: Mapping[str, Any],
) -> Mapping[str, Any]:
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        raise OperationValidationError("分析任务缺少 prompt")
    database_path, workspace_key, workspace_info, receipt = (
        _trusted_web_agent_context(context)
    )
    context.progress("planning", 10, "正在读取当前沙盒的 WebAgent 语义上下文")
    with activate_web_agent_context_receipt(receipt) as active_receipt:
        result = build_analysis_plan(
            prompt,
            database_path,
            workspace_key=workspace_key,
            workspace_info=workspace_info,
        )
        result["webAgentContextReceipt"] = active_receipt
    context.check_canceled()
    context.progress("finalizing", 95, "正在整理分析计划")
    return result


def execute_web_agent_task(
    context: WebAgentWorkerContext,
    payload: Mapping[str, Any],
) -> Mapping[str, Any]:
    database_path, workspace_key, workspace_info, receipt = (
        _trusted_web_agent_context(context)
    )
    return execute_web_agent_workflow_step(
        context,
        payload,
        database_path=database_path,
        workspace_key=workspace_key,
        workspace_info=workspace_info,
        web_agent_context_receipt=receipt,
    )


WEB_AGENT_WORKER_HANDLERS: dict[str, WebAgentWorkerHandler] = {
    "web-agent.plan-analysis": plan_web_agent_analysis,
    "web-agent.ask": execute_web_agent_task,
    "web-agent.plan": execute_web_agent_task,
    "web-agent.match-update": execute_web_agent_task,
    "web-agent.action-confirmation": execute_web_agent_task,
    "web-agent.action-result": execute_web_agent_task,
}


def web_agent_handler_definitions() -> tuple[TaskHandlerDefinition, ...]:
    return tuple(
        TaskHandlerDefinition(
            kind=kind,
            execute=handler,
            allowed_backends=frozenset({"process", "thread"}),
        )
        for kind, handler in WEB_AGENT_WORKER_HANDLERS.items()
    )
