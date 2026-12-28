from __future__ import annotations

import ast
import hashlib
import logging
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence

from storage_engine import (
    StorageReadOnlyViolation,
    WorkspaceStorageDescriptor,
    quote_identifier,
    workspace_store,
)


class WorkspaceDatabaseContractError(RuntimeError):
    """Raised when a caller relies on an engine-specific DB-API behaviour."""

    code = "WORKSPACE_DATABASE_CONTRACT_ERROR"


class WorkspaceDatabaseUnsupported(WorkspaceDatabaseContractError):
    code = "WORKSPACE_DATABASE_FEATURE_UNSUPPORTED"


@dataclass(frozen=True)
class DatabaseCapabilities:
    engine: str
    mapping_rows: bool = True
    exact_single_statement_rowcount: bool = True
    exact_plain_insert_executemany_rowcount: bool = True
    supports_interrupt: bool = True
    supports_savepoints: bool = True
    supports_progress_handler: bool = True
    supports_native_lastrowid: bool = True


@dataclass(frozen=True)
class DatabaseColumn:
    ordinal: int
    name: str
    data_type: str
    not_null: bool
    default_value: Any
    primary_key: bool


@dataclass(frozen=True)
class DatabaseIndex:
    name: str
    table_name: str
    unique: bool
    primary: bool
    columns: tuple[str, ...]
    expressions: tuple[str, ...]
    sql: str = ""
    partial: bool = False


DUCKDB_CAPABILITIES = DatabaseCapabilities(
    engine="duckdb",
    supports_savepoints=False,
    supports_progress_handler=False,
    supports_native_lastrowid=False,
)


_LEADING_COMMENTS = re.compile(r"\A\s*(?:(?:--[^\r\n]*(?:\r?\n|\Z))|(?:/\*.*?\*/))\s*", re.DOTALL)
_RETURNING = re.compile(r"\bRETURNING\b", re.IGNORECASE)
_DUCKDB_UNSUPPORTED_SQL: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\bAUTOINCREMENT\b", re.IGNORECASE),
        "DuckDB 不支持 AUTOINCREMENT；请为整数主键建立 SEQUENCE 和 DEFAULT nextval(...)。",
    ),
    (
        re.compile(r"\blast_insert_rowid\s*\(", re.IGNORECASE),
        "DuckDB 不支持 last_insert_rowid()；请使用 INSERT ... RETURNING 和 execute_insert_returning_id()。",
    ),
    (
        re.compile(r"\A\s*(?:SAVEPOINT|ROLLBACK\s+TO|RELEASE\s+(?:SAVEPOINT\s+)?)\b", re.IGNORECASE),
        "DuckDB 不支持 SAVEPOINT；请把审计和业务写入重构为单层事务。",
    ),
    (
        re.compile(r"\A\s*PRAGMA\s+(?:index_list|index_info)\b", re.IGNORECASE),
        "DuckDB 不提供 SQLite index_list/index_info PRAGMA；请使用 list_database_indexes()。",
    ),
    (
        re.compile(r"\A\s*PRAGMA\s+integrity_check\b", re.IGNORECASE),
        "DuckDB 不提供 SQLite integrity_check PRAGMA；请使用对应 SnapshotAdapter.validate_database()。",
    ),
)


def _statement_text(sql: str) -> str:
    text = str(sql or "")
    previous = None
    while text != previous:
        previous = text
        text = _LEADING_COMMENTS.sub("", text, count=1)
    return text.strip()


def _statement_kind(sql: str) -> str:
    match = re.match(r"([A-Za-z]+)", _statement_text(sql))
    return match.group(1).upper() if match else ""


def _guard_duckdb_sql(sql: str) -> None:
    statement = _statement_text(sql)
    for pattern, message in _DUCKDB_UNSUPPORTED_SQL:
        if pattern.search(statement):
            raise WorkspaceDatabaseUnsupported(message)


_ASCII_IDENTIFIER_FOLD = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def duckdb_identifier_key(name: str) -> str:
    """DuckDB folds ASCII letters only, even for quoted column names."""
    return name.lower() if name.isascii() else name.translate(_ASCII_IDENTIFIER_FOLD)


