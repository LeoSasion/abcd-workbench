from __future__ import annotations

import hashlib
import csv
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence
from weakref import WeakValueDictionary

from runtime_dependencies import load_duckdb
from workspace_paths import path_is_symlink_or_junction
from tabular_file_utils import (
    EXCEL_WORKBOOK_SUFFIXES,
    FastexcelSheet,
    clean_cell,
    make_unique_headers,
)


STORAGE_ENGINES = frozenset({"sqlite", "duckdb"})
SQLITE_DATABASE_NAME = "workspace.sqlite"
DUCKDB_DATABASE_NAME = "workspace.duckdb"
DATABASE_NAMES_BY_ENGINE = {
    "sqlite": SQLITE_DATABASE_NAME,
    "duckdb": DUCKDB_DATABASE_NAME,
}
DUCKDB_MAX_TEMP_DIRECTORY_SIZE_ENV = "ABCD_DUCKDB_MAX_TEMP_DIRECTORY_SIZE"
DEFAULT_DUCKDB_MAX_TEMP_DIRECTORY_SIZE = "4GB"
MAX_DUCKDB_TEMP_DIRECTORY_SIZE_BYTES = 16 * 1024**3
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SIZE_SETTING = re.compile(r"^(\d+)(B|KB|MB|GB)$", re.IGNORECASE)
_READ_ONLY_PRAGMAS = frozenset(
    {
        "collations",
        "database_list",
        "database_size",
        "functions",
        "metadata_info",
        "platform",
        "show",
        "show_tables",
        "show_tables_expanded",
        "storage_info",
        "table_info",
        "user_agent",
        "version",
    }
)
_READ_ONLY_MUTATING_FUNCTION = re.compile(
    r"(?i)(?:\bnextval\b|\"nextval\")\s*\("
)


