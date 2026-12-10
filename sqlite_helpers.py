from typing import Any

from storage_engine import quote_sql_identifier as quote_identifier
from workspace_database import (
    WorkspaceDatabaseConnection,
    WorkspaceRow,
    database_table_columns as table_columns,
    database_table_exists as table_exists,
)


def row_to_dict(row: WorkspaceRow) -> dict[str, Any]:
    """Normalize query/config rows, preserving named lookup and null semantics."""
    items = row.items() if type(row) is WorkspaceRow else ((key, row[key]) for key in row.keys())
    return {key: "" if value is None else value for key, value in items}


def table_data_columns(connection: WorkspaceDatabaseConnection, table_name: str) -> list[str]:
    """Return data columns in storage order, omitting the workspace row ID."""
    return [column for column in table_columns(connection, table_name) if column != "id"]


def table_count(connection: WorkspaceDatabaseConnection, table_name: str) -> int:
    if not table_exists(connection, table_name):
        return 0
    return int(connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(table_name)}").fetchone()[0] or 0)


def next_sort(connection: WorkspaceDatabaseConnection, table_name: str, column: str = "排序") -> int:
    if not table_exists(connection, table_name) or column not in table_columns(connection, table_name):
        return 10
    return int(
        connection.execute(
            f"SELECT COALESCE(MAX({quote_identifier(column)}), 0) + 10 FROM {quote_identifier(table_name)}"
        ).fetchone()[0]
        or 10
    )