class WorkspaceRow:
    """A detached row with sqlite3.Row-compatible value iteration and key lookup."""

    __slots__ = ("_columns", "_lookup", "_values")

    def __init__(self, columns: Sequence[str], values: Sequence[Any]) -> None:
        normalized_columns = tuple(str(column) for column in columns)
        normalized_values = tuple(values)
        if len(normalized_columns) != len(normalized_values):
            raise ValueError("字段数量与行值数量不一致")
        lookup: dict[str, int] = {}
        for index, column in enumerate(normalized_columns):
            lookup.setdefault(duckdb_identifier_key(column), index)
        self._columns = normalized_columns
        self._lookup = lookup
        self._values = normalized_values

    @classmethod
    def _from_cursor(
        cls,
        columns: tuple[str, ...],
        lookup: dict[str, int],
        values: Sequence[Any],
    ) -> WorkspaceRow:
        """Build a row from cursor-normalized metadata shared by every result row."""

        normalized_values = tuple(values)
        if len(columns) != len(normalized_values):
            raise ValueError("字段数量与行值数量不一致")
        row = cls.__new__(cls)
        row._columns = columns
        row._lookup = lookup
        row._values = normalized_values
        return row

    def __getitem__(self, key: int | slice | str) -> Any:
        if isinstance(key, (int, slice)):
            return self._values[key]
        index = self._lookup.get(duckdb_identifier_key(str(key)))
        if index is None:
            raise IndexError(f"未找到字段：{key}")
        return self._values[index]

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"WorkspaceRow({dict(self)!r})"

    def keys(self) -> list[str]:
        return list(self._columns)

    def items(self) -> Iterator[tuple[str, Any]]:
        """Iterate named values directly when columns have no case-insensitive collisions."""
        values = self._values if len(self._lookup) == len(self._columns) else (self[key] for key in self._columns)
        return zip(self._columns, values)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except IndexError:
            return default


class WorkspaceDatabaseCursor:
    def __init__(
        self,
        connection: WorkspaceDatabaseConnection,
        raw_cursor: Any | None = None,
        *,
        sql: str = "",
        buffered_rows: Sequence[Sequence[Any]] | None = None,
        rowcount: int | None = None,
        lastrowid: Any = None,
        lastrowid_available: bool = False,
    ) -> None:
        self._connection = connection
        self._raw_cursor = raw_cursor
        self._sql = sql
        self._description = tuple(getattr(raw_cursor, "description", None) or ())
        self._columns = tuple(str(item[0]) for item in self._description)
        self._column_lookup: dict[str, int] = {}
        for index, column in enumerate(self._columns):
            self._column_lookup.setdefault(duckdb_identifier_key(column), index)
        self._buffer = list(buffered_rows) if buffered_rows is not None else None
        self._buffer_offset = 0
        raw_rowcount = getattr(raw_cursor, "rowcount", -1)
        self._rowcount = int(rowcount) if rowcount is not None else int(
            -1 if raw_rowcount is None else raw_rowcount
        )
        self._lastrowid = lastrowid
        self._lastrowid_available = lastrowid_available
        self.arraysize = 1
        self._closed = False

    @property
    def description(self) -> tuple[Any, ...] | None:
        return self._description or None

    @property
    def rowcount(self) -> int:
        return self._rowcount

    @property
    def lastrowid(self) -> Any:
        if self._lastrowid_available:
            return self._lastrowid
        raise WorkspaceDatabaseContractError(
            "DuckDB 没有隐式 lastrowid；INSERT 必须使用 RETURNING 或 execute_insert_returning_id()。"
        )

    def _adopt(self, other: WorkspaceDatabaseCursor) -> WorkspaceDatabaseCursor:
        self._raw_cursor = other._raw_cursor
        self._sql = other._sql
        self._description = other._description
        self._columns = other._columns
        self._column_lookup = other._column_lookup
        self._buffer = other._buffer
        self._buffer_offset = other._buffer_offset
        self._rowcount = other._rowcount
        self._lastrowid = other._lastrowid
        self._lastrowid_available = other._lastrowid_available
        self._closed = False
        return self

    def execute(self, sql: str, parameters: Sequence[Any] | None = None) -> WorkspaceDatabaseCursor:
        return self._adopt(self._connection.execute(sql, parameters))

    def executemany(self, sql: str, parameters: Iterable[Sequence[Any]]) -> WorkspaceDatabaseCursor:
        return self._adopt(self._connection.executemany(sql, parameters))

    def _map_row(self, row: Any | None) -> WorkspaceRow | None:
        if row is None:
            return None
        if isinstance(row, WorkspaceRow):
            return row
        return WorkspaceRow._from_cursor(self._columns, self._column_lookup, row)

    def fetchone(self) -> WorkspaceRow | None:
        self._require_open_result()
        if self._buffer is not None:
            if self._buffer_offset >= len(self._buffer):
                return None
            row = self._buffer[self._buffer_offset]
            self._buffer_offset += 1
            return self._map_row(row)
        return self._map_row(self._raw_cursor.fetchone())

    def fetchmany(self, size: int | None = None) -> list[WorkspaceRow]:
        self._require_open_result()
        limit = max(0, int(self.arraysize if size is None else size))
        if self._buffer is not None:
            end = min(len(self._buffer), self._buffer_offset + limit)
            rows = self._buffer[self._buffer_offset:end]
            self._buffer_offset = end
        else:
            rows = self._raw_cursor.fetchmany(limit)
        return [self._map_row(row) for row in rows if row is not None]

    def fetchall(self) -> list[WorkspaceRow]:
        self._require_open_result()
        if self._buffer is not None:
            rows = self._buffer[self._buffer_offset:]
            self._buffer_offset = len(self._buffer)
        else:
            rows = self._raw_cursor.fetchall()
        return [self._map_row(row) for row in rows if row is not None]

    def _require_open_result(self) -> None:
        if self._closed:
            raise WorkspaceDatabaseContractError("游标已经关闭")
        if self._raw_cursor is None and self._buffer is None:
            raise WorkspaceDatabaseContractError("游标尚未执行 SQL")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True

    def __iter__(self) -> WorkspaceDatabaseCursor:
        return self

    def __next__(self) -> WorkspaceRow:
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row