class StorageEngineError(RuntimeError):
    code = "STORAGE_ENGINE_ERROR"

    def __init__(self, message: str, *, engine: str = "", details: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.engine = engine
        self.details = dict(details or {})


class StorageEngineUnavailable(StorageEngineError):
    code = "STORAGE_ENGINE_UNAVAILABLE"


class StorageMigrationError(StorageEngineError):
    code = "STORAGE_MIGRATION_ERROR"


class StorageReadOnlyViolation(StorageEngineError):
    code = "STORAGE_READ_ONLY_VIOLATION"


def _strip_sql_literals_and_comments(sql: str) -> str:
    """Keep SQL structure while removing text that must not affect policy checks."""

    text = str(sql or "")
    result: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        if text.startswith("--", index):
            end = text.find("\n", index + 2)
            index = length if end < 0 else end + 1
            result.append(" ")
            continue
        if text.startswith("/*", index):
            depth = 1
            index += 2
            while index < length and depth:
                if text.startswith("/*", index):
                    depth += 1
                    index += 2
                elif text.startswith("*/", index):
                    depth -= 1
                    index += 2
                else:
                    index += 1
            result.append(" ")
            continue
        if text[index] == "'":
            index += 1
            while index < length:
                if text[index] != "'":
                    index += 1
                    continue
                if index + 1 < length and text[index + 1] == "'":
                    index += 2
                    continue
                index += 1
                break
            result.append("''")
            continue
        if text[index] == "$":
            tag_match = re.match(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", text[index:])
            if tag_match:
                tag = tag_match.group(0)
                end = text.find(tag, index + len(tag))
                index = length if end < 0 else end + len(tag)
                result.append("''")
                continue
        result.append(text[index])
        index += 1
    return "".join(result)


def _read_only_pragma_name(sql: str) -> str:
    statement = _strip_sql_literals_and_comments(sql).strip()
    match = re.match(r"(?is)^PRAGMA\s+([A-Za-z_][A-Za-z0-9_]*)\b", statement)
    return match.group(1).casefold() if match else ""


def guard_duckdb_read_only_sql(duckdb_module: Any, sql: str) -> None:
    """Allow one demonstrably read-only DuckDB statement; reject everything else."""

    statement_text = str(sql or "")
    try:
        statements = list(duckdb_module.extract_statements(statement_text))
    except Exception as error:
        raise StorageReadOnlyViolation(
            f"只读连接拒绝无法判定的 SQL：{error}",
            engine="duckdb",
        ) from error
    if len(statements) != 1:
        raise StorageReadOnlyViolation(
            "只读连接只允许一条可验证的查询语句",
            engine="duckdb",
        )

    statement = statements[0]
    statement_type = str(getattr(statement, "type", "")).rsplit(".", 1)[-1].upper()
    scrubbed = _strip_sql_literals_and_comments(statement_text).strip()
    if _READ_ONLY_MUTATING_FUNCTION.search(scrubbed):
        raise StorageReadOnlyViolation(
            "只读连接拒绝会改变序列状态的函数",
            engine="duckdb",
        )

    if statement_type == "SELECT":
        if re.match(r"(?is)^PRAGMA\b", scrubbed):
            pragma_name = _read_only_pragma_name(statement_text)
            if pragma_name not in _READ_ONLY_PRAGMAS:
                raise StorageReadOnlyViolation(
                    f"只读连接拒绝非白名单 PRAGMA：{pragma_name or 'unknown'}",
                    engine="duckdb",
                )
        return

    if statement_type == "EXPLAIN":
        explained = re.sub(r"(?is)^EXPLAIN(?:\s+ANALYZE)?\s+", "", scrubbed, count=1)
        if not re.match(r"(?is)^(?:SELECT|WITH|VALUES|FROM|SHOW|DESCRIBE|SUMMARIZE|PRAGMA)\b", explained):
            raise StorageReadOnlyViolation(
                "只读连接只允许解释查询语句",
                engine="duckdb",
            )
        if re.match(r"(?is)^PRAGMA\b", explained):
            pragma_name = _read_only_pragma_name(explained)
            if pragma_name not in _READ_ONLY_PRAGMAS:
                raise StorageReadOnlyViolation(
                    f"只读连接拒绝解释非白名单 PRAGMA：{pragma_name or 'unknown'}",
                    engine="duckdb",
                )
        return

    raise StorageReadOnlyViolation(
        f"只读连接拒绝 {statement_type or 'UNKNOWN'} 语句",
        engine="duckdb",
    )


class _DuckDBReadOnlyConnection:
    """Narrow proxy that prevents callers from escaping the logical read-only contract."""

    def __init__(self, connection: Any, duckdb_module: Any) -> None:
        self._connection = connection
        self._duckdb_module = duckdb_module

    @property
    def description(self) -> Any:
        return self._connection.description

    @property
    def rowcount(self) -> int:
        return int(self._connection.rowcount)

    def validate_read_only_sql(self, sql: str) -> None:
        guard_duckdb_read_only_sql(self._duckdb_module, sql)

    def execute(self, sql: str, parameters: Sequence[Any] | None = None) -> _DuckDBReadOnlyConnection:
        self.validate_read_only_sql(sql)
        self._connection.execute(sql, list(parameters or ()))
        return self

    def executemany(
        self,
        sql: str,
        parameters: Iterable[Sequence[Any]],
    ) -> _DuckDBReadOnlyConnection:
        self.validate_read_only_sql(sql)
        self._connection.executemany(sql, [tuple(row) for row in parameters])
        return self

    def cursor(self) -> _DuckDBReadOnlyConnection:
        return self

    def fetchone(self) -> Any:
        return self._connection.fetchone()

    def fetchmany(self, size: int | None = None) -> Any:
        return self._connection.fetchmany() if size is None else self._connection.fetchmany(size)

    def fetchall(self) -> Any:
        return self._connection.fetchall()

    def commit(self) -> None:
        raise StorageReadOnlyViolation("只读连接不允许 commit", engine="duckdb")

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        """Keep related SELECTs consistent without allowing transaction SQL from callers."""
        self._connection.begin()
        try:
            yield
        finally:
            self._connection.rollback()

    def rollback(self) -> None:
        self._connection.rollback()

    def interrupt(self) -> None:
        self._connection.interrupt()

    def close(self) -> None:
        self._connection.close()

    def __getattr__(self, name: str) -> Any:
        raise StorageReadOnlyViolation(
            f"只读连接拒绝未列入白名单的接口：{name}",
            engine="duckdb",
        )


@dataclass(frozen=True)
class WorkspaceStorageDescriptor:
    engine: str
    database_path: Path
    user_workspace_key: str = ""
    workspace_key: str = ""

    def __post_init__(self) -> None:
        normalized = normalize_storage_engine(self.engine)
        raw_database_path = Path(os.path.abspath(Path(self.database_path).expanduser()))
        object.__setattr__(self, "engine", normalized)
        object.__setattr__(self, "_raw_database_path", raw_database_path)
        object.__setattr__(self, "database_path", raw_database_path.resolve())

    @property
    def raw_database_path(self) -> Path:
        return self._raw_database_path

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["database_path"] = str(self.database_path)
        return result


@dataclass(frozen=True)
class StorageQueryResult:
    columns: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class StagingResult:
    table_name: str
    columns: tuple[str, ...]
    row_count: int


def normalize_storage_engine(value: Any) -> str:
    engine = str(value or "").strip().lower()
    if engine not in STORAGE_ENGINES:
        raise StorageEngineUnavailable(f"不支持的工作区存储引擎：{engine or '空'}", engine=engine)
    return engine


def database_name_for_engine(engine: str) -> str:
    return DATABASE_NAMES_BY_ENGINE[normalize_storage_engine(engine)]


def storage_engine_for_path(path: Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".duckdb":
        return "duckdb"
    if suffix in {".sqlite", ".sqlite3", ".db"}:
        return "sqlite"
    raise StorageEngineUnavailable(
        f"无法从数据库扩展名判断存储引擎：{path}",
        details={"databasePath": str(path)},
    )


def quote_sql_identifier(name: str) -> str:
    """Quote an identifier without changing its text."""
    return '"' + name.replace('"', '""') + '"'


def quote_identifier(value: str) -> str:
    text = str(value or "")
    if not text or "\x00" in text:
        raise StorageEngineError("数据库标识符不能为空或包含 NUL")
    return quote_sql_identifier(text)


def duckdb_max_temp_directory_size() -> str:
    raw = str(
        os.environ.get(DUCKDB_MAX_TEMP_DIRECTORY_SIZE_ENV)
        or DEFAULT_DUCKDB_MAX_TEMP_DIRECTORY_SIZE
    ).strip().upper()
    match = _SIZE_SETTING.fullmatch(raw)
    if match is None:
        raise StorageEngineError(
            f"{DUCKDB_MAX_TEMP_DIRECTORY_SIZE_ENV} 必须使用 B/KB/MB/GB 整数容量",
            engine="duckdb",
        )
    value = int(match.group(1))
    unit = match.group(2)
    multipliers = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}
    size_bytes = value * multipliers[unit]
    if size_bytes < 1 or size_bytes > MAX_DUCKDB_TEMP_DIRECTORY_SIZE_BYTES:
        raise StorageEngineError(
            f"{DUCKDB_MAX_TEMP_DIRECTORY_SIZE_ENV} 必须在 1B 到 16GB 之间",
            engine="duckdb",
            details={"configured": raw, "maximumBytes": MAX_DUCKDB_TEMP_DIRECTORY_SIZE_BYTES},
        )
    return raw


def duckdb_runtime_limits() -> dict[str, Any]:
    return {
        "threads": max(1, min(4, os.cpu_count() or 1)),
        "memoryLimit": "1GB",
        "maxTempDirectorySize": duckdb_max_temp_directory_size(),
        "maxTempDirectorySizeEnvironment": DUCKDB_MAX_TEMP_DIRECTORY_SIZE_ENV,
    }


def duckdb_restricted_connection_config() -> dict[str, str]:
    """DuckDB defaults for controlled operations with no external file access."""
    return {
        "autoinstall_known_extensions": "false",
        "autoload_known_extensions": "false",
        "allow_unsigned_extensions": "false",
        "enable_external_access": "false",
    }


def duckdb_connection_config(database_path: Path) -> dict[str, str]:
    """Return the one physical DuckDB configuration used for a workspace file.

    DuckDB rejects concurrent connections to the same database when any physical
    option differs.  Runtime queries, imports and snapshot/checkpoint operations
    therefore share this exact builder; logical read-only enforcement lives in
    the adapter instead of changing the physical connection configuration.
    """
    path = _require_regular_database_path(database_path, must_exist=True)
    spill = path.parent / "temp"
    if path_is_symlink_or_junction(spill) or (spill.exists() and not spill.is_dir()):
        raise StorageEngineError("DuckDB 临时目录不安全", engine="duckdb")
    spill.mkdir(exist_ok=True)
    return {
        **duckdb_restricted_connection_config(),
        "temp_directory": str(spill.resolve()),
        "max_temp_directory_size": duckdb_max_temp_directory_size(),
    }


def _is_duckdb_reader_handoff(error: Exception, path: Path) -> bool:
    message = str(error)
    if type(error).__module__ == "_duckdb" and type(error).__name__ == "PermissionException":
        return message == (
            f'Permission Error: Cannot access file "{path}.wal"'
            ' - file system operations are disabled by configuration'
        )
    return "Cannot open file" in message or (
        type(error).__module__ == "_duckdb"
        and type(error).__name__ == "BinderException"
        # DuckDB can report an alias rather than the file stem. Only a
        # collision with that same alias on this exact file is a handoff.
        and re.fullmatch(
            r'Binder Error: Unique file handle conflict: Cannot attach "([^"]+)"'
            rf' - the database file "{re.escape(str(path))}" is already attached by database "\1"',
            message,
        ) is not None
    )


def _open_duckdb_after_reader_handoff(
    path: Path,
    connect: Callable[[], Any],
    *,
    timeout_seconds: float,
    delay_seconds: float,
) -> Any:
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            return connect()
        except Exception as error:  # DuckDB exception types are loaded dynamically.
            if not _is_duckdb_reader_handoff(error, path) or time.monotonic() >= deadline:
                raise
            time.sleep(delay_seconds)


def _require_regular_database_path(path: Path, *, must_exist: bool) -> Path:
    raw_path = Path(os.path.abspath(Path(path).expanduser()))
    if any(path_is_symlink_or_junction(candidate) for candidate in (raw_path, *raw_path.parents)):
        raise StorageEngineError(f"工作区数据库路径不能包含链接或目录联接：{path}")
    target = raw_path.resolve()
    if must_exist and not target.is_file():
        raise StorageEngineError(f"工作区数据库不存在：{target}")
    if not must_exist and target.exists() and not target.is_file():
        raise StorageEngineError(f"工作区数据库目标不是普通文件：{target}")
    return target


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


class QueryEngine(ABC):
    engine: str

    @abstractmethod
    def fetch_all(
        self,
        connection: Any,
        sql: str,
        parameters: Sequence[Any] | None = None,
    ) -> StorageQueryResult:
        raise NotImplementedError

    @abstractmethod
    def table_names(self, connection: Any) -> list[str]:
        raise NotImplementedError

    @abstractmethod
    def table_columns(self, connection: Any, table_name: str) -> list[str]:
        raise NotImplementedError


class ImportEngine(ABC):
    engine: str

    @abstractmethod
    def create_staging_from_rows(
        self,
        connection: Any,
        table_name: str,
        columns: Sequence[str],
        rows: Iterable[Sequence[Any]],
    ) -> StagingResult:
        raise NotImplementedError

    def create_csv_staging(
        self,
        connection: Any,
        source_path: Path,
        allowed_root: Path,
        table_name: str,
        *,
        delimiter: str | None = None,
        encoding: str = "utf-8",
        numbered: bool = False,
    ) -> StagingResult:
        raise StorageEngineUnavailable(
            f"{self.engine} ImportEngine 未实现直接 CSV staging",
            engine=self.engine,
        )

    def create_excel_staging(
        self,
        connection: Any,
        source_path: Path,
        allowed_root: Path,
        table_name: str,
        *,
        sheet: int | str = 0,
        numbered: bool = False,
    ) -> StagingResult:
        raise StorageEngineUnavailable(
            f"{self.engine} ImportEngine 未实现 Excel staging",
            engine=self.engine,
        )


class SnapshotAdapter(ABC):
    engine: str
    database_name: str

    @abstractmethod
    def validate_database(self, path: Path) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def create_consistent_copy(self, source: Path, target: Path) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def restore_copy(self, source: Path, target: Path) -> dict[str, Any]:
        raise NotImplementedError


class WorkspaceStore(ABC):
    engine: str

    def __init__(self, descriptor: WorkspaceStorageDescriptor, *, project_root: Path | None = None) -> None:
        if descriptor.engine != self.engine:
            raise StorageEngineError(
                f"WorkspaceStore 引擎不匹配：{descriptor.engine} != {self.engine}",
                engine=self.engine,
            )
        self.descriptor = descriptor
        self.project_root = Path(project_root or Path(__file__).resolve().parent).resolve()

    @property
    def database_path(self) -> Path:
        return self.descriptor.database_path

    @property
    def raw_database_path(self) -> Path:
        return self.descriptor.raw_database_path

    @abstractmethod
    @contextmanager
    def connect(self, *, read_only: bool = False, purpose: str = "query") -> Iterator[Any]:
        raise NotImplementedError

    @abstractmethod
    def query_engine(self) -> QueryEngine:
        raise NotImplementedError

    @abstractmethod
    def import_engine(self) -> ImportEngine:
        raise NotImplementedError

    @abstractmethod
    def snapshot_adapter(self) -> SnapshotAdapter:
        raise NotImplementedError


class DuckDBQueryEngine(QueryEngine):
    engine = "duckdb"

    def fetch_all(self, connection: Any, sql: str, parameters: Sequence[Any] | None = None) -> StorageQueryResult:
        cursor = connection.execute(sql, list(parameters or ()))
        columns = tuple(str(item[0]) for item in (cursor.description or ()))
        rows = tuple(dict(zip(columns, tuple(row))) for row in cursor.fetchall())
        return StorageQueryResult(columns, rows)

    def table_names(self, connection: Any) -> list[str]:
        return [
            str(row[0])
            for row in connection.execute(
                "SELECT table_name FROM duckdb_tables() WHERE internal = false AND temporary = false ORDER BY table_name"
            ).fetchall()
        ]

    def table_columns(self, connection: Any, table_name: str) -> list[str]:
        return [str(row[1]) for row in connection.execute(f"PRAGMA table_info({quote_identifier(table_name)})").fetchall()]


class _RowImportEngine(ImportEngine):
    placeholder = "?"

    def create_staging_from_rows(
        self,
        connection: Any,
        table_name: str,
        columns: Sequence[str],
        rows: Iterable[Sequence[Any]],
    ) -> StagingResult:
        names = make_unique_headers(columns)
        if not names:
            raise StorageEngineError("staging 至少需要一个字段", engine=self.engine)
        connection.execute(f"DROP TABLE IF EXISTS {quote_identifier(table_name)}")
        connection.execute(
            f"CREATE TEMP TABLE {quote_identifier(table_name)} "
            f"({', '.join(f'{quote_identifier(name)} VARCHAR' for name in names)})"
        )
        insert_sql = (
            f"INSERT INTO {quote_identifier(table_name)} "
            f"VALUES ({', '.join(self.placeholder for _ in names)})"
        )
        count = 0
        batch: list[Sequence[Any]] = []
        for row in rows:
            if len(row) != len(names):
                raise StorageEngineError("staging 行字段数与表头不一致", engine=self.engine)
            batch.append(tuple(clean_cell(value) for value in row))
            if len(batch) >= 5000:
                connection.executemany(insert_sql, batch)
                count += len(batch)
                batch = []
        if batch:
            connection.executemany(insert_sql, batch)
            count += len(batch)
        return StagingResult(table_name, tuple(names), count)


class DuckDBImportEngine(_RowImportEngine):
    engine = "duckdb"

    @staticmethod
    def _staging_projection(table_name, columns, numbered, offset=0):
        if not numbered:
            return "CREATE TEMP TABLE", ""
        if not re.fullmatch(r"__abcd_import_stage_[0-9a-f]{24}", table_name):
            raise StorageEngineError("无效的持久暂存表", engine="duckdb")
        if any(name.lower() == "__row_no" for name in columns):
            raise StorageEngineError("暂存行号与原字段重名，请调整 __row_no 字段名", engine="duckdb")
        return "CREATE TABLE", f'ROW_NUMBER() OVER () + {offset} AS "__row_no", '

    @staticmethod
    def _clean_cell_expression(identifier: str) -> str:
        normalized = f"TRIM(COALESCE(CAST({identifier} AS VARCHAR), ''))"
        normalized = f"LTRIM({normalized}, CHR(65279))"
        normalized = f"LTRIM({normalized}, CHR(9))"
        normalized = f"TRIM({normalized})"
        return (
            f"CASE WHEN LEFT({normalized}, 1) = CHR(39) "
            f"THEN TRIM(SUBSTR({normalized}, 2)) ELSE {normalized} END"
        )

    @staticmethod
    @contextmanager
    def _strict_utf8_csv_path(
        source: Path,
        root: Path,
        encoding: str,
    ) -> Iterator[tuple[Path, str]]:
        normalized = str(encoding or "utf-8").strip().lower().replace("_", "-")
        aliases = {
            "utf8": "utf-8",
            "utf-8-sig": "utf-8-sig",
            "gbk": "gb18030",
            "cp950": "big5",
        }
        source_encoding = aliases.get(normalized, normalized)
        if source_encoding not in {"utf-8", "utf-8-sig", "utf-16", "gb18030", "big5"}:
            raise StorageEngineError("DuckDB CSV staging 收到不受支持的受控编码", engine="duckdb")
        # DuckDB validates UTF-8 itself. Other supported encodings need one
        # strict, incremental character-transcode pass before DuckDB performs
        # the only full CSV parse. The transcode deliberately knows nothing
        # about delimiters, quoting, rows, or columns.
        if source_encoding in {"utf-8", "utf-8-sig"}:
            yield source, source_encoding
            return

        converted: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                errors="strict",
                newline="",
                suffix=".utf8.csv",
                prefix="abcd-csv-",
                dir=root,
                delete=False,
            ) as output:
                converted = Path(output.name).resolve()
                with source.open("r", encoding=source_encoding, errors="strict", newline="") as input_handle:
                    while chunk := input_handle.read(1024 * 1024):
                        output.write(chunk)
            yield converted, "utf-8"
        except UnicodeError as error:
            raise StorageEngineError(
                f"CSV 无法按检测到的 {source_encoding} 编码严格解码",
                engine="duckdb",
                details={"rejectedRows": 0},
            ) from error
        finally:
            if converted is not None:
                converted.unlink(missing_ok=True)

    @staticmethod
    def _read_csv_header(path: Path, encoding: str, delimiter: str | None) -> list[str]:
        """Read only the first logical record needed to freeze DuckDB's schema.

        A fixed schema prevents DuckDB's sniffer from treating a malformed
        first data row as a wider/narrower file. The complete file is still
        parsed exactly once by DuckDB.
        """

        try:
            with path.open("r", encoding=encoding, errors="strict", newline="") as handle:
                reader = csv.reader(handle, delimiter=delimiter or ",", strict=True)
                raw_header = next(reader)
        except StopIteration as error:
            raise StorageEngineError("CSV 文件缺少表头", engine="duckdb") from error
        except (UnicodeError, csv.Error) as error:
            raise StorageEngineError(
                "CSV 表头无法严格解析",
                engine="duckdb",
                details={"rejectedRows": 0},
            ) from error
        columns = make_unique_headers(raw_header)
        if not columns or any(not column for column in columns):
            raise StorageEngineError(
                "CSV 文件存在空字段名",
                engine="duckdb",
                details={"rejectedRows": 0},
            )
        return columns

    @staticmethod
    def _duckdb_csv_error(error: BaseException) -> StorageEngineError:
        message = str(error)
        # Arrow wraps reader errors. Classify only the diagnostic prefix, never
        # a CSV row echoed later in a parser error.
        first_line = message.partition("\n")[0]
        if first_line.startswith("INTERNAL Error:") or (
            "arrow_scan: get_next failed()" in first_line and "INTERNAL Error:" in first_line
        ):
            return StorageEngineError(
                "DuckDB 读取 CSV 时发生内部错误，未完成暂存",
                engine="duckdb",
                details={"code": "DUCKDB_CSV_INTERNAL_ERROR", "rejectedRows": 0},
            )
        if first_line.startswith("Out of Memory Error:") or (
            "arrow_scan: get_next failed()" in first_line and "Out of Memory Error:" in first_line
        ):
            return StorageEngineError(
                "DuckDB 暂存 CSV 时内存不足",
                engine="duckdb",
                details={"code": "DUCKDB_CSV_OUT_OF_MEMORY", "rejectedRows": 0},
            )
        line = re.search(r"CSV Error on Line:\s*(\d+)", message)
        shape = re.search(r"Expected Number of Columns:\s*(\d+)\s+Found:\s*(\d+)", message)
        details: dict[str, Any] = {"rejectedRows": 0}
        if line:
            details["sourceRow"] = int(line.group(1))
        if shape:
            details["expectedColumns"] = int(shape.group(1))
            details["actualColumns"] = int(shape.group(2))
        if line and shape:
            summary = (
                f"CSV 第 {details['sourceRow']} 行字段数不一致："
                f"预期 {details['expectedColumns']} 列，实际 {details['actualColumns']} 列"
            )
        else:
            summary = "CSV 无法严格解析，请检查编码、引号和字段数"
        return StorageEngineError(summary, engine="duckdb", details=details)

    @staticmethod
    def _diagnose_csv_shape_after_failure(
        path: Path,
        encoding: str,
        delimiter: str | None,
        expected_columns: int,
    ) -> dict[str, int]:
        """Recover the first bad row only after DuckDB has already rejected.

        This diagnostic is never part of the successful import path. It stops
        at the first malformed logical record, preserving the one full parser
        pass contract while keeping SQLite and DuckDB failure receipts equal.
        """

        try:
            with path.open("r", encoding=encoding, errors="strict", newline="") as handle:
                reader = csv.reader(handle, delimiter=delimiter or ",", strict=True)
                next(reader)
                for values in reader:
                    if not values:
                        continue
                    if len(values) != expected_columns:
                        return {
                            "sourceRow": int(reader.line_num),
                            "expectedColumns": int(expected_columns),
                            "actualColumns": int(len(values)),
                            "rejectedRows": 0,
                        }
        except (StopIteration, UnicodeError, csv.Error):
            return {"rejectedRows": 0}
        return {"rejectedRows": 0}

    def create_csv_staging(
        self,
        connection: Any,
        source_path: Path,
        allowed_root: Path,
        table_name: str,
        *,
        delimiter: str | None = None,
        encoding: str = "utf-8",
        numbered: bool = False,
    ) -> StagingResult:
        source = Path(source_path).resolve()
        root = Path(allowed_root).resolve()
        if root not in source.parents or not source.is_file() or path_is_symlink_or_junction(source_path):
            raise StorageEngineError("CSV staging 文件必须是受控上传目录内的普通文件", engine=self.engine)
        options = [
            "all_varchar = true",
            "header = true",
            # DuckDB 1.5.4's parallel CSV reader can fail inside Arrow get_next
            # on valid large files (negative offset cast to unsigned). Keep the
            # reader sequential without changing the workspace thread limit.
            "parallel = false",
            "strict_mode = true",
            "ignore_errors = false",
            "null_padding = false",
        ]
        if delimiter is not None:
            if len(delimiter) != 1:
                raise StorageEngineError("CSV 分隔符必须是单个字符", engine=self.engine)
        # Keep file access out of the workspace connection.  DuckDB requires
        # every connection to the same database file to use identical config;
        # toggling enable_external_access for imports would make concurrent
        # query connections fail.  A controlled in-memory reader streams Arrow
        # batches into the target connection while the workspace itself always
        # keeps external access disabled.
        duckdb = load_duckdb(Path(__file__).resolve().parent)
        source_connection = duckdb.connect(
            ":memory:",
            config={
                **duckdb_restricted_connection_config(),
                "enable_external_access": "true",
            },
        )
        registration = f"abcd_csv_{hashlib.sha256(str(source).encode('utf-8')).hexdigest()[:16]}"
        target = getattr(connection, "raw_connection", connection)
        diagnostic_context: tuple[Path, str, int] | None = None
        try:
            with self._strict_utf8_csv_path(source, root, encoding) as (csv_path, header_encoding):
                expected_columns = self._read_csv_header(csv_path, header_encoding, delimiter)
                diagnostic_context = (csv_path, header_encoding, len(expected_columns))
                # DuckDB 1.5.4 does not bind a Python dict to read_csv's
                # ``columns`` named parameter. Header values are data, so emit
                # a narrowly escaped MAP literal rather than interpolating raw
                # identifiers or executable SQL.
                column_type_map = "{" + ", ".join(
                    f"'{column.replace(chr(39), chr(39) * 2)}': 'VARCHAR'"
                    for column in expected_columns
                ) + "}"
                parameters: list[Any] = [str(csv_path)]
                options.append(f"columns = {column_type_map}")
                if delimiter is not None:
                    options.append("delim = ?")
                    parameters.append(delimiter)
                options.append("encoding = ?")
                parameters.append("utf-8")
                reader = source_connection.execute(
                    f"SELECT * FROM read_csv(?, {', '.join(options)})",
                    parameters,
                ).fetch_record_batch(65_536)
                source_columns = [str(name) for name in reader.schema.names]
                if len(source_columns) != len(expected_columns):
                    raise StorageEngineError("CSV staging 字段数与严格解析表头不一致", engine=self.engine)
                target.register(registration, reader)
                create, position = self._staging_projection(table_name, expected_columns, numbered)
                select_sql = ", ".join(
                    f"{self._clean_cell_expression(quote_identifier(source_name))} "
                    f"AS {quote_identifier(target_name)}"
                    for source_name, target_name in zip(source_columns, expected_columns)
                )
                try:
                    connection.execute(f"DROP TABLE IF EXISTS {quote_identifier(table_name)}")
                    connection.execute(
                        f"{create} {quote_identifier(table_name)} AS "
                        f"SELECT {position}{select_sql} FROM {quote_identifier(registration)}"
                    )
                finally:
                    target.unregister(registration)
        except StorageEngineError:
            raise
        except Exception as error:
            if isinstance(error, duckdb.Error):
                mapped = self._duckdb_csv_error(error)
                if set(mapped.details) == {"rejectedRows"} and diagnostic_context is not None:
                    csv_path, header_encoding, expected_count = diagnostic_context
                    mapped = StorageEngineError(
                        str(mapped),
                        engine=self.engine,
                        details=self._diagnose_csv_shape_after_failure(
                            csv_path,
                            header_encoding,
                            delimiter,
                            expected_count,
                        ),
                    )
                raise mapped from error
            raise
        finally:
            source_connection.close()
        columns = tuple(
            str(row[1])
            for row in connection.execute(f"PRAGMA table_info({quote_identifier(table_name)})").fetchall()
        )
        row_count = int(connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(table_name)}").fetchone()[0])
        return StagingResult(table_name, columns[1:] if numbered else columns, row_count)

    def create_excel_staging(
        self,
        connection: Any,
        source_path: Path,
        allowed_root: Path,
        table_name: str,
        *,
        sheet: int | str = 0,
        numbered: bool = False,
    ) -> StagingResult:
        source = Path(source_path).resolve()
        root = Path(allowed_root).resolve()
        if root not in source.parents or not source.is_file() or path_is_symlink_or_junction(source_path):
            raise StorageEngineError("Excel staging 文件必须是受控上传目录内的普通文件", engine=self.engine)
        if source.suffix.lower() not in EXCEL_WORKBOOK_SUFFIXES:
            raise StorageEngineError("Excel staging 只支持 XLS、XLSX、XLSM 或 XLSB", engine=self.engine)
        registration = f"abcd_excel_{hashlib.sha256(str(source).encode('utf-8')).hexdigest()[:16]}"
        target = getattr(connection, "raw_connection", connection)
        staged_rows = 0
        columns: tuple[str, ...] = ()
        created = False
        batch = None
        with closing(FastexcelSheet(source, sheet)) as worksheet, closing(worksheet.iter_batches()) as batches:
            for _, batch in batches:
                batch_count = int(getattr(batch, "num_rows", 0))
                source_columns = [str(name) for name in batch.schema.names]
                if not columns:
                    columns = tuple(make_unique_headers(source_columns))
                    self._staging_projection(table_name, columns, numbered)
                    connection.execute(f"DROP TABLE IF EXISTS {quote_identifier(table_name)}")
                if not columns:
                    raise StorageEngineError("Excel staging 缺少表头", engine=self.engine)
                # A header-only sheet still needs the same schema (including the
                # row number for durable staging) before the caller checks row_count.
                if batch_count or not created:
                    target.register(registration, batch)
                    cleaned = [
                        self._clean_cell_expression(quote_identifier(source_name))
                        for source_name in source_columns
                    ]
                    selected = ", ".join(
                        f"{expression} AS {quote_identifier(target_name)}"
                        for expression, target_name in zip(cleaned, columns)
                    )
                    has_content = " OR ".join(f"{quote_identifier(name)} <> ''" for name in columns)
                    create, position = self._staging_projection(table_name, columns, numbered, staged_rows)
                    try:
                        prefix = (f"{create} {quote_identifier(table_name)} AS " if not created
                                  else f"INSERT INTO {quote_identifier(table_name)} ")
                        connection.execute(
                            f"{prefix}SELECT {position}* FROM (SELECT {selected} FROM {quote_identifier(registration)}) "
                            f"AS cleaned WHERE {has_content}"
                        )
                        created = True
                        if numbered and batch_count:
                            staged_rows = int(connection.execute(
                                f"SELECT COUNT(*) FROM {quote_identifier(table_name)}"
                            ).fetchone()[0])
                    finally:
                        target.unregister(registration)
        if batch is None:
            raise StorageEngineError("Excel staging 缺少有效表头", engine=self.engine)
        if not columns:
            raise StorageEngineError("Excel staging 缺少表头", engine=self.engine)
        row_count = int(connection.execute(
            f"SELECT COUNT(*) FROM {quote_identifier(table_name)}"
        ).fetchone()[0] or 0)
        return StagingResult(table_name, columns, row_count)


class SQLiteSnapshotAdapter(SnapshotAdapter):
    engine = "sqlite"
    database_name = SQLITE_DATABASE_NAME

    def validate_database(self, path: Path) -> dict[str, Any]:
        target = _require_regular_database_path(path, must_exist=True)
        try:
            uri = f"{target.as_uri()}?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True, timeout=30)) as connection:
                rows = [str(row[0]) for row in connection.execute("PRAGMA integrity_check").fetchall()]
                if rows != ["ok"]:
                    raise StorageEngineError("SQLite 完整性校验失败", engine=self.engine, details={"results": rows[:20]})
                table_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchone()[0]
                )
        except sqlite3.Error as error:
            raise StorageEngineError(f"SQLite 数据库无法读取：{error}", engine=self.engine) from error
        return {
            "engine": self.engine,
            "databasePath": str(target),
            "sizeBytes": target.stat().st_size,
            "sha256": sha256_file(target),
            "tableCount": table_count,
        }

    def create_consistent_copy(self, source: Path, target: Path) -> dict[str, Any]:
        source_path = _require_regular_database_path(source, must_exist=True)
        target_path = _require_regular_database_path(target, must_exist=False)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.unlink(missing_ok=True)
        try:
            with closing(sqlite3.connect(f"{source_path.as_uri()}?mode=ro", uri=True, timeout=30)) as source_connection, closing(
                sqlite3.connect(target_path, timeout=30)
            ) as target_connection:
                source_connection.backup(target_connection)
                target_connection.execute("PRAGMA journal_mode = DELETE")
                target_connection.commit()
        except sqlite3.Error as error:
            target_path.unlink(missing_ok=True)
            raise StorageEngineError(f"SQLite 一致性复制失败：{error}", engine=self.engine) from error
        return self.validate_database(target_path)

    def restore_copy(self, source: Path, target: Path) -> dict[str, Any]:
        self.validate_database(source)
        return self.create_consistent_copy(source, target)


class DuckDBSnapshotAdapter(SnapshotAdapter):
    engine = "duckdb"
    database_name = DUCKDB_DATABASE_NAME

    def __init__(self, *, project_root: Path | None = None) -> None:
        self.project_root = Path(project_root or Path(__file__).resolve().parent).resolve()

    def _connect(self, path: Path, *, read_only: bool) -> Any:
        duckdb = load_duckdb(self.project_root)
        # Keep the physical mode/config identical to WorkspaceStore connections.
        # `read_only` describes this caller's intent; this private adapter only
        # issues the fixed validation/checkpoint statements below.
        return duckdb.connect(
            str(path),
            read_only=False,
            config=duckdb_connection_config(path),
        )

    def _connect_after_reader_handoff(self, path: Path, *, timeout_seconds: float = 30.0) -> Any:
        """Wait only for the bounded Windows reader-handoff failure.

        Import status polling deliberately stays outside the workspace write
        lock.  On Windows a reader can therefore hold the DuckDB file for the
        few milliseconds in which a snapshot opens its checkpoint connection.
        Configuration, integrity, and every other connection error still fail
        immediately instead of being hidden by this handoff retry.
        """

        return _open_duckdb_after_reader_handoff(
            path, lambda: self._connect(path, read_only=False), timeout_seconds=timeout_seconds, delay_seconds=0.02,
        )

    def validate_database(self, path: Path) -> dict[str, Any]:
        target = _require_regular_database_path(path, must_exist=True)
        try:
            with closing(self._connect(target, read_only=True)) as connection:
                table_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM duckdb_tables() WHERE internal = false AND temporary = false"
                    ).fetchone()[0]
                )
                connection.execute("SELECT 1").fetchone()
        except Exception as error:  # duckdb exception hierarchy is loaded dynamically
            raise StorageEngineError(f"DuckDB 数据库无法读取：{error}", engine=self.engine) from error
        return {
            "engine": self.engine,
            "databasePath": str(target),
            "sizeBytes": target.stat().st_size,
            "sha256": sha256_file(target),
            "tableCount": table_count,
        }

    def create_consistent_copy(self, source: Path, target: Path) -> dict[str, Any]:
        source_path = _require_regular_database_path(source, must_exist=True)
        target_path = _require_regular_database_path(target, must_exist=False)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.unlink(missing_ok=True)
        try:
            with closing(self._connect_after_reader_handoff(source_path)) as connection:
                connection.execute("CHECKPOINT")
            # Windows denies a byte copy while even a short-lived DuckDB reader
            # holds the file.  The outer workspace operation lock excludes
            # writers across processes; import-status polling is intentionally
            # lock-free, so wait only for that reader window after CHECKPOINT.
            deadline = time.monotonic() + 30.0
            while True:
                try:
                    shutil.copy2(source_path, target_path)
                    break
                except PermissionError:
                    target_path.unlink(missing_ok=True)
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
        except Exception as error:  # duckdb exception hierarchy is loaded dynamically
            target_path.unlink(missing_ok=True)
            raise StorageEngineError(f"DuckDB 一致性复制失败：{error}", engine=self.engine) from error
        return self.validate_database(target_path)

    def restore_copy(self, source: Path, target: Path) -> dict[str, Any]:
        source_path = _require_regular_database_path(source, must_exist=True)
        self.validate_database(source_path)
        target_path = _require_regular_database_path(target, must_exist=False)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.unlink(missing_ok=True)
        try:
            shutil.copy2(source_path, target_path)
        except OSError as error:
            target_path.unlink(missing_ok=True)
            raise StorageEngineError(f"DuckDB 恢复复制失败：{error}", engine=self.engine) from error
        return self.validate_database(target_path)