class WorkspaceDatabaseConnection:
    def __init__(
        self,
        descriptor: WorkspaceStorageDescriptor,
        raw_connection: Any,
        *,
        close_manager: Any | None = None,
        close_on_context_exit: bool = False,
        read_only: bool = False,
    ) -> None:
        if descriptor.engine != "duckdb":
            raise WorkspaceDatabaseUnsupported(
                "普通工作区数据库连接仅支持 DuckDB；SQLite 仅用于显式离线迁移"
            )
        self.descriptor = descriptor
        self.engine = descriptor.engine
        self.capabilities = DUCKDB_CAPABILITIES
        self._raw_connection = raw_connection
        self._close_manager = close_manager
        self._close_on_context_exit = bool(close_on_context_exit)
        self._read_only = bool(read_only)
        self._closed = False
        self._context_depth = 0
        self._transaction_active = False
        self._rollback_only = False
        self._after_commit_actions: list[Callable[[], None]] = []
        self._duckdb_total_changes = 0
        self._snapshot_columns: dict[str, list[str]] | None = None
        self.snapshot_cache: dict | None = None

    @property
    def read_only(self) -> bool:
        return self._read_only

    @property
    def raw_connection(self) -> Any:
        return self._raw_connection

    @property
    def in_transaction(self) -> bool:
        return self._transaction_active

    @property
    def managed_context_transaction(self) -> bool:
        """Whether DuckDB's adapter-owned ``with connection`` transaction is active."""

        return bool(
            self._context_depth > 0
            and self._transaction_active
        )

    @property
    def total_changes(self) -> int:
        return self._duckdb_total_changes

    def _ensure_context_transaction(self) -> None:
        if (
            not self._read_only
            and self._context_depth > 0
            and not self._transaction_active
        ):
            self._raw_connection.execute("BEGIN TRANSACTION")
            self._transaction_active = True

    @contextmanager
    def consistent_read(self) -> Iterator[None]:
        """Keep a multi-query read on one snapshot without closing the caller's transaction."""
        self._require_open()
        self._ensure_context_transaction()
        if self.in_transaction:
            yield
        elif self.read_only:
            with self.read_snapshot():
                yield
        else:
            self.execute("BEGIN TRANSACTION")
            try:
                yield
            finally:
                self.rollback()

    @contextmanager
    def read_snapshot(self, *, preload_columns: bool = False) -> Iterator[None]:
        if not self._read_only or self._transaction_active:
            raise WorkspaceDatabaseUnsupported("只读快照需要空闲的只读连接")
        with self._raw_connection.read_snapshot():
            self._transaction_active = True
            self.snapshot_cache = {}
            try:
                if preload_columns:
                    # One catalogue read for multi-table planning, scoped exclusively
                    # to this read transaction. Views and attached databases are excluded.
                    rows = self.execute("""
                        SELECT c.table_name, c.column_name
                        FROM duckdb_columns() c
                        JOIN duckdb_tables() t ON t.database_name = c.database_name
                            AND t.schema_name = c.schema_name AND t.table_oid = c.table_oid
                        WHERE t.database_name = current_database() AND t.schema_name = current_schema()
                            AND NOT t.temporary
                        ORDER BY c.table_name, c.column_index
                    """).fetchall()
                    self._snapshot_columns = {}
                    for row in rows:
                        self._snapshot_columns.setdefault(str(row[0]), []).append(str(row[1]))
                yield
            finally:
                self._snapshot_columns = None
                self.snapshot_cache = None
                self._transaction_active = False

    def _guard_read_only_sql(self, sql: str) -> None:
        if not self._read_only:
            return
        validator = getattr(self._raw_connection, "validate_read_only_sql", None)
        if not callable(validator):
            raise WorkspaceDatabaseUnsupported(
                "DuckDB 只读连接缺少受控 SQL 验证器，已拒绝执行"
            )
        try:
            validator(sql)
        except StorageReadOnlyViolation as error:
            raise WorkspaceDatabaseUnsupported(str(error)) from error

    def _ensure_implicit_write_transaction(self, kind: str) -> None:
        # sqlite3 begins a transaction on the first DML statement and keeps it
        # open until commit/rollback. DuckDB defaults to statement autocommit,
        # so reproduce sqlite3's unit-of-work boundary for existing callers.
        if (
            kind in {"INSERT", "UPDATE", "DELETE", "MERGE", "REPLACE"}
            and not self._transaction_active
        ):
            self._raw_connection.execute("BEGIN TRANSACTION")
            self._transaction_active = True

    def execute(self, sql: str, parameters: Sequence[Any] | None = None) -> WorkspaceDatabaseCursor:
        self._require_open()
        self._guard_read_only_sql(sql)
        _guard_duckdb_sql(sql)
        self._ensure_context_transaction()
        kind = _statement_kind(sql)
        self._ensure_implicit_write_transaction(kind)
        values: Sequence[Any] = list(parameters or ())
        try:
            raw_cursor = self._raw_connection.execute(sql, values)
        except BaseException as error:
            if (
                kind in {"COMMIT", "END"}
                and type(error).__name__ == "TransactionException"
                and str(error).startswith("TransactionContext Error: Failed to commit:")
            ):
                self._rollback_failed_commit(error)
            raise
        self._track_transaction_statement(kind)
        return self._duckdb_cursor(raw_cursor, sql, kind)

    def _duckdb_cursor(self, raw_cursor: Any, sql: str, kind: str) -> WorkspaceDatabaseCursor:
        is_dml = kind in {"INSERT", "UPDATE", "DELETE", "MERGE", "REPLACE"}
        if not is_dml:
            return WorkspaceDatabaseCursor(self, raw_cursor, sql=sql)
        if _RETURNING.search(sql):
            rows = raw_cursor.fetchall()
            rowcount = len(rows)
            self._duckdb_total_changes += rowcount
            lastrowid_available = kind in {"INSERT", "REPLACE"} and len(rows) == 1 and len(rows[0]) >= 1
            return WorkspaceDatabaseCursor(
                self,
                raw_cursor,
                sql=sql,
                buffered_rows=rows,
                rowcount=rowcount,
                lastrowid=rows[0][0] if lastrowid_available else None,
                lastrowid_available=lastrowid_available,
            )
        count_row = raw_cursor.fetchone()
        rowcount = int(count_row[0]) if count_row and len(count_row) == 1 else -1
        if rowcount >= 0:
            self._duckdb_total_changes += rowcount
        return WorkspaceDatabaseCursor(self, raw_cursor, sql=sql, buffered_rows=(), rowcount=rowcount)

    def executemany(self, sql: str, parameters: Iterable[Sequence[Any]]) -> WorkspaceDatabaseCursor:
        self._require_open()
        self._guard_read_only_sql(sql)
        parameter_rows = [tuple(row) for row in parameters]
        if not parameter_rows:
            return WorkspaceDatabaseCursor(self, sql=sql, buffered_rows=(), rowcount=0)
        _guard_duckdb_sql(sql)
        if _RETURNING.search(sql):
            raise WorkspaceDatabaseUnsupported(
                "DuckDB executemany(... RETURNING ...) 只保留最后一次结果；请改用集合式 INSERT ... SELECT。"
            )
        self._ensure_context_transaction()
        kind = _statement_kind(sql)
        self._ensure_implicit_write_transaction(kind)
        raw_cursor = self._raw_connection.executemany(sql, parameter_rows)
        self._track_transaction_statement(kind)
        plain_insert = kind == "INSERT" and not re.search(
            r"\b(?:OR\s+IGNORE|ON\s+CONFLICT|SELECT)\b", sql, re.IGNORECASE
        )
        rowcount = len(parameter_rows) if plain_insert else -1
        if rowcount >= 0:
            self._duckdb_total_changes += rowcount
        return WorkspaceDatabaseCursor(self, raw_cursor, sql=sql, buffered_rows=(), rowcount=rowcount)

    def cursor(self) -> WorkspaceDatabaseCursor:
        self._require_open()
        return WorkspaceDatabaseCursor(self)

    def after_commit(self, action: Callable[[], None]) -> None:
        """Run an external side effect after this transaction commits."""
        self._require_open()
        if not self._transaction_active:
            raise WorkspaceDatabaseContractError("提交后操作必须绑定当前事务")
        self._after_commit_actions.append(action)

    def commit(self) -> None:
        self._require_open()
        if self._read_only:
            raise WorkspaceDatabaseUnsupported("DuckDB 只读连接不允许 commit")
        try:
            self._raw_connection.commit()
        except BaseException as error:
            self._rollback_failed_commit(error)
            raise
        self._finish_commit()

    def _finish_commit(self) -> None:
        self._transaction_active = False
        self._rollback_only = False
        actions, self._after_commit_actions = self._after_commit_actions, []
        for action in actions:
            try:
                action()
            except Exception:
                logging.getLogger(__name__).exception("工作区事务提交后操作失败")

    def _rollback_failed_commit(self, error: BaseException) -> None:
        try:
            self.rollback()
        except BaseException as cleanup_error:
            # DuckDB may abort the transaction before reporting a commit failure.
            if (
                type(cleanup_error).__name__ == "TransactionException"
                and str(cleanup_error) == "TransactionContext Error: cannot rollback - no transaction is active"
            ):
                self._transaction_active = False
                self._rollback_only = False
            else:
                error.add_note(f"DuckDB 提交失败后的回滚也失败：{cleanup_error}")

    def rollback(self) -> None:
        self._require_open()
        self._after_commit_actions.clear()
        self._raw_connection.rollback()
        self._transaction_active = False
        self._rollback_only = False

    def interrupt(self) -> None:
        self._require_open()
        self._raw_connection.interrupt()

    def executescript(self, sql_script: str) -> Any:
        raise WorkspaceDatabaseUnsupported(
            "DuckDB 不提供与 sqlite3.executescript 相同的原子合同；请拆成显式 execute 并使用外层事务。"
        )

    def set_progress_handler(self, handler: Any, instructions: int) -> None:
        raise WorkspaceDatabaseUnsupported(
            "DuckDB 不支持 sqlite3 progress handler；请由任务调度器调用 connection.interrupt()。"
        )

    def create_function(
        self,
        name: str,
        num_params: int,
        function: Any,
        *,
        deterministic: bool = False,
    ) -> None:
        self._require_open()
        raise WorkspaceDatabaseUnsupported(
            "DuckDB 不兼容 sqlite3.create_function；请使用引擎原生 SQL 或显式注册 DuckDB UDF。"
        )

    def _track_transaction_statement(self, kind: str) -> None:
        if kind == "BEGIN":
            self._transaction_active = True
        elif kind in {"COMMIT", "END"}:
            self._finish_commit()
        elif kind == "ROLLBACK":
            self._after_commit_actions.clear()
            self._transaction_active = False
            self._rollback_only = False

    def _require_open(self) -> None:
        if self._closed:
            raise WorkspaceDatabaseContractError("数据库连接已经关闭")

    def close(self) -> None:
        if self._closed:
            return
        if self._transaction_active:
            self.rollback()
        self._closed = True
        if self._close_manager is not None:
            manager, self._close_manager = self._close_manager, None
            manager.__exit__(None, None, None)
        else:
            self._raw_connection.close()

    def __enter__(self) -> WorkspaceDatabaseConnection:
        self._require_open()
        self._context_depth += 1
        if self._context_depth == 1 and not self._read_only:
            self._ensure_context_transaction()
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> bool:
        if self._context_depth <= 0:
            return False
        if self._read_only:
            self._context_depth -= 1
            if self._context_depth == 0 and self._close_on_context_exit:
                self.close()
            return False
        if exc_type is not None:
            self._rollback_only = True
        self._context_depth -= 1
        if self._context_depth == 0:
            try:
                if self._transaction_active:
                    if self._rollback_only:
                        self.rollback()
                    else:
                        self.commit()
            finally:
                self._transaction_active = False
                self._rollback_only = False
                if self._close_on_context_exit:
                    self.close()
        return False


def connect_workspace_database(
    descriptor: WorkspaceStorageDescriptor,
    *,
    read_only: bool = False,
    purpose: str = "query",
    project_root: Path | None = None,
    close_on_context_exit: bool = False,
) -> WorkspaceDatabaseConnection:
    if descriptor.engine != "duckdb":
        raise WorkspaceDatabaseUnsupported(
            "普通工作区数据库连接仅支持 DuckDB；SQLite 仅用于显式离线迁移"
        )
    manager = workspace_store(descriptor, project_root=project_root).connect(
        read_only=read_only,
        purpose=purpose,
    )
    raw_connection = manager.__enter__()
    try:
        return WorkspaceDatabaseConnection(
            descriptor,
            raw_connection,
            close_manager=manager,
            close_on_context_exit=close_on_context_exit,
            read_only=read_only,
        )
    except Exception:
        manager.__exit__(*__import__("sys").exc_info())
        raise


@contextmanager
def workspace_database(
    descriptor: WorkspaceStorageDescriptor,
    *,
    read_only: bool = False,
    purpose: str = "query",
    project_root: Path | None = None,
) -> Iterator[WorkspaceDatabaseConnection]:
    connection = connect_workspace_database(
        descriptor,
        read_only=read_only,
        purpose=purpose,
        project_root=project_root,
    )
    try:
        yield connection
    finally:
        connection.close()