_DUCKDB_HANDLE_GUARD = threading.Lock()
_DUCKDB_HANDLE_LOCKS: WeakValueDictionary[Path, threading.RLock] = WeakValueDictionary()


class DuckDBWorkspaceStore(WorkspaceStore):
    engine = "duckdb"

    @contextmanager
    def connect(self, *, read_only: bool = False, purpose: str = "query") -> Iterator[Any]:
        path = _require_regular_database_path(self.raw_database_path, must_exist=True)
        duckdb = load_duckdb(self.project_root)
        config = duckdb_connection_config(path)
        # DuckDB rejects concurrent connections to one database when their
        # physical read_only flag or configuration differs. Keep one physical
        # configuration, then enforce logical read-only access with a narrow
        # SQL/API proxy. SnapshotAdapter uses the same physical configuration
        # and limits itself to its fixed validation/checkpoint statements.
        # On Windows a native open can race the last close on the same file.
        # Keep the per-file lock out of queries, transactions and retry sleeps.
        with _DUCKDB_HANDLE_GUARD:
            handle_lock = _DUCKDB_HANDLE_LOCKS.setdefault(path, threading.RLock())

        def open_handle():
            with handle_lock:
                return duckdb.connect(str(path), read_only=False, config=config)

        connection = _open_duckdb_after_reader_handoff(
            path, open_handle, timeout_seconds=0.5, delay_seconds=0.01,
        )
        try:
            limits = duckdb_runtime_limits()
            connection.execute(f"SET threads = {limits['threads']}")
            connection.execute("SET memory_limit = '1GB'")
            if read_only:
                yield _DuckDBReadOnlyConnection(connection, duckdb)
            else:
                yield connection
        finally:
            with handle_lock:
                connection.close()

    def query_engine(self) -> QueryEngine:
        return DuckDBQueryEngine()

    def import_engine(self) -> ImportEngine:
        return DuckDBImportEngine()

    def snapshot_adapter(self) -> SnapshotAdapter:
        return DuckDBSnapshotAdapter(project_root=self.project_root)