def _require_duckdb_connection(connection: Any) -> None:
    if getattr(connection, "engine", "") != "duckdb":
        raise WorkspaceDatabaseUnsupported(
            "普通工作区数据库操作仅支持 DuckDB；SQLite 仅用于显式离线迁移"
        )


def execute_insert_returning_id(
    connection: Any,
    sql: str,
    parameters: Sequence[Any] | None = None,
    *,
    id_column: str = "id",
) -> Any:
    _require_duckdb_connection(connection)
    if _statement_kind(sql) != "INSERT":
        raise WorkspaceDatabaseContractError("execute_insert_returning_id() 只接受 INSERT")
    if _RETURNING.search(sql):
        raise WorkspaceDatabaseContractError("由 execute_insert_returning_id() 统一追加 RETURNING，请勿重复声明")
    statement = str(sql).strip().rstrip(";")
    cursor = connection.execute(f"{statement} RETURNING {quote_identifier(id_column)}", parameters)
    row = cursor.fetchone()
    if row is None or cursor.fetchone() is not None:
        raise WorkspaceDatabaseContractError("INSERT ... RETURNING 必须且只能返回一行")
    return row[0]


def engine_identity_column_sql(
    connection: Any,
    table_name: str,
    *,
    column_name: str = "id",
) -> str:
    """Return an integer identity definition supported by the active engine.

    DuckDB deliberately has no SQLite-style ``AUTOINCREMENT``.  A stable,
    table-scoped sequence keeps new DuckDB workspaces and migrated workspaces
    on the same explicit identity contract; callers still use ``RETURNING`` to
    observe the assigned value.
    """

    _require_duckdb_connection(connection)
    identity = f"{table_name}\0{column_name}".encode("utf-8")
    sequence_name = f"abcd_seq_{hashlib.sha256(identity).hexdigest()[:20]}"
    connection.execute(f"CREATE SEQUENCE IF NOT EXISTS {quote_identifier(sequence_name)}")
    literal = sequence_name.replace("'", "''")
    return f"BIGINT PRIMARY KEY DEFAULT nextval('{literal}')"