def workspace_store(
    descriptor: WorkspaceStorageDescriptor,
    *,
    project_root: Path | None = None,
) -> WorkspaceStore:
    if descriptor.engine == "duckdb":
        return DuckDBWorkspaceStore(descriptor, project_root=project_root)
    raise StorageEngineUnavailable(
        "普通工作区运行时仅支持 DuckDB；SQLite 仅允许用于 CodingAgent 离线迁移和历史快照读取",
        engine=descriptor.engine,
    )


def snapshot_adapter_for_engine(engine: str, *, project_root: Path | None = None) -> SnapshotAdapter:
    normalized = normalize_storage_engine(engine)
    if normalized == "sqlite":
        return SQLiteSnapshotAdapter()
    return DuckDBSnapshotAdapter(project_root=project_root)


def create_blank_duckdb_database(
    source: Path,
    target: Path,
    table_names: Iterable[str],
    *,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Create one schema-complete, data-empty DuckDB workspace.

    Only the explicitly allowlisted product metadata tables are reproduced.
    Foreign-key dependency order, referenced sequences and explicit indexes are
    preserved; no source rows are copied and no SQLite compatibility file is
    registered or dual-written.
    """

    project = Path(project_root or Path(__file__).resolve().parent).resolve()
    source_path = _require_regular_database_path(source, must_exist=True)
    target_path = _require_regular_database_path(target, must_exist=False)
    if source_path == target_path or target_path.exists():
        raise StorageEngineError("DuckDB 空白工作区目标已存在或覆盖来源", engine="duckdb")
    adapter = DuckDBSnapshotAdapter(project_root=project)
    duckdb = load_duckdb(project)
    requested = {str(name) for name in table_names if str(name)}
    source_connection = duckdb.connect(
        str(source_path),
        read_only=False,
        config=duckdb_connection_config(source_path),
    )
    try:
        table_sql = {
            str(row[0]): str(row[1])
            for row in source_connection.execute(
                "SELECT table_name, sql FROM duckdb_tables() WHERE internal = false AND temporary = false"
            ).fetchall()
            if str(row[0]) in requested and row[1]
        }
        dependencies = {name: set() for name in table_sql}
        for table_name, referenced_table in source_connection.execute(
            """
            SELECT table_name, referenced_table
            FROM duckdb_constraints()
            WHERE constraint_type = 'FOREIGN KEY'
            """
        ).fetchall():
            table = str(table_name)
            referenced = str(referenced_table)
            if table not in dependencies or referenced == table:
                continue
            if referenced not in table_sql:
                raise StorageEngineError(
                    "DuckDB 空白工作区元数据表引用了未纳入模板的表",
                    engine="duckdb",
                    details={"table": table, "referencedTable": referenced},
                )
            dependencies[table].add(referenced)
        ordered: list[str] = []
        pending = set(table_sql)
        while pending:
            ready = sorted(name for name in pending if not (dependencies[name] & pending))
            if not ready:
                raise StorageEngineError(
                    "DuckDB 空白工作区元数据表外键依赖成环",
                    engine="duckdb",
                    details={"tables": sorted(pending)},
                )
            ordered.extend(ready)
            pending.difference_update(ready)
        combined_sql = "\n".join(table_sql.values())
        sequence_sql = [
            str(row[1])
            for row in source_connection.execute(
                "SELECT sequence_name, sql FROM duckdb_sequences() WHERE temporary = false ORDER BY sequence_name"
            ).fetchall()
            if row[1] and str(row[0]) in combined_sql
        ]
        index_sql = [
            str(row[0])
            for row in source_connection.execute(
                """
                SELECT sql
                FROM duckdb_indexes()
                WHERE table_name IN (SELECT UNNEST(?))
                  AND is_primary = false
                  AND sql IS NOT NULL
                ORDER BY index_name
                """,
                [sorted(table_sql)],
            ).fetchall()
        ] if table_sql else []
    finally:
        source_connection.close()

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_connection = duckdb.connect(
        str(target_path),
        config=duckdb_restricted_connection_config(),
    )
    try:
        target_connection.execute("BEGIN TRANSACTION")
        for sql in sequence_sql:
            target_connection.execute(sql)
        for table_name in ordered:
            target_connection.execute(table_sql[table_name])
        for sql in index_sql:
            target_connection.execute(sql)
        target_connection.execute("COMMIT")
        target_connection.execute("CHECKPOINT")
    except Exception as error:
        try:
            target_connection.execute("ROLLBACK")
        except Exception:
            pass
        target_connection.close()
        target_path.unlink(missing_ok=True)
        if isinstance(error, StorageEngineError):
            raise
        raise StorageEngineError(f"创建 DuckDB 空白工作区失败：{error}", engine="duckdb") from error
    else:
        target_connection.close()
    result = adapter.validate_database(target_path)
    result["tables"] = ordered
    return result