_DUCKDB_ADD_COLUMN_TYPE = re.compile(
    r"\A(?P<type>[A-Za-z][A-Za-z0-9_]*(?:\s*\([^()]*\))?)(?P<rest>.*)\Z",
    re.DOTALL,
)
_DUCKDB_ADD_COLUMN_FORBIDDEN = re.compile(
    r"\b(?:PRIMARY\s+KEY|UNIQUE|REFERENCES|CHECK|GENERATED|COLLATE)\b",
    re.IGNORECASE,
)


def add_database_column(
    connection: Any,
    table_name: str,
    column_name: str,
    definition: str,
) -> None:
    """Add a backwards-compatible column without weakening DuckDB constraints.

    DuckDB 1.5 does not accept a constrained ``ADD COLUMN`` in one statement.
    For the migration declarations used by ABCD, add the nullable column first,
    backfill the declared default, then apply DEFAULT and NOT NULL explicitly.
    Constraints that cannot be reproduced by this sequence fail closed.
    """

    _require_duckdb_connection(connection)
    normalized = str(definition or "").strip().rstrip(";")
    if not normalized:
        raise WorkspaceDatabaseContractError("新增字段必须声明数据类型")
    table_sql = quote_identifier(table_name)
    column_sql = quote_identifier(column_name)
    if _DUCKDB_ADD_COLUMN_FORBIDDEN.search(normalized):
        raise WorkspaceDatabaseUnsupported(
            f"DuckDB 字段迁移不支持在 ADD COLUMN 中声明该约束：{normalized}"
        )
    match = _DUCKDB_ADD_COLUMN_TYPE.fullmatch(normalized)
    if match is None:
        raise WorkspaceDatabaseUnsupported(f"无法解析 DuckDB 字段声明：{normalized}")
    data_type = str(match.group("type") or "").strip()
    rest = str(match.group("rest") or "").strip()
    not_null = bool(re.search(r"\bNOT\s+NULL\b", rest, re.IGNORECASE))
    without_not_null = re.sub(r"\bNOT\s+NULL\b", " ", rest, flags=re.IGNORECASE).strip()
    default_expression = ""
    if without_not_null:
        default_match = re.fullmatch(r"DEFAULT\s+(.+)", without_not_null, re.IGNORECASE | re.DOTALL)
        if default_match is None:
            raise WorkspaceDatabaseUnsupported(f"无法解析 DuckDB 字段约束：{normalized}")
        default_expression = str(default_match.group(1) or "").strip()
        if not default_expression:
            raise WorkspaceDatabaseUnsupported(f"DuckDB 字段默认值不能为空：{normalized}")
    if not_null and not default_expression:
        row = connection.execute(f"SELECT 1 FROM {table_sql} LIMIT 1").fetchone()
        if row is not None:
            raise WorkspaceDatabaseUnsupported(
                "非空历史表新增 NOT NULL 字段必须提供 DEFAULT，以便安全回填。"
            )
    default_sql = f" DEFAULT {default_expression}" if default_expression else ""
    owns_transaction = not bool(getattr(connection, "in_transaction", False))
    if owns_transaction:
        connection.execute("BEGIN TRANSACTION")
    try:
        if not not_null:
            connection.execute(f"ALTER TABLE {table_sql} ADD COLUMN {column_sql} {data_type}{default_sql}")
        else:
            table_row = connection.execute(
                """
                SELECT sql FROM duckdb_tables()
                WHERE database_name = current_database()
                  AND schema_name = current_schema()
                  AND table_name = ?
                """,
                (table_name,),
            ).fetchone()
            create_sql = str(table_row[0] or "").strip().rstrip(";") if table_row else ""
            closing = create_sql.rfind(")")
            if closing < 0:
                raise WorkspaceDatabaseUnsupported(
                    f"无法读取 DuckDB 表结构，不能安全新增非空字段：{table_name}"
                )
            rebuilt_sql = (
                create_sql[:closing]
                + f", {column_sql} {data_type} NOT NULL{default_sql}"
                + create_sql[closing:]
            )
            existing_columns = database_table_columns(connection, table_name)
            if not existing_columns:
                raise WorkspaceDatabaseUnsupported(f"目标表没有可迁移字段：{table_name}")
            dependent_indexes = [
                index
                for index in list_database_indexes(connection, table_name)
                if not index.primary and index.sql.strip()
            ]
            temporary_name = f"__abcd_addcol_{uuid.uuid4().hex}"
            temporary_sql = quote_identifier(temporary_name)
            for index in dependent_indexes:
                connection.execute(f"DROP INDEX IF EXISTS {quote_identifier(index.name)}")
            connection.execute(f"ALTER TABLE {table_sql} RENAME TO {temporary_sql}")
            connection.execute(rebuilt_sql)
            projected_columns = ", ".join(quote_identifier(name) for name in existing_columns)
            connection.execute(
                f"INSERT INTO {table_sql} ({projected_columns}) "
                f"SELECT {projected_columns} FROM {temporary_sql}"
            )
            connection.execute(f"DROP TABLE {temporary_sql}")
            for index in dependent_indexes:
                connection.execute(index.sql)
        if owns_transaction:
            connection.commit()
    except BaseException:
        if owns_transaction:
            connection.rollback()
        raise


_BASE_TABLES_SQL = """
FROM information_schema.tables
WHERE table_catalog = current_database() AND table_schema = current_schema() AND table_type = 'BASE TABLE'
"""
_EXACT_BASE_TABLE_SQL = f"SELECT 1 {_BASE_TABLES_SQL} AND table_name = ?"
_TABLE_COLUMNS_SQL = f"""
FROM information_schema.columns
WHERE table_catalog = current_database()
  AND table_schema = current_schema()
  AND table_name = ?
  AND EXISTS ({_EXACT_BASE_TABLE_SQL})
ORDER BY ordinal_position
"""


def database_table_names(connection: WorkspaceDatabaseConnection) -> list[str]:
    _require_duckdb_connection(connection)
    rows = connection.execute(f"SELECT table_name {_BASE_TABLES_SQL} ORDER BY table_name").fetchall()
    return [str(row[0]) for row in rows]


def database_table_exists(connection: WorkspaceDatabaseConnection, table_name: str) -> bool:
    _require_duckdb_connection(connection)
    if connection._snapshot_columns is not None:
        return table_name in connection._snapshot_columns
    row = connection.execute(_EXACT_BASE_TABLE_SQL, (table_name,)).fetchone()
    return row is not None


def database_table_info(
    connection: WorkspaceDatabaseConnection,
    table_name: str,
) -> list[DatabaseColumn]:
    _require_duckdb_connection(connection)
    rows = connection.execute(
        f"""
        SELECT ordinal_position - 1, column_name, data_type,
               is_nullable = 'NO', column_default
        {_TABLE_COLUMNS_SQL}
        """,
        (table_name, table_name),
    ).fetchall()
    if not rows:
        return []
    primary_key_rows = connection.execute(
        """
        SELECT constraint_column_names
        FROM duckdb_constraints()
        WHERE database_name = current_database()
          AND schema_name = current_schema()
          AND table_name = ?
          AND constraint_type = 'PRIMARY KEY'
        """,
        (table_name,),
    ).fetchall()
    primary_key_columns = {
        str(column_name)
        for row in primary_key_rows
        for column_name in (row[0] or ())
    }
    return [
        DatabaseColumn(
            ordinal=int(row[0]),
            name=str(row[1]),
            data_type=str(row[2] or ""),
            not_null=bool(row[3]),
            default_value=row[4],
            primary_key=str(row[1]) in primary_key_columns,
        )
        for row in rows
    ]


def database_table_columns(connection: WorkspaceDatabaseConnection, table_name: str) -> list[str]:
    _require_duckdb_connection(connection)
    if connection._snapshot_columns is not None:
        return list(connection._snapshot_columns.get(table_name, ()))
    rows = connection.execute(
        f"SELECT column_name {_TABLE_COLUMNS_SQL}", (table_name, table_name),
    ).fetchall()
    return [str(row[0]) for row in rows]


def database_table_column_defaults(connection: WorkspaceDatabaseConnection, table_name: str) -> dict[str, str | None]:
    _require_duckdb_connection(connection)
    rows = connection.execute(
        f"SELECT column_name, column_default {_TABLE_COLUMNS_SQL}", (table_name, table_name),
    ).fetchall()
    return {str(name): default for name, default in rows}


def _simple_duckdb_index_expressions(value: Any) -> tuple[tuple[str, ...], tuple[str, ...]]:
    text = str(value or "").strip()
    try:
        decoded = ast.literal_eval(text)
    except (SyntaxError, ValueError):
        decoded = None
    if isinstance(decoded, (list, tuple)):
        expressions = tuple(str(item).strip() for item in decoded if str(item).strip())
    else:
        body = text[1:-1] if text.startswith("[") and text.endswith("]") else text
        expressions = tuple(item.strip() for item in body.split(",") if item.strip())
    columns: list[str] = []
    for expression in expressions:
        if re.fullmatch(r'"(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_]*', expression):
            columns.append(expression[1:-1].replace('""', '"') if expression.startswith('"') else expression)
        else:
            columns = []
            break
    return tuple(columns), expressions


def list_database_indexes(
    connection: WorkspaceDatabaseConnection,
    table_name: str,
) -> list[DatabaseIndex]:
    _require_duckdb_connection(connection)
    if not database_table_exists(connection, table_name):
        return []
    rows = connection.execute(
        """
        SELECT index_name, is_unique, is_primary, expressions, sql
        FROM duckdb_indexes()
        WHERE database_name = current_database() AND schema_name = current_schema() AND table_name = ?
        ORDER BY index_name
        """,
        (table_name,),
    ).fetchall()
    result = []
    for row in rows:
        columns, expressions = _simple_duckdb_index_expressions(row[3])
        result.append(
            DatabaseIndex(
                name=str(row[0]),
                table_name=table_name,
                unique=bool(row[1]),
                primary=bool(row[2]),
                columns=columns,
                expressions=expressions,
                sql=str(row[4] or ""),
            )
        )
    return result


def database_index_exists(
    connection: WorkspaceDatabaseConnection,
    index_name: str,
    *,
    table_name: str = "",
) -> bool:
    _require_duckdb_connection(connection)
    if table_name:
        return any(index.name == index_name for index in list_database_indexes(connection, table_name))
    row = connection.execute(
        "SELECT 1 FROM duckdb_indexes() WHERE database_name = current_database() "
        "AND schema_name = current_schema() AND index_name = ?",
        (index_name,),
    ).fetchone()
    return row is not None
