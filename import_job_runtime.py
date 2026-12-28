from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import stat
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Callable, Literal, Mapping

from bi_metadata import read_registered_table_keys
from deterministic_json import compact_sorted_json, sha256_compact_sorted_json
from import_merge_review import shop_conflict_message
from import_job_schema import (
    IMPORT_ACTIVE_STATUSES,
    IMPORT_EXECUTION_JOB_TABLE,
    IMPORT_JOB_ALLOWED_FROM,
    IMPORT_JOB_STATUSES,
    IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN,
    IMPORT_REUSABLE_UPLOAD_STATUSES,
    IMPORT_STAGING_TABLE_PATTERN,
    IMPORT_TERMINAL_STATUSES,
    IMPORT_UPLOAD_TABLE,
    import_staging_table_name,
)
from runtime_dependencies import load_duckdb
from sqlite_helpers import quote_identifier, table_exists
from tabular_file_utils import TABULAR_IMPORT_SUFFIXES
from workspace_database import (
    WorkspaceDatabaseConnection,
    WorkspaceRow,
    add_database_column,
    database_table_column_defaults,
    database_table_columns,
)
from safe_file_runtime import TrustedDirectory, TrustedPathError, lexical_ancestor_chain, stat_metadata_is_link_like
from workspace_paths import WORKSPACES_DIRECTORY_NAME, WORKSPACE_KEY_PATTERN
from workspace_snapshot_lifecycle import automatic_snapshot_key, workspace_dangerous_operation_lifecycle


IMPORT_FIRST_BATCH_TABLE = "首次批量导入预留"
IMPORT_RELEASED_BATCH_TABLE = "首次批量导入已释放键"
IMPORT_RUNTIME_SCHEMA = "abcd.import-job.v1"
IMPORT_FIRST_BATCH_SCHEMA = "abcd.first-import-batch.v1"
_FIRST_IMPORT_BATCH_OPEN_STATUSES = frozenset({"reserved", "active"})
IMPORT_UPLOAD_TTL_SECONDS = 6 * 60 * 60
IMPORT_PREVIEW_TTL_SECONDS = 2 * 60 * 60
IMPORT_EXECUTIONS = frozenset({"direct", "preview"})
IMPORT_ACTIONS = frozenset({"create", "append", "replace", "merge"})
TOKEN_PATTERN = re.compile(r"^[a-z][a-z0-9_]{15,80}$")
PROCESS_INSTANCE_KEY = f"process_{uuid.uuid4().hex}"
IMPORT_FOLDER_COPY_SCHEMA = "abcd.import-folder-copy.v1"
IMPORT_FOLDER_COPY_MAX_FILES = 20_000
IMPORT_FOLDER_COPY_TTL_SECONDS = 24 * 60 * 60
IMPORT_FOLDER_COPY_KEY_PATTERN = re.compile(r"^foldercopy_[0-9a-f]{32}$")
IMPORT_BATCH_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{15,127}$")
IMPORT_UPLOAD_FILE_PATTERN = re.compile(r"^upload_[0-9a-f]{32}\.(?:csv|xls|xlsx|xlsm|xlsb)$")
IMPORT_SEALED_UPLOAD_FILE_PATTERN = re.compile(
    r"^\.upload_[0-9a-f]{32}\.[0-9a-f]{32}\.staging\.(?:csv|xls|xlsx|xlsm|xlsb)$"
)
IMPORT_STAGING_DIGEST_SCHEMA = "abcd.import-staging-digest.v2"
IMPORT_STAGING_DIGEST_CHUNK_ROWS = 4_096
_IMPORT_SCOPE_WHERE = (
    '"用户工作区键" COLLATE "binary" = ? AND "沙盒工作区键" COLLATE "binary" = ?'
)
_IMPORT_STATUS_SQL = '"状态" COLLATE "binary"'
_FIRST_BATCH_SCOPE_AND_KEY_WHERE = f'{_IMPORT_SCOPE_WHERE} AND "批次键" = ?'
_IMPORT_PREVIEW_EXPIRED_CODE = "IMPORT_PREVIEW_EXPIRED"
_IMPORT_EXPIRED_PREVIEW_STATUS = "preview-stale"
_PENDING_JSON_STATUS_PATTERN = (
    r'"(?:s|\\u0073)(?:t|\\u0074)(?:a|\\u0061)(?:t|\\u0074)(?:u|\\u0075)(?:s|\\u0073)"[ \t\r\n]*:[ \t\r\n]*'
    r'"(?:p|\\u0070)(?:e|\\u0065)(?:n|\\u006[eE])(?:d|\\u0064)(?:i|\\u0069)(?:n|\\u006[eE])(?:g|\\u0067)"'
)
WINDOWS_RESERVED_PATH_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{index}" for index in range(1, 10)),
    *(f"lpt{index}" for index in range(1, 10)),
})


class ImportRuntimeError(ValueError):
    code = "IMPORT_RUNTIME_INVALID"
    http_status = 400

    def __init__(self, message: str, details: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.details = dict(details or {})


class ImportRuntimeConflict(ImportRuntimeError):
    code = "IMPORT_RUNTIME_CONFLICT"
    http_status = 409


class ImportRuntimeNotFound(ImportRuntimeError):
    code = "IMPORT_RUNTIME_NOT_FOUND"
    http_status = 404


class ImportRuntimeForbidden(ImportRuntimeError):
    code = "IMPORT_RUNTIME_FORBIDDEN"
    http_status = 403


class ImportRuntimeQuotaExceeded(ImportRuntimeError):
    code = "IMPORT_UPLOAD_QUOTA_EXCEEDED"
    http_status = 413


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def future_text(seconds: int) -> str:
    return (datetime.now() + timedelta(seconds=max(1, int(seconds)))).isoformat(timespec="seconds")


def import_record_is_expired(record: Mapping[str, Any]) -> bool:
    """Treat a durable import record without a valid future expiry as expired."""

    raw_expiry = str(record.get("expiresAt") or "").strip()
    if not raw_expiry:
        return True
    try:
        expiry = datetime.fromisoformat(raw_expiry)
    except ValueError:
        return True
    now = datetime.now(expiry.tzinfo) if expiry.tzinfo is not None else datetime.now()
    return expiry <= now


def import_job_preview_is_expired(job: Mapping[str, Any]) -> bool:
    return job["status"] == "preview-ready" and import_record_is_expired(job)


def _file_identity(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


def _descriptor_digest(descriptor: int, expected_size: int, label: str) -> str:
    try:
        os.lseek(descriptor, 0, os.SEEK_SET)
    except OSError as error:
        raise ImportRuntimeConflict(f"无法重新验证{label}") from error
    digest = hashlib.sha256()
    remaining = int(expected_size)
    while remaining:
        try:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
        except OSError as error:
            raise ImportRuntimeConflict(f"读取{label}失败") from error
        if not chunk:
            raise ImportRuntimeConflict(f"{label}在读取期间发生变化")
        digest.update(chunk)
        remaining -= len(chunk)
    if os.read(descriptor, 1):
        raise ImportRuntimeConflict(f"{label}在读取期间发生变化")
    return digest.hexdigest()


def _regular_file_state(metadata: os.stat_result, label: str) -> tuple[int, int, int, int, int, int]:
    if stat_metadata_is_link_like(metadata) or not stat.S_ISREG(metadata.st_mode):
        raise ImportRuntimeConflict(f"{label}不是安全普通文件")
    if int(metadata.st_nlink) != 1:
        raise ImportRuntimeConflict(f"{label}存在多个 hard link")
    device, inode = _metadata_identity(metadata, label)
    return (
        device,
        inode,
        int(metadata.st_size),
        int(metadata.st_mtime_ns),
        int(metadata.st_ctime_ns),
        int(metadata.st_nlink),
    )


@contextmanager
def trusted_source_stream(source_path: Path, *, project_root: Path) -> Any:
    """Open an import source beneath a locked parent directory without path-follow races."""

    path = Path(os.path.abspath(Path(source_path).expanduser()))
    parent = path.parent
    parent_metadata = _path_lstat(parent)
    if parent_metadata is None or stat_metadata_is_link_like(parent_metadata) or not stat.S_ISDIR(parent_metadata.st_mode):
        raise ImportRuntimeConflict("导入源文件父目录不安全")
    project = Path(os.path.abspath(project_root))
    try:
        path.relative_to(project)
    except ValueError:
        trusted_anchor = parent
        _assert_link_free_ancestor_chain(parent)
    else:
        trusted_anchor = project
    directory: TrustedDirectory | None = None
    descriptor = -1
    try:
        directory = TrustedDirectory(
            parent,
            expected_identity=_metadata_identity(parent_metadata, "导入源文件父目录"),
            trusted_anchor=trusted_anchor,
        )
        descriptor = directory.open_file(path.name)
        metadata = os.fstat(descriptor)
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            yield stream, metadata
    except (OSError, TrustedPathError) as error:
        raise ImportRuntimeConflict("导入源文件无法安全打开") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if directory is not None:
            directory.close()


@contextmanager
def verified_upload_staging_source(
    upload: Mapping[str, Any],
    *,
    project_root: Path,
) -> Any:
    """Seal a persisted upload into a private file and verify both files around staging."""

    user_workspace_key = str(upload.get("userWorkspaceKey") or "")
    workspace_key = str(upload.get("workspaceKey") or "")
    root = import_runtime_root(project_root, user_workspace_key, workspace_key)
    root_metadata = _path_lstat(root)
    if root_metadata is None or not stat.S_ISDIR(root_metadata.st_mode):
        raise ImportRuntimeConflict("导入暂存目录不存在")
    root_identity = _metadata_identity(root_metadata, "导入暂存目录")
    source_path = Path(str(upload.get("path") or ""))
    source_name = source_path.name
    sealed_name = (
        f".{safe_token(upload.get('uploadToken'), '上传令牌')}."
        f"{uuid.uuid4().hex}.staging{str(upload.get('suffix') or '')}"
    )
    directory: TrustedDirectory | None = None
    source_descriptor = -1
    sealed_descriptor = -1
    try:
        directory = TrustedDirectory(
            root,
            expected_identity=root_identity,
            trusted_anchor=Path(os.path.abspath(project_root)),
        )
        try:
            if source_path.parent.resolve(strict=True) != directory.path:
                raise ImportRuntimeConflict("上传暂存文件路径不安全")
        except OSError as error:
            raise ImportRuntimeConflict("上传暂存文件路径不安全") from error
        source_path = directory.path / source_name
        source_descriptor = directory.open_file(source_name)
        sealed_path = directory.path / sealed_name
        sealed_descriptor = directory.create_file(sealed_name)
        expected_size = int(upload.get("sizeBytes") or 0)
        expected_digest = str(upload.get("sha256") or "")
        source_before = os.fstat(source_descriptor)
        source_state = _regular_file_state(source_before, "上传暂存文件")
        source_lexical = _path_lstat(source_path)
        if source_lexical is None or _regular_file_state(source_lexical, "上传暂存文件")[:2] != source_state[:2]:
            raise ImportRuntimeConflict("上传暂存文件在打开期间被替换")
        if int(source_before.st_size) != expected_size:
            raise ImportRuntimeConflict("上传暂存文件大小与持久回执不一致")
        initial_digest = _descriptor_digest(source_descriptor, expected_size, "上传暂存文件")
        if not hmac.compare_digest(initial_digest, expected_digest):
            raise ImportRuntimeConflict("上传暂存文件摘要与持久回执不一致")

        os.lseek(source_descriptor, 0, os.SEEK_SET)
        remaining = expected_size
        copied_digest = hashlib.sha256()
        while remaining:
            chunk = os.read(source_descriptor, min(1024 * 1024, remaining))
            if not chunk:
                raise ImportRuntimeConflict("上传暂存文件在密封期间发生变化")
            offset = 0
            while offset < len(chunk):
                written = os.write(sealed_descriptor, chunk[offset:])
                if written <= 0:
                    raise ImportRuntimeConflict("无法写入导入密封副本")
                offset += written
            copied_digest.update(chunk)
            remaining -= len(chunk)
        if os.read(source_descriptor, 1):
            raise ImportRuntimeConflict("上传暂存文件在密封期间发生变化")
        os.fsync(sealed_descriptor)
        if not hmac.compare_digest(copied_digest.hexdigest(), expected_digest):
            raise ImportRuntimeConflict("上传暂存文件摘要与密封副本不一致")
        source_after_copy = os.fstat(source_descriptor)
        source_lexical = _path_lstat(source_path)
        if (
            source_lexical is None
            or _regular_file_state(source_after_copy, "上传暂存文件") != source_state
            or _regular_file_state(source_lexical, "上传暂存文件")[:2] != source_state[:2]
            or not hmac.compare_digest(
                _descriptor_digest(source_descriptor, expected_size, "上传暂存文件"),
                expected_digest,
            )
        ):
            raise ImportRuntimeConflict("上传暂存文件在密封期间发生变化")
        sealed_before = os.fstat(sealed_descriptor)
        sealed_state = _regular_file_state(sealed_before, "导入密封副本")
        sealed_lexical = _path_lstat(sealed_path)
        if sealed_lexical is None or _regular_file_state(sealed_lexical, "导入密封副本")[:2] != sealed_state[:2]:
            raise ImportRuntimeConflict("导入密封副本在创建期间被替换")
        if not hmac.compare_digest(
            _descriptor_digest(sealed_descriptor, expected_size, "导入密封副本"),
            expected_digest,
        ):
            raise ImportRuntimeConflict("导入密封副本摘要不一致")

        sealed_writer = sealed_descriptor
        sealed_descriptor = -1
        sealed_descriptor = directory.seal_file_read_only(sealed_writer, sealed_name)
        reopened_sealed = os.fstat(sealed_descriptor)
        reopened_lexical = _path_lstat(sealed_path)
        if (
            reopened_lexical is None
            or _regular_file_state(reopened_sealed, "导入密封副本") != sealed_state
            or _regular_file_state(reopened_lexical, "导入密封副本")[:2] != sealed_state[:2]
            or not hmac.compare_digest(
                _descriptor_digest(sealed_descriptor, expected_size, "导入密封副本"),
                expected_digest,
            )
        ):
            raise ImportRuntimeConflict("导入密封副本在封存期间发生变化")
        yield sealed_path, expected_digest

        sealed_after = os.fstat(sealed_descriptor)
        sealed_lexical = _path_lstat(sealed_path)
        source_after = os.fstat(source_descriptor)
        source_lexical = _path_lstat(source_path)
        rechecked_root = import_runtime_root(project_root, user_workspace_key, workspace_key)
        rechecked_root_metadata = _path_lstat(rechecked_root)
        if (
            sealed_lexical is None
            or source_lexical is None
            or rechecked_root_metadata is None
            or _regular_file_state(sealed_after, "导入密封副本") != sealed_state
            or _regular_file_state(sealed_lexical, "导入密封副本")[:2] != sealed_state[:2]
            or _regular_file_state(source_after, "上传暂存文件") != source_state
            or _regular_file_state(source_lexical, "上传暂存文件")[:2] != source_state[:2]
            or _metadata_identity(rechecked_root_metadata, "导入暂存目录") != root_identity
            or directory.identity != root_identity
            or not hmac.compare_digest(
                _descriptor_digest(sealed_descriptor, expected_size, "导入密封副本"),
                expected_digest,
            )
            or not hmac.compare_digest(
                _descriptor_digest(source_descriptor, expected_size, "上传暂存文件"),
                expected_digest,
            )
        ):
            raise ImportRuntimeConflict("上传暂存文件或密封副本在暂存期间发生变化")
    except (OSError, TrustedPathError) as error:
        raise ImportRuntimeConflict("上传暂存文件或密封副本无法安全处理") from error
    finally:
        if sealed_descriptor >= 0:
            if directory is not None:
                try:
                    directory.discard_file(sealed_descriptor, sealed_name)
                except (OSError, TrustedPathError):
                    pass
            else:
                os.close(sealed_descriptor)
        if source_descriptor >= 0:
            os.close(source_descriptor)
        if directory is not None:
            directory.close()


def parse_json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    try:
        parsed = json.loads(str(value or "{}"))
    except json.JSONDecodeError:
        return {}
    return dict(parsed) if isinstance(parsed, dict) else {}


def _normalize_token(value: Any) -> str:
    return str(value or "").strip().lower()


def safe_token(value: Any, label: str) -> str:
    token = _normalize_token(value)
    if not TOKEN_PATTERN.fullmatch(token):
        raise ImportRuntimeError(f"{label}格式错误")
    return token


def stage_table_for_upload(upload_token: str) -> str:
    return import_staging_table_name(safe_token(upload_token, "上传令牌"))


def _require_duckdb_connection(connection: Any, *, writable: bool = False) -> None:
    if not isinstance(connection, WorkspaceDatabaseConnection) or connection.engine != "duckdb":
        raise ImportRuntimeError("普通导入运行时只接受受控 DuckDB 工作区连接")
    if writable and connection.read_only:
        raise ImportRuntimeError("导入运行时表初始化需要可写 DuckDB 工作区连接")


def _duckdb_staging_table_digest(
    connection: Any,
    table_name: str,
    columns: list[str],
    schema: list[dict[str, Any]],
) -> str:
    row_number = quote_identifier("__row_no")
    table = quote_identifier(table_name)
    try:
        count, distinct_count, minimum, maximum = connection.execute(
            f"SELECT COUNT(*), COUNT(DISTINCT {row_number}), MIN({row_number}), MAX({row_number}) "
            f"FROM {table}"
        ).fetchone()
        row_count = int(count or 0)
        if row_count and (
            int(distinct_count or 0) != row_count
            or int(minimum or 0) != 1
            or int(maximum or 0) != row_count
        ):
            raise ImportRuntimeConflict("持久导入暂存表行序不连续")

        from import_dashboard_data import import_digest_chunks

        chunks = import_digest_chunks(
            connection, table_name, columns, IMPORT_STAGING_DIGEST_CHUNK_ROWS, staging_rows=row_count,
        )
    except ImportRuntimeConflict:
        raise
    except Exception as error:
        raise ImportRuntimeConflict("DuckDB 持久导入暂存摘要计算失败") from error

    digest = hashlib.sha256()
    digest.update(compact_sorted_json({
        "schema": IMPORT_STAGING_DIGEST_SCHEMA,
        "codec": "duckdb-merkle-sha256-v1",
        "engine": "duckdb",
        "chunkRows": IMPORT_STAGING_DIGEST_CHUNK_ROWS,
        "columns": schema,
    }).encode("utf-8"))
    digest.update(b"\n")
    chunk_rows = 0
    for expected_chunk, row in enumerate(chunks):
        chunk_no = int(row[0])
        chunk_count = int(row[1] or 0)
        chunk_digest = str(row[2] or "")
        if (
            chunk_no != expected_chunk
            or chunk_count < 1
            or not re.fullmatch(r"[0-9a-f]{64}", chunk_digest)
        ):
            raise ImportRuntimeConflict("DuckDB 持久导入暂存摘要分块无效")
        digest.update(compact_sorted_json([chunk_no, chunk_count, chunk_digest]).encode("ascii"))
        digest.update(b"\n")
        chunk_rows += chunk_count
    if chunk_rows != row_count:
        raise ImportRuntimeConflict("DuckDB 持久导入暂存摘要行数不一致")
    digest.update(f"rows:{row_count}".encode("ascii"))
    return digest.hexdigest()


def calculate_staging_table_digest(connection: Any, staging_table: str) -> str:
    """Bind a preview to the ordered schema and values in its durable staging table."""

    _require_duckdb_connection(connection)
    table_name = str(staging_table or "")
    if not IMPORT_STAGING_TABLE_PATTERN.fullmatch(table_name):
        raise ImportRuntimeConflict("持久导入暂存表名不安全")
    with connection.consistent_read():
        table_info = connection.execute(
            f"PRAGMA table_info({quote_identifier(table_name)})"
        ).fetchall()
        schema = [
            {
                "ordinal": int(row[0]),
                "name": str(row[1]),
                "type": str(row[2] or ""),
                "notNull": bool(row[3]),
                "default": None if row[4] is None else str(row[4]),
                "primaryKey": bool(row[5]),
            }
            for row in table_info
        ]
        columns = [column["name"] for column in schema]
        if not columns or columns[0] != "__row_no":
            raise ImportRuntimeConflict("持久导入暂存表缺少稳定行序")
        if str(schema[0]["type"]).upper() != "BIGINT":
            raise ImportRuntimeConflict("DuckDB 持久导入暂存表行序类型无效")
        return _duckdb_staging_table_digest(connection, table_name, columns, schema)


def staging_receipt_digest_matches(expected: str, actual: str, *, sealed: bool = False) -> bool:
    """Compare ASCII digests and reject malformed text in confirmed staging."""
    if expected.isascii() and actual.isascii():
        return hmac.compare_digest(expected, actual)
    if sealed:
        raise ImportRuntimeConflict(
            "导入暂存摘要缺失或不一致，请重新上传",
            {"code": "IMPORT_STAGING_DIGEST_MISMATCH"},
        )
    return False


def _staging_table_digest_matches(
    connection: Any, staging_table: str, expected_digest: Any, *, sealed: bool,
) -> bool:
    expected = str(expected_digest or "")
    if not expected:
        return False
    try:
        actual = calculate_staging_table_digest(connection, staging_table)
    except Exception:  # noqa: BLE001 - an invalid internal stage must be rebuilt, never reused
        return False
    return staging_receipt_digest_matches(expected, actual, sealed=sealed)


def reusable_import_staging(
    connection: sqlite3.Connection, upload: Mapping[str, Any], staging_table: str, *, sealed: bool = False,
) -> dict[str, Any] | None:
    """Return ready staging only when the upload and stored table still match."""
    staging = upload.get("staging")
    if not isinstance(staging, dict) or staging.get("status") != "ready":
        return None
    if not table_exists(connection, staging_table):
        return None
    upload_digest = str(upload.get("sha256") or "")
    staging_upload_digest = str(staging.get("uploadDigest") or "")
    if not upload_digest or not staging_receipt_digest_matches(upload_digest, staging_upload_digest, sealed=sealed):
        return None
    if not _staging_table_digest_matches(connection, staging_table, staging.get("stagingDigest"), sealed=sealed):
        return None
    return staging


def _upgrade_import_upload_schema(connection: WorkspaceDatabaseConnection) -> None:
    upload_defaults = database_table_column_defaults(connection, IMPORT_UPLOAD_TABLE)
    missing_columns = [
        (column, definition)
        for column, definition in (
            ("上传请求键", "TEXT NOT NULL DEFAULT ''"),
            ("暂存表名", "TEXT NOT NULL DEFAULT ''"),
            ("暂存JSON", "TEXT NOT NULL DEFAULT '{}'"),
        )
        if column not in upload_defaults
    ]
    repair_scope: tuple[str, str] | None = None
    if not missing_columns:
        # Only the legacy ALTER path installed blank defaults for these fields.
        if all(upload_defaults.get(column) != "''" for column in ("上传请求键", "暂存表名")):
            return
        descriptor = connection.descriptor
        repair_scope = (descriptor.user_workspace_key, descriptor.workspace_key)
        if not all(repair_scope) or not {
            "用户工作区键", "沙盒工作区键", "存储路径", "状态",
        }.issubset(upload_defaults):
            return

    upload_table = quote_identifier(IMPORT_UPLOAD_TABLE)
    stage_missing = '"暂存表名" = \'\''
    request_missing = 'upload."上传请求键" = \'\''
    legacy_request_key = '\'legacy-\' || upload."上传令牌"'
    scope_filter = ""
    stage_statuses: tuple[str, ...] = ()
    if repair_scope is not None:
        # A recovery point strips paths and stage references together. Only
        # original receipts with a source path are eligible for this retry.
        scope_filter = f' AND {_IMPORT_SCOPE_WHERE} AND "存储路径" COLLATE "binary" <> \'\''
        stage_statuses = IMPORT_REUSABLE_UPLOAD_STATUSES
        stage_missing += f' AND list_contains(backfill.statuses, {_IMPORT_STATUS_SQL})'
        request_missing += (
            f' AND NOT EXISTS (SELECT 1 FROM {upload_table} AS existing '
            'WHERE existing."用户工作区键" COLLATE "binary" = upload."用户工作区键" COLLATE "binary" '
            'AND existing."沙盒工作区键" COLLATE "binary" = upload."沙盒工作区键" COLLATE "binary" '
            f'AND existing."上传请求键" = {legacy_request_key})'
        )

    def incomplete_receipts() -> list[tuple[str, str | None]]:
        rows = connection.execute(
            f'SELECT "上传令牌", ({stage_missing}) AS needs_stage FROM {upload_table} AS upload '
            'CROSS JOIN (SELECT ?::VARCHAR[] AS statuses) AS backfill '
            f'WHERE (({request_missing}) OR ({stage_missing})){scope_filter}',
            (list(stage_statuses), *(repair_scope or ())),
        ).fetchall()
        return [
            (token, stage_table_for_upload(token) if needs_stage else None)
            for token, needs_stage in rows
            if repair_scope is None or TOKEN_PATTERN.fullmatch(_normalize_token(token))
        ]

    # Only open a write transaction for real upgrades or rows eligible for repair.
    repairs = incomplete_receipts() if repair_scope is not None else []
    if not missing_columns and not repairs:
        return
    started_transaction = not connection.in_transaction
    if started_transaction:
        connection.execute("BEGIN TRANSACTION")
    try:
        for column, definition in missing_columns:
            add_database_column(connection, IMPORT_UPLOAD_TABLE, column, definition)
        if missing_columns:
            repairs = incomplete_receipts()
        if repairs:
            tokens, stage_names = zip(*repairs)
            # The stored token identifies the row; normalized tokens only determine the stage name.
            connection.execute(
                f'UPDATE {upload_table} AS upload SET '
                f'"上传请求键" = CASE WHEN {request_missing} THEN {legacy_request_key} ELSE "上传请求键" END, '
                f'"暂存表名" = CASE WHEN {stage_missing} AND backfill.stage_name IS NOT NULL '
                'THEN backfill.stage_name ELSE "暂存表名" END '
                'FROM (SELECT UNNEST(?) AS token, UNNEST(?::VARCHAR[]) AS stage_name, ?::VARCHAR[] AS statuses) AS backfill '
                'WHERE upload."上传令牌" COLLATE "binary" = backfill.token '
                f'AND (({request_missing}) OR (({stage_missing}) AND backfill.stage_name IS NOT NULL)){scope_filter}',
                (list(tokens), list(stage_names), list(stage_statuses), *(repair_scope or ())),
            )
    except BaseException:
        if started_transaction and connection.in_transaction:
            connection.rollback()
        raise


def ensure_import_runtime_tables(connection: sqlite3.Connection) -> None:
    _require_duckdb_connection(connection, writable=True)
    # Read the control schema once per check. Do not cache across transactions:
    # a rolled back migration must be retried on the next use.
    tables = (IMPORT_UPLOAD_TABLE, IMPORT_EXECUTION_JOB_TABLE, IMPORT_FIRST_BATCH_TABLE)
    columns: dict[str, set[str]] = {table: set() for table in tables}
    for table, column in connection.execute(
        """
        SELECT c.table_name, c.column_name FROM duckdb_columns() c
        JOIN duckdb_tables() t ON t.table_oid = c.table_oid AND t.database_oid = c.database_oid
        WHERE c.database_name = current_database() AND c.schema_name = current_schema()
          AND NOT t.temporary AND c.table_name IN (?, ?, ?)
        """,
        tables,
    ).fetchall():
        columns[table].add(column)
    indexes = {(table, name) for table, name in connection.execute(
        """
        SELECT table_name, index_name FROM duckdb_indexes()
        WHERE database_name = current_database() AND schema_name = current_schema()
          AND table_name IN (?, ?)
        """,
        (IMPORT_UPLOAD_TABLE, IMPORT_EXECUTION_JOB_TABLE),
    ).fetchall()}
    upload_columns = columns[IMPORT_UPLOAD_TABLE]
    if upload_columns:
        _upgrade_import_upload_schema(connection)
    else:
        if not connection.in_transaction:
            connection.execute("BEGIN TRANSACTION")
        connection.execute(
            f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(IMPORT_UPLOAD_TABLE)} (
            "上传令牌" TEXT PRIMARY KEY,
            "用户工作区键" TEXT NOT NULL,
            "沙盒工作区键" TEXT NOT NULL,
            "上传请求键" TEXT NOT NULL,
            "文件名" TEXT NOT NULL,
            "扩展名" TEXT NOT NULL,
            "文件大小" INTEGER NOT NULL,
            "文件摘要" TEXT NOT NULL,
            "存储路径" TEXT NOT NULL,
            "状态" TEXT NOT NULL,
            "认领任务键" TEXT NOT NULL DEFAULT '',
            "暂存表名" TEXT NOT NULL,
            "暂存JSON" TEXT NOT NULL DEFAULT '{{}}',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL,
            "过期时间" TEXT NOT NULL
            ,UNIQUE ("用户工作区键", "沙盒工作区键", "上传请求键")
        )
        """
        )
    index_names = ("idx_abcd_import_upload_request", "idx_abcd_import_upload_scope")
    # Each workspace already owns a separate database, so indexes whose leading
    # scope columns are constant provide little selectivity.  The upload table
    # also owns an identical table-level UNIQUE constraint for request-key
    # idempotency, making ``idx_abcd_import_upload_request`` redundant.  DuckDB
    # builds ART delta indexes while concurrent short control-plane writes are
    # committed; retaining either explicit import-control index caused long
    # folder imports to invalidate the database with
    # BoundIndex::CreateDeltaIndex. Keep the constraints as the correctness
    # boundary and let DuckDB scan these small receipt tables.
    for index_name in index_names:
        if (IMPORT_UPLOAD_TABLE, index_name) in indexes:
            connection.execute(f"DROP INDEX {quote_identifier(index_name)}")
    job_columns = columns[IMPORT_EXECUTION_JOB_TABLE]
    if not job_columns:
        connection.execute(
            f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} (
            "任务键" TEXT PRIMARY KEY,
            "上传令牌" TEXT NOT NULL,
            "用户工作区键" TEXT NOT NULL,
            "沙盒工作区键" TEXT NOT NULL,
            "请求幂等键" TEXT NOT NULL,
            "操作键" TEXT NOT NULL,
            "执行方式" TEXT NOT NULL,
            "导入动作" TEXT NOT NULL,
            "目标表键" TEXT NOT NULL DEFAULT '',
            "唯一键JSON" TEXT NOT NULL DEFAULT '[]',
            "冲突规则" TEXT NOT NULL DEFAULT '',
            "意图摘要" TEXT NOT NULL,
            "计划摘要" TEXT NOT NULL DEFAULT '',
            "目标版本" TEXT NOT NULL DEFAULT '',
            "暂存表名" TEXT NOT NULL,
            "首次批次键" TEXT NOT NULL DEFAULT '',
            "更新批次JSON" TEXT NOT NULL DEFAULT '',
            "状态" TEXT NOT NULL,
            "阶段" TEXT NOT NULL,
            "进度" INTEGER NOT NULL DEFAULT 0,
            "消息" TEXT NOT NULL DEFAULT '',
            "预演JSON" TEXT NOT NULL DEFAULT '{{}}',
            "结果JSON" TEXT NOT NULL DEFAULT '{{}}',
            "错误JSON" TEXT NOT NULL DEFAULT '{{}}',
            "运行实例键" TEXT NOT NULL,
            "操作者" TEXT NOT NULL DEFAULT 'local-owner',
            "角色" TEXT NOT NULL DEFAULT 'owner',
            "来源" TEXT NOT NULL DEFAULT 'frontend',
            "取消请求" INTEGER NOT NULL DEFAULT 0,
            "{IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN}" INTEGER NOT NULL DEFAULT 0,
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL,
            "过期时间" TEXT NOT NULL,
            UNIQUE ("用户工作区键", "沙盒工作区键", "请求幂等键")
        )
        """
        )
    for column, definition in (
        ("操作者", "TEXT NOT NULL DEFAULT 'local-owner'"),
        ("角色", "TEXT NOT NULL DEFAULT 'owner'"),
        ("来源", "TEXT NOT NULL DEFAULT 'frontend'"),
        ("取消请求", "INTEGER NOT NULL DEFAULT 0"),
        (IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN, "INTEGER NOT NULL DEFAULT 0"),
        ("首次批次键", "TEXT NOT NULL DEFAULT ''"),
        ("更新批次JSON", "TEXT NOT NULL DEFAULT ''"),
    ):
        if job_columns and column not in job_columns:
            add_database_column(connection, IMPORT_EXECUTION_JOB_TABLE, column, definition)
    if (IMPORT_EXECUTION_JOB_TABLE, "idx_abcd_import_job_scope") in indexes:
        connection.execute('DROP INDEX "idx_abcd_import_job_scope"')
    if columns[IMPORT_FIRST_BATCH_TABLE]:
        return
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(IMPORT_FIRST_BATCH_TABLE)} (
            "批次键" TEXT PRIMARY KEY,
            "用户工作区键" TEXT NOT NULL,
            "沙盒工作区键" TEXT NOT NULL,
            "请求幂等键" TEXT NOT NULL,
            "状态" TEXT NOT NULL,
            "操作者" TEXT NOT NULL DEFAULT 'local-owner',
            "角色" TEXT NOT NULL DEFAULT 'owner',
            "来源" TEXT NOT NULL DEFAULT 'frontend',
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL,
            UNIQUE ("用户工作区键", "沙盒工作区键")
        )
        """
    )


def _normalize_import_batch_key(value: Any) -> str:
    key = str(value or "").strip().lower()
    if not IMPORT_BATCH_KEY_PATTERN.fullmatch(key):
        raise ImportRuntimeError("批量首次导入键格式错误")
    return key


def _ordinary_import_table_keys(connection: sqlite3.Connection) -> set[str]:
    return {str(key) for key in read_registered_table_keys(connection) if str(key or "").strip()}


def _first_batch_owned_table_keys(
    connection: sqlite3.Connection,
    user_workspace_key: str,
    workspace_key: str,
    batch_key: str,
) -> set[str]:
    rows = connection.execute(
        f'SELECT "结果JSON" FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        f'WHERE {_IMPORT_SCOPE_WHERE} '
        f'AND "首次批次键" = ? AND {_IMPORT_STATUS_SQL} = \'succeeded\'',
        (user_workspace_key, workspace_key, batch_key),
    ).fetchall()
    owned: set[str] = set()
    for row in rows:
        result = parse_json_object(row[0])
        import_result = result.get("importResult") if isinstance(result.get("importResult"), Mapping) else result
        table_key = str(import_result.get("tableKey") or "").strip()
        if table_key:
            owned.add(table_key)
    return owned


def _first_batch_from_row(row: WorkspaceRow) -> dict[str, Any]:
    return {
        "schema": IMPORT_FIRST_BATCH_SCHEMA,
        "batchKey": str(row["批次键"]),
        "userWorkspaceKey": str(row["用户工作区键"]),
        "workspaceKey": str(row["沙盒工作区键"]),
        "requestKey": str(row["请求幂等键"]),
        "status": str(row["状态"]),
        "actor": str(row["操作者"] or "local-owner"),
        "role": str(row["角色"] or "owner"),
        "source": str(row["来源"] or "frontend"),
        "createdAt": str(row["创建时间"]),
        "updatedAt": str(row["更新时间"]),
    }


def _first_batch_scope_row(
    connection: WorkspaceDatabaseConnection,
    user_workspace_key: str,
    workspace_key: str,
) -> WorkspaceRow | None:
    return connection.execute(
        f'SELECT * FROM {quote_identifier(IMPORT_FIRST_BATCH_TABLE)} '
        f'WHERE {_IMPORT_SCOPE_WHERE}',
        (user_workspace_key, workspace_key),
    ).fetchone()


def _require_first_import_batch(
    connection: WorkspaceDatabaseConnection, user_workspace_key: str, workspace_key: str, batch_key: str,
) -> dict[str, Any]:
    ensure_import_runtime_tables(connection)
    normalized_batch_key = _normalize_import_batch_key(batch_key)
    row = _first_batch_scope_row(connection, user_workspace_key, workspace_key)
    if row is None or str(row["批次键"]) != normalized_batch_key:
        raise ImportRuntimeNotFound("未找到批量首次导入预留")
    return _first_batch_from_row(row)


def _same_import_subject(receipt: Mapping[str, Any], actor: str, role: str, source: str) -> bool:
    return (receipt["actor"], receipt["role"], receipt["source"]) == (actor, role, source)


def _assert_import_subject(receipt: Mapping[str, Any], actor: str, role: str, source: str) -> None:
    if not _same_import_subject(receipt, actor, role, source):
        raise ImportRuntimeConflict(
            "当前操作者、角色或请求来源与原导入不一致",
            {"code": "IMPORT_SUBJECT_MISMATCH", "committed": False},
        )


def _assert_first_batch_workspace_unchanged(
    connection: sqlite3.Connection,
    user_workspace_key: str,
    workspace_key: str,
    batch_key: str,
) -> set[str]:
    owned = _first_batch_owned_table_keys(connection, user_workspace_key, workspace_key, batch_key)
    unexpected = sorted(_ordinary_import_table_keys(connection) - owned)
    if unexpected:
        raise ImportRuntimeConflict(
            "工作区在批量首次导入期间出现了其它数据源，已停止后续写入",
            {"code": "IMPORT_FIRST_BATCH_WORKSPACE_CHANGED", "unexpectedTableKeys": unexpected},
        )
    return owned


def reserve_first_import_batch(
    connection: WorkspaceDatabaseConnection,
    *,
    user_workspace_key: str,
    workspace_key: str,
    batch_key: str,
    request_key: str,
    actor: str = "local-owner",
    role: str = "owner",
    source: str = "frontend",
) -> dict[str, Any]:
    ensure_import_runtime_tables(connection)
    normalized_batch_key = _normalize_import_batch_key(batch_key)
    stable_request_key = str(request_key or "").strip()
    if not stable_request_key or len(stable_request_key) > 200:
        raise ImportRuntimeError("批量首次导入 requestKey 必须为 1-200 个字符")

    if table_exists(connection, IMPORT_RELEASED_BATCH_TABLE) and connection.execute(
        f'SELECT 1 FROM {quote_identifier(IMPORT_RELEASED_BATCH_TABLE)} '
        'WHERE "用户工作区键" = ? AND "沙盒工作区键" = ? AND ("批次键" = ? OR "请求幂等键" = ?) LIMIT 1',
        (user_workspace_key, workspace_key, normalized_batch_key, stable_request_key),
    ).fetchone():
        raise ImportRuntimeConflict("该批次键或 requestKey 对应的首次导入已经释放", {"committed": False})

    def validate_replay(existing: dict[str, Any]) -> dict[str, Any]:
        _assert_import_subject(existing, actor, role, source)
        if existing["status"] not in {"reserved", "active"}:
            raise ImportRuntimeConflict("该批量首次导入已经结束，不能继续写入", {"status": existing["status"]})
        _assert_first_batch_workspace_unchanged(connection, user_workspace_key, workspace_key, normalized_batch_key)
        return existing

    existing_row = _first_batch_scope_row(connection, user_workspace_key, workspace_key)
    if existing_row is not None:
        existing = _first_batch_from_row(existing_row)
        if existing["batchKey"] == normalized_batch_key and existing["requestKey"] == stable_request_key:
            return validate_replay(existing)
        if existing["batchKey"] == normalized_batch_key or existing["requestKey"] == stable_request_key:
            raise ImportRuntimeConflict("批次键或 requestKey 已用于另一项首次导入", {"committed": False})
        if existing["status"] == "canceled" and not _ordinary_import_table_keys(connection):
            # Keep the single live reservation per scope. Archive even pre-upgrade
            # cancellations when replacing them, in the same transaction as the new row.
            history = quote_identifier(IMPORT_RELEASED_BATCH_TABLE)
            connection.execute(f"""
                CREATE TABLE IF NOT EXISTS {history} (
                    "用户工作区键" TEXT NOT NULL, "沙盒工作区键" TEXT NOT NULL,
                    "批次键" TEXT NOT NULL, "请求幂等键" TEXT NOT NULL,
                    PRIMARY KEY ("用户工作区键", "沙盒工作区键", "批次键"),
                    UNIQUE ("用户工作区键", "沙盒工作区键", "请求幂等键")
                )
            """)
            connection.execute(
                f'INSERT INTO {history} VALUES (?, ?, ?, ?)',
                (user_workspace_key, workspace_key, existing["batchKey"], existing["requestKey"]),
            )
            removed = connection.execute(
                f'DELETE FROM {quote_identifier(IMPORT_FIRST_BATCH_TABLE)} '
                f'WHERE {_FIRST_BATCH_SCOPE_AND_KEY_WHERE} '
                f'AND "请求幂等键" COLLATE "binary" = ? AND {_IMPORT_STATUS_SQL} = ? RETURNING "批次键"',
                (user_workspace_key, workspace_key, existing["batchKey"], existing["requestKey"], "canceled"),
            ).fetchone()
            if removed is None:
                raise ImportRuntimeConflict("首次导入预留已变化，请重新核对")
        else:
            raise ImportRuntimeConflict(
                "当前工作区已被另一项批量首次导入占用或已经完成首次导入",
                {"status": existing["status"], "batchKey": existing["batchKey"]},
            )
    ordinary_tables = sorted(_ordinary_import_table_keys(connection))
    if ordinary_tables:
        raise ImportRuntimeConflict(
            "当前工作区已有数据源；批量首次导入只能在空白新工作区执行",
            {"code": "IMPORT_FIRST_BATCH_NOT_EMPTY", "tableKeys": ordinary_tables},
        )
    timestamp = now_text()
    table = quote_identifier(IMPORT_FIRST_BATCH_TABLE)
    try:
        # DuckDB's ON CONFLICT check can conflate legacy case-insensitive scopes.
        inserted = connection.execute(
            f"""
            INSERT INTO {table}
            ("批次键", "用户工作区键", "沙盒工作区键", "请求幂等键", "状态",
             "操作者", "角色", "来源", "创建时间", "更新时间")
            SELECT ?, ?, ?, ?, 'reserved', ?, ?, ?, ?, ?
            WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE {_IMPORT_SCOPE_WHERE})
            RETURNING *
            """,
            (
                normalized_batch_key,
                user_workspace_key,
                workspace_key,
                stable_request_key,
                str(actor or "local-owner"),
                str(role or "owner"),
                str(source or "frontend"),
                timestamp,
                timestamp,
                user_workspace_key,
                workspace_key,
            ),
        ).fetchone()
    except load_duckdb().ConstraintException:
        raise ImportRuntimeConflict("批量首次导入预留发生冲突，请重试") from None
    if inserted is None:
        # A batch key can already belong to another workspace. Only replay an exact-scope row.
        raced = _first_batch_scope_row(connection, user_workspace_key, workspace_key)
        if raced is None:
            raise ImportRuntimeConflict("批量首次导入预留发生冲突，请重试")
        existing = _first_batch_from_row(raced)
        if existing["batchKey"] != normalized_batch_key or existing["requestKey"] != stable_request_key:
            raise ImportRuntimeConflict("当前工作区已被另一项批量首次导入占用")
        return validate_replay(existing)
    return _first_batch_from_row(inserted)


def _set_first_import_batch_status(
    connection: WorkspaceDatabaseConnection, user_workspace_key: str, workspace_key: str,
    batch_key: str, status: Literal["active", "completed", "canceled"], *, expected_status: str | None = None,
) -> dict[str, Any]:
    if expected_status is None:
        prior = _require_first_import_batch(connection, user_workspace_key, workspace_key, batch_key)
        expected_status = prior["status"]
    # Job creation runs outside the workspace lifecycle lock. Every enqueue,
    # including active -> active, must contend with release on the same row.
    try:
        updated = connection.execute(
            f'UPDATE {quote_identifier(IMPORT_FIRST_BATCH_TABLE)} '
            'SET "状态" = ?, "更新时间" = ? '
            f'WHERE {_FIRST_BATCH_SCOPE_AND_KEY_WHERE} AND {_IMPORT_STATUS_SQL} = ? RETURNING *',
            (status, now_text(), user_workspace_key, workspace_key, batch_key, expected_status),
        ).fetchone()
    except load_duckdb().TransactionException as error:
        raise ImportRuntimeConflict(
            "首次导入预留已变化，请重新核对",
            {"code": "IMPORT_FIRST_BATCH_CHANGED", "committed": False},
        ) from error
    if updated is None:
        raise ImportRuntimeConflict(
            "首次导入预留已变化，请重新核对",
            {"code": "IMPORT_FIRST_BATCH_CHANGED", "committed": False},
        )
    return _first_batch_from_row(updated)


def assert_first_import_batch_job_allowed(
    connection: WorkspaceDatabaseConnection,
    job: Mapping[str, Any],
    *,
    activate: bool = False,
) -> None:
    ensure_import_runtime_tables(connection)
    user_workspace_key = str(job.get("userWorkspaceKey") or "")
    workspace_key = str(job.get("workspaceKey") or "")
    batch_key = str(job.get("batchKey") or "").strip().lower()
    row = _first_batch_scope_row(connection, user_workspace_key, workspace_key)
    reservation = _first_batch_from_row(row) if row is not None else None
    active_reservation = (
        reservation if reservation and reservation["status"] in _FIRST_IMPORT_BATCH_OPEN_STATUSES else None
    )
    if active_reservation is None:
        if batch_key:
            raise ImportRuntimeConflict("批量首次导入预留已失效，未执行写入")
        return
    if batch_key != active_reservation["batchKey"]:
        raise ImportRuntimeConflict(
            "当前工作区正在执行批量首次导入，暂不接受其它导入写入",
            {"code": "IMPORT_FIRST_BATCH_RESERVED", "batchKey": active_reservation["batchKey"]},
        )
    _assert_import_subject(
        active_reservation, job.get("actor", "local-owner"), job.get("role", "owner"), job.get("source", "frontend"),
    )
    if str(job.get("action") or "") not in {"create", "append"}:
        raise ImportRuntimeConflict("批量首次导入只允许新建或连续追加")
    owned = _assert_first_batch_workspace_unchanged(
        connection, user_workspace_key, workspace_key, batch_key
    )
    if str(job.get("action") or "") == "append" and str(job.get("tableKey") or "") not in owned:
        raise ImportRuntimeConflict("批量首次导入只能追加到本批次已创建的数据源")
    if activate:
        _set_first_import_batch_status(
            connection, user_workspace_key, workspace_key, active_reservation["batchKey"], "active", expected_status=active_reservation["status"],
        )


def complete_first_import_batch(
    connection: WorkspaceDatabaseConnection,
    user_workspace_key: str,
    workspace_key: str,
    batch_key: str,
    *,
    actor: str = "local-owner",
    role: str = "owner",
    source: str = "frontend",
) -> dict[str, Any]:
    receipt = _require_first_import_batch(connection, user_workspace_key, workspace_key, batch_key)
    batch_key = receipt["batchKey"]
    _assert_import_subject(receipt, actor, role, source)
    if receipt["status"] == "completed":
        return receipt
    if receipt["status"] not in _FIRST_IMPORT_BATCH_OPEN_STATUSES:
        raise ImportRuntimeConflict("批量首次导入已经结束", {"status": receipt["status"]})
    job_rows = connection.execute(
        f'SELECT "上传令牌", "状态" FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        f'WHERE {_IMPORT_SCOPE_WHERE} AND "首次批次键" = ?',
        (user_workspace_key, workspace_key, batch_key),
    ).fetchall()
    unfinished_statuses = sorted({
        str(job_row["状态"])
        for job_row in job_rows
        if str(job_row["状态"]) not in IMPORT_TERMINAL_STATUSES
    })
    if unfinished_statuses:
        raise ImportRuntimeConflict(
            "批量首次导入仍有文件正在处理，不能提前结束预留",
            {"code": "IMPORT_FIRST_BATCH_STILL_RUNNING", "statuses": unfinished_statuses},
        )
    failed_statuses = sorted({
        str(job_row["状态"])
        for job_row in job_rows
        if str(job_row["状态"]) in {"failed", "preview-stale"}
    })
    if failed_statuses:
        raise ImportRuntimeConflict(
            "批量首次导入仍有失败文件，请核对已写入文件后释放预留",
            {"code": "IMPORT_FIRST_BATCH_INCOMPLETE", "statuses": failed_statuses},
        )
    succeeded_uploads = {
        str(job_row["上传令牌"])
        for job_row in job_rows
        if str(job_row["状态"]) == "succeeded"
    }
    canceled_only_uploads = sorted({
        str(job_row["上传令牌"])
        for job_row in job_rows
        if str(job_row["状态"]) == "canceled"
        and str(job_row["上传令牌"]) not in succeeded_uploads
    })
    if canceled_only_uploads:
        raise ImportRuntimeConflict(
            "批量首次导入仍有未成功写入的文件，请核对已写入文件后释放预留",
            {"code": "IMPORT_FIRST_BATCH_INCOMPLETE", "uploadTokens": canceled_only_uploads},
        )
    owned = _assert_first_batch_workspace_unchanged(
        connection, user_workspace_key, workspace_key, batch_key
    )
    if not owned:
        raise ImportRuntimeConflict("批量首次导入尚未创建任何数据源")
    return _set_first_import_batch_status(
        connection, user_workspace_key, workspace_key, receipt["batchKey"], "completed", expected_status=receipt["status"],
    )


def _batch_recovery_state(connection: sqlite3.Connection, batch: Mapping[str, Any]) -> dict[str, Any]:
    jobs = connection.execute(
        f'SELECT "任务键", "状态", "运行实例键" FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        f'WHERE {_IMPORT_SCOPE_WHERE} AND "首次批次键" = ? ORDER BY "任务键"',
        (batch["userWorkspaceKey"], batch["workspaceKey"], batch["batchKey"]),
    ).fetchall()
    # A new job can arrive without changing an already active reservation.
    # Bind recovery to the exact tasks displayed, not only a wall-clock time.
    snapshot = compact_sorted_json([batch, [tuple(row) for row in jobs]])
    return {
        "batchKey": batch["batchKey"],
        "createdAt": batch["createdAt"],
        "succeededFiles": sum(row["状态"] == "succeeded" for row in jobs),
        "activeJobs": sum(
            row["状态"] in IMPORT_ACTIVE_STATUSES and row["运行实例键"] == PROCESS_INSTANCE_KEY for row in jobs
        ),
        "revision": hashlib.sha256(snapshot.encode()).hexdigest(),
    }


def pending_first_import_batch(
    connection: sqlite3.Connection, user_workspace_key: str, workspace_key: str,
    *, actor: str, role: str, source: str,
) -> dict[str, Any] | None:
    """Read the caller's own unfinished reservation without starting or modifying any job."""
    if not table_exists(connection, IMPORT_FIRST_BATCH_TABLE):
        return None
    row = _first_batch_scope_row(connection, user_workspace_key, workspace_key)
    if row is None or row["状态"] not in {"reserved", "active"}:
        return None
    batch = _first_batch_from_row(row)
    if not _same_import_subject(batch, actor, role, source):
        return None
    return _batch_recovery_state(connection, batch)


def cancel_first_import_batch(
    connection: WorkspaceDatabaseConnection,
    user_workspace_key: str,
    workspace_key: str,
    batch_key: str,
    *,
    actor: str = "local-owner",
    role: str = "owner",
    source: str = "frontend",
    expected_revision: str | None = None,
) -> dict[str, Any]:
    receipt = _require_first_import_batch(connection, user_workspace_key, workspace_key, batch_key)
    _assert_import_subject(receipt, actor, role, source)
    if receipt["status"] in {"completed", "canceled"}:
        return receipt
    if expected_revision is not None:
        state = _batch_recovery_state(connection, receipt)
        if state["revision"] != expected_revision or state["activeJobs"]:
            raise ImportRuntimeConflict(
                "该批次已变化或仍有文件正在处理，请重新核对后再释放",
                {"code": "IMPORT_FIRST_BATCH_CHANGED"},
            )
    return _set_first_import_batch_status(
        connection, user_workspace_key, workspace_key, receipt["batchKey"], "canceled", expected_status=receipt["status"],
    )


def import_runtime_root(project_root: Path, user_workspace_key: str, workspace_key: str) -> Path:
    user_key = str(user_workspace_key or "").strip().lower()
    scope_key = str(workspace_key or "").strip().lower()
    if not WORKSPACE_KEY_PATTERN.fullmatch(user_key):
        raise ImportRuntimeError("用户工作区键格式错误")
    if not WORKSPACE_KEY_PATTERN.fullmatch(scope_key):
        raise ImportRuntimeError("沙盒工作区键格式错误")
    project = Path(os.path.abspath(project_root))
    base = project / WORKSPACES_DIRECTORY_NAME / ".import-runtime"
    target = base / user_key / scope_key
    _assert_link_free_ancestor_chain(base)
    preexisting_identities: dict[Path, tuple[int, int]] = {}
    for candidate in lexical_ancestor_chain(base):
        metadata = _path_lstat(candidate)
        if metadata is None:
            continue
        if stat_metadata_is_link_like(metadata) or not stat.S_ISDIR(metadata.st_mode):
            raise ImportRuntimeConflict("导入暂存路径包含不安全链接或特殊文件")
        preexisting_identities[candidate] = _metadata_identity(metadata, "导入暂存目录")
    current = project
    for part in (WORKSPACES_DIRECTORY_NAME, ".import-runtime", user_key, scope_key):
        current = current / part
        metadata = _path_lstat(current)
        if metadata is None:
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                pass
            metadata = _path_lstat(current)
        if (
            metadata is None
            or stat_metadata_is_link_like(metadata)
            or not stat.S_ISDIR(metadata.st_mode)
        ):
            raise ImportRuntimeConflict("导入暂存路径包含不安全链接或特殊文件")
    _assert_link_free_ancestor_chain(target)
    identities: dict[Path, tuple[int, int]] = {}
    for candidate in lexical_ancestor_chain(target):
        metadata = _path_lstat(candidate)
        if (
            metadata is None
            or stat_metadata_is_link_like(metadata)
            or not stat.S_ISDIR(metadata.st_mode)
        ):
            raise ImportRuntimeConflict("导入暂存路径包含不安全链接或特殊文件")
        identity = _metadata_identity(metadata, "导入暂存目录")
        if candidate in preexisting_identities and identity != preexisting_identities[candidate]:
            raise ImportRuntimeConflict("导入暂存路径在创建期间发生变化")
        identities[candidate] = identity
    resolved_base = base.resolve(strict=True)
    resolved_target = target.resolve(strict=True)
    if resolved_target.parent.parent != resolved_base:
        raise ImportRuntimeError("导入暂存路径越界")
    for candidate, identity in identities.items():
        metadata = _path_lstat(candidate)
        if (
            metadata is None
            or stat_metadata_is_link_like(metadata)
            or not stat.S_ISDIR(metadata.st_mode)
            or _metadata_identity(metadata, "导入暂存目录") != identity
        ):
            raise ImportRuntimeConflict("导入暂存路径在创建期间发生变化")
    return target


def _path_is_link_like(path: Path) -> bool:
    metadata = _path_lstat(path)
    if metadata is None:
        return False
    if stat_metadata_is_link_like(metadata):
        return True
    try:
        is_junction = getattr(path, "is_junction", None)
        return bool(callable(is_junction) and is_junction())
    except OSError as error:
        raise ImportRuntimeConflict("无法安全验证导入暂存路径") from error


def _path_lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ImportRuntimeConflict(f"无法安全验证导入暂存路径：{path}") from error


def _metadata_identity(metadata: os.stat_result, label: str) -> tuple[int, int]:
    identity = (int(metadata.st_dev), int(metadata.st_ino))
    if identity[1] == 0:
        raise ImportRuntimeConflict(f"{label}缺少可验证文件身份")
    return identity


def _assert_link_free_ancestor_chain(path: Path) -> None:
    if any(_path_is_link_like(candidate) for candidate in lexical_ancestor_chain(path)):
        raise ImportRuntimeConflict("导入暂存路径包含不安全链接")


def _trusted_import_runtime_directory(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> TrustedDirectory:
    project = Path(os.path.abspath(project_root))
    root = import_runtime_root(project, user_workspace_key, workspace_key)
    metadata = _path_lstat(root)
    if (
        metadata is None
        or stat_metadata_is_link_like(metadata)
        or not stat.S_ISDIR(metadata.st_mode)
    ):
        raise ImportRuntimeConflict("导入暂存目录不存在或不安全")
    try:
        return TrustedDirectory(
            root,
            expected_identity=_metadata_identity(metadata, "导入暂存目录"),
            trusted_anchor=project,
        )
    except (OSError, TrustedPathError) as error:
        raise ImportRuntimeConflict("导入暂存目录无法安全锁定") from error


def _upload_filename(upload_token: Any, suffix: Any) -> str | None:
    name = f"{_normalize_token(upload_token)}{str(suffix or '').lower()}"
    return name if IMPORT_UPLOAD_FILE_PATTERN.fullmatch(name) else None


def _scoped_upload_filename(
    directory: TrustedDirectory,
    upload_token: Any,
    suffix: Any,
    stored_path: Any,
) -> str | None:
    name = _upload_filename(upload_token, suffix)
    raw_path = str(stored_path or "")
    if name is None or "\x00" in raw_path:
        return None
    path = Path(os.path.abspath(raw_path))
    if path.name != name:
        return None
    parent_metadata = _path_lstat(path.parent)
    if (
        parent_metadata is None
        or stat_metadata_is_link_like(parent_metadata)
        or not stat.S_ISDIR(parent_metadata.st_mode)
        or _metadata_identity(parent_metadata, "上传暂存目录") != directory.identity
    ):
        return None
    return name


def _safe_folder_copy_component(value: Any, label: str) -> str:
    component = str(value or "")
    if (
        not component
        or component in {".", ".."}
        or component != component.strip()
        or component.endswith((".", " "))
        or len(component) > 160
        or any(ord(character) < 32 or character in '<>:"|?*\\/' for character in component)
        or component.split(".", 1)[0].casefold() in WINDOWS_RESERVED_PATH_NAMES
    ):
        raise ImportRuntimeError(f"{label}包含不安全的路径名称")
    return component


def safe_folder_copy_relative_path(value: Any, root_name: str) -> str:
    raw = str(value or "").replace("\\", "/")
    if not raw or len(raw) > 800:
        raise ImportRuntimeError("文件夹副本相对路径格式错误")
    candidate = PurePosixPath(raw)
    if candidate.is_absolute():
        raise ImportRuntimeError("文件夹副本相对路径越界")
    parts = tuple(_safe_folder_copy_component(part, "文件夹副本路径") for part in candidate.parts)
    if not parts or parts[0] != root_name:
        raise ImportRuntimeError("文件夹副本路径必须位于所选根文件夹内")
    return "/".join(parts)


def _validated_folder_copy_directory(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str | None,
    *,
    create: bool,
) -> tuple[Path, str, str]:
    project = Path(project_root).resolve(strict=True)
    user_key = str(user_workspace_key or "").strip().lower()
    if not WORKSPACE_KEY_PATTERN.fullmatch(user_key):
        raise ImportRuntimeError("用户工作区键格式错误")
    scope_key = str(workspace_key or "").strip().lower()
    if workspace_key is not None and not WORKSPACE_KEY_PATTERN.fullmatch(scope_key):
        raise ImportRuntimeError("沙盒工作区键格式错误")
    current = project
    parts = ["archives", "import-folder-copies", user_key]
    if workspace_key is not None:
        parts.append(scope_key)
    for part in parts:
        current = current / part
        if current.exists():
            if _path_is_link_like(current) or not current.is_dir():
                raise ImportRuntimeConflict("文件夹副本目录包含不安全链接或特殊文件")
        elif create:
            current.mkdir()
        if current.exists() and _path_is_link_like(current):
            raise ImportRuntimeConflict("文件夹副本目录包含不安全链接")
    expected = project.joinpath(*parts)
    if current.resolve() != expected.resolve():
        raise ImportRuntimeError("文件夹副本路径越界")
    return current, user_key, scope_key


def import_folder_copy_user_directory(
    project_root: Path,
    user_workspace_key: str,
    *,
    create: bool = False,
) -> Path:
    directory, _, _ = _validated_folder_copy_directory(
        project_root,
        user_workspace_key,
        None,
        create=create,
    )
    return directory


def import_folder_copy_workspace_directory(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    create: bool = False,
) -> Path:
    directory, _, _ = _validated_folder_copy_directory(
        project_root,
        user_workspace_key,
        workspace_key,
        create=create,
    )
    return directory


def _validated_folder_copy_scope(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> tuple[Path, str, str]:
    return _validated_folder_copy_directory(
        project_root,
        user_workspace_key,
        workspace_key,
        create=True,
    )


@contextmanager
def import_folder_copy_lifecycle(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
):
    """Serialize quota, manifest, snapshot, and purge changes in canonical order."""

    with workspace_dangerous_operation_lifecycle(
        project_root,
        user_workspace_key,
        workspace_key,
    ):
        yield


def _folder_copy_payload_bytes(session_root: Path, *, cached_bytes: int | None = None) -> int:
    files_root = session_root / "files"
    if not files_root.exists():
        return 0
    if _path_is_link_like(files_root) or not files_root.is_dir():
        raise ImportRuntimeConflict("文件夹副本内容目录不安全")
    if cached_bytes is not None:
        return cached_bytes
    total = 0
    pending = [files_root]
    while pending:
        directory = pending.pop()
        for candidate in directory.iterdir():
            if _path_is_link_like(candidate):
                raise ImportRuntimeConflict("文件夹副本目录包含不安全链接")
            if candidate.is_dir():
                pending.append(candidate)
            elif candidate.is_file():
                total += int(candidate.stat().st_size)
            else:
                raise ImportRuntimeConflict("文件夹副本目录包含特殊文件")
    return total


def _folder_copy_user_usage(scope_root: Path) -> int:
    user_root = scope_root.parent
    total = 0
    reservations = 0
    payload_sizes: dict[str, int] = {}
    pending: list[tuple[Path, str | None]] = [(user_root, None)]
    while pending:
        directory, payload_session = pending.pop()
        if _path_is_link_like(directory):
            raise ImportRuntimeConflict("文件夹副本目录包含不安全链接")
        for candidate in directory.iterdir():
            if _path_is_link_like(candidate):
                raise ImportRuntimeConflict("文件夹副本目录包含不安全链接")
            if candidate.is_dir():
                child_payload = payload_session
                if (
                    candidate.name == "files"
                    and candidate.parent.parent.parent == user_root
                    and IMPORT_FOLDER_COPY_KEY_PATTERN.fullmatch(candidate.parent.name)
                ):
                    # Match the exact name from enumeration. On Windows, a
                    # differently cased alias may resolve to another directory.
                    child_payload = str(candidate.parent)
                    payload_sizes[child_payload] = 0
                pending.append((candidate, child_payload))
            elif candidate.is_file():
                size = int(candidate.stat().st_size)
                total += size
                if payload_session is not None:
                    payload_sizes[payload_session] += size
            else:
                raise ImportRuntimeConflict("文件夹副本目录包含特殊文件")
    for workspace_root in user_root.iterdir():
        if _path_is_link_like(workspace_root):
            raise ImportRuntimeConflict("文件夹副本目录包含不安全链接")
        if not workspace_root.is_dir():
            continue
        for session_root in workspace_root.iterdir():
            if not session_root.is_dir() or not IMPORT_FOLDER_COPY_KEY_PATTERN.fullmatch(session_root.name):
                continue
            manifest_path = _folder_copy_manifest_path(session_root)
            if not manifest_path.is_file() or _path_is_link_like(manifest_path):
                raise ImportRuntimeConflict("文件夹副本清单损坏")
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                expected_bytes = int(manifest.get("expectedBytes") or 0)
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
                raise ImportRuntimeConflict("文件夹副本清单损坏") from error
            if manifest.get("schema") != IMPORT_FOLDER_COPY_SCHEMA or expected_bytes < 0:
                raise ImportRuntimeConflict("文件夹副本清单格式错误")
            payload_bytes = _folder_copy_payload_bytes(
                session_root, cached_bytes=payload_sizes.get(str(session_root)),
            )
            reservations += max(0, expected_bytes - payload_bytes)
    return total + reservations


def _remove_folder_copy_session(session_root: Path) -> None:
    if _path_is_link_like(session_root) or not session_root.is_dir():
        raise ImportRuntimeConflict("文件夹副本任务目录不安全")
    tombstone = session_root.with_name(f".{session_root.name}.canceling-{uuid.uuid4().hex[:8]}")
    session_root.replace(tombstone)
    try:
        shutil.rmtree(tombstone)
    except BaseException:
        if tombstone.exists() and not session_root.exists():
            tombstone.replace(session_root)
        raise


def _cleanup_expired_folder_copy_sessions(
    project_root: Path,
    user_workspace_key: str,
) -> int:
    user_root = import_folder_copy_user_directory(project_root, user_workspace_key, create=True)
    removed = 0
    for workspace_root in list(user_root.iterdir()):
        if _path_is_link_like(workspace_root) or not workspace_root.is_dir():
            raise ImportRuntimeConflict("文件夹副本目录包含不安全链接或特殊文件")
        for session_root in list(workspace_root.iterdir()):
            if not session_root.is_dir() or not IMPORT_FOLDER_COPY_KEY_PATTERN.fullmatch(session_root.name):
                continue
            manifest_path = _folder_copy_manifest_path(session_root)
            if not manifest_path.is_file() or _path_is_link_like(manifest_path):
                raise ImportRuntimeConflict("文件夹副本清单损坏")
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                raise ImportRuntimeConflict("文件夹副本清单损坏") from error
            if (
                manifest.get("schema") == IMPORT_FOLDER_COPY_SCHEMA
                and str(manifest.get("status") or "") == "copying"
                and import_record_is_expired(manifest)
            ):
                _remove_folder_copy_session(session_root)
                removed += 1
    return removed


def _folder_copy_manifest_path(session_root: Path) -> Path:
    return session_root / "folder-copy.json"


def _read_folder_copy_manifest(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    copy_key: str,
) -> tuple[Path, dict[str, Any]]:
    scope_root, user_key, scope_key = _validated_folder_copy_scope(
        project_root,
        user_workspace_key,
        workspace_key,
    )
    normalized_key = str(copy_key or "").strip().lower()
    if not IMPORT_FOLDER_COPY_KEY_PATTERN.fullmatch(normalized_key):
        raise ImportRuntimeError("文件夹副本键格式错误")
    session_root = scope_root / normalized_key
    if not session_root.is_dir() or _path_is_link_like(session_root):
        raise ImportRuntimeNotFound("未找到文件夹副本任务")
    manifest_path = _folder_copy_manifest_path(session_root)
    if not manifest_path.is_file() or _path_is_link_like(manifest_path):
        raise ImportRuntimeNotFound("未找到文件夹副本任务")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ImportRuntimeConflict("文件夹副本清单损坏") from error
    if not isinstance(manifest, dict) or manifest.get("schema") != IMPORT_FOLDER_COPY_SCHEMA:
        raise ImportRuntimeConflict("文件夹副本清单格式错误")
    if (
        str(manifest.get("copyKey") or "") != normalized_key
        or str(manifest.get("userWorkspaceKey") or "") != user_key
        or str(manifest.get("workspaceKey") or "") != scope_key
    ):
        raise ImportRuntimeNotFound("未找到文件夹副本任务")
    return session_root, manifest


def _write_folder_copy_manifest(session_root: Path, manifest: Mapping[str, Any]) -> None:
    temporary = session_root / f".folder-copy-{uuid.uuid4().hex}.json"
    target = _folder_copy_manifest_path(session_root)
    try:
        temporary.write_text(compact_sorted_json(dict(manifest)), encoding="utf-8")
        temporary.replace(target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _public_folder_copy_receipt(project_root: Path, session_root: Path, manifest: Mapping[str, Any]) -> dict[str, Any]:
    files = list(manifest.get("files") or [])
    project = Path(project_root).resolve(strict=True)
    copy_root = session_root / "files" / str(manifest.get("rootName") or "")
    return {
        "schema": IMPORT_FOLDER_COPY_SCHEMA,
        "copyKey": str(manifest.get("copyKey") or ""),
        "rootName": str(manifest.get("rootName") or ""),
        "status": str(manifest.get("status") or "copying"),
        "expectedFiles": int(manifest.get("expectedFiles") or 0),
        "expectedBytes": int(manifest.get("expectedBytes") or 0),
        "copiedFiles": len(files),
        "copiedBytes": sum(int(item.get("sizeBytes") or 0) for item in files if isinstance(item, Mapping)),
        "projectPath": copy_root.relative_to(project).as_posix(),
        "manifestPath": _folder_copy_manifest_path(session_root).relative_to(project).as_posix(),
        "createdAt": str(manifest.get("createdAt") or ""),
        "updatedAt": str(manifest.get("updatedAt") or ""),
        "expiresAt": str(manifest.get("expiresAt") or ""),
    }


def _create_import_folder_copy_locked(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    root_name: str,
    expected_files: int,
    expected_bytes: int,
    request_key: str,
    actor: str = "local-owner",
    role: str = "owner",
    source: str = "frontend",
    user_quota_bytes: int = 8 * 1024 * 1024 * 1024,
) -> dict[str, Any]:
    safe_root_name = _safe_folder_copy_component(root_name, "根文件夹名称")
    file_count = int(expected_files)
    byte_count = int(expected_bytes)
    if file_count <= 0 or file_count > IMPORT_FOLDER_COPY_MAX_FILES:
        raise ImportRuntimeError(f"文件夹副本文件数必须在 1 到 {IMPORT_FOLDER_COPY_MAX_FILES} 之间")
    if byte_count < 0 or byte_count > max(1, int(user_quota_bytes)):
        raise ImportRuntimeQuotaExceeded("文件夹副本超过项目存储配额", {
            "incomingBytes": byte_count,
            "quotaBytes": int(user_quota_bytes),
        })
    stable_request_key = str(request_key or "").strip()
    if not stable_request_key or len(stable_request_key) > 200:
        raise ImportRuntimeError("文件夹副本请求必须提供不超过 200 个字符的 requestKey")
    scope_root, user_key, scope_key = _validated_folder_copy_scope(
        project_root,
        user_workspace_key,
        workspace_key,
    )
    _cleanup_expired_folder_copy_sessions(project_root, user_key)
    copy_key = f"foldercopy_{hashlib.sha256(f'{user_key}\0{scope_key}\0{stable_request_key}'.encode('utf-8')).hexdigest()[:32]}"
    session_root = scope_root / copy_key
    if session_root.exists():
        existing_root, existing = _read_folder_copy_manifest(
            project_root,
            user_key,
            scope_key,
            copy_key,
        )
        expected_intent = (safe_root_name, file_count, byte_count, stable_request_key)
        actual_intent = (
            str(existing.get("rootName") or ""),
            int(existing.get("expectedFiles") or 0),
            int(existing.get("expectedBytes") or 0),
            str(existing.get("requestKey") or ""),
        )
        if actual_intent != expected_intent:
            raise ImportRuntimeConflict("requestKey 已用于另一个文件夹副本")
        return _public_folder_copy_receipt(project_root, existing_root, existing)
    used_bytes = _folder_copy_user_usage(scope_root)
    if used_bytes + byte_count > max(1, int(user_quota_bytes)):
        raise ImportRuntimeQuotaExceeded("项目内文件夹副本空间不足", {
            "userBytes": used_bytes,
            "incomingBytes": byte_count,
            "quotaBytes": int(user_quota_bytes),
        })
    timestamp = now_text()
    manifest = {
        "schema": IMPORT_FOLDER_COPY_SCHEMA,
        "copyKey": copy_key,
        "userWorkspaceKey": user_key,
        "workspaceKey": scope_key,
        "requestKey": stable_request_key,
        "rootName": safe_root_name,
        "status": "copying",
        "expectedFiles": file_count,
        "expectedBytes": byte_count,
        "files": [],
        "actor": str(actor or "local-owner"),
        "role": str(role or "owner"),
        "source": str(source or "frontend"),
        "createdAt": timestamp,
        "updatedAt": timestamp,
        "expiresAt": future_text(IMPORT_FOLDER_COPY_TTL_SECONDS),
    }
    # Prepare outside the canonical key so interrupted creation cannot leave
    # a visible copy without its manifest.
    pending_root = scope_root / f".creating-{uuid.uuid4().hex}"
    pending_root.mkdir()
    try:
        (pending_root / "files" / safe_root_name).mkdir(parents=True)
        _write_folder_copy_manifest(pending_root, manifest)
        if _path_lstat(session_root) is not None:
            raise ImportRuntimeConflict("文件夹副本目标已存在")
        pending_root.rename(session_root)
    except BaseException as error:
        try:
            _remove_folder_copy_session(pending_root)
        except Exception as cleanup_error:
            error.add_note(f"未发布的文件夹副本准备目录清理失败：{cleanup_error}")
        raise
    return _public_folder_copy_receipt(project_root, session_root, manifest)


def create_import_folder_copy(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    root_name: str,
    expected_files: int,
    expected_bytes: int,
    request_key: str,
    actor: str = "local-owner",
    role: str = "owner",
    source: str = "frontend",
    user_quota_bytes: int = 8 * 1024 * 1024 * 1024,
) -> dict[str, Any]:
    with import_folder_copy_lifecycle(project_root, user_workspace_key, workspace_key):
        return _create_import_folder_copy_locked(
            project_root,
            user_workspace_key,
            workspace_key,
            root_name=root_name,
            expected_files=expected_files,
            expected_bytes=expected_bytes,
            request_key=request_key,
            actor=actor,
            role=role,
            source=source,
            user_quota_bytes=user_quota_bytes,
        )


def _copy_import_folder_stream(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    copy_key: str,
    relative_path: str,
    stream: BinaryIO,
    content_length: int,
    *,
    source_kind: str,
    source_reference: str = "",
    expected_sha256: str = "",
    max_body_bytes: int = 512 * 1024 * 1024,
) -> dict[str, Any]:
    session_root, manifest = _read_folder_copy_manifest(
        project_root,
        user_workspace_key,
        workspace_key,
        copy_key,
    )
    root_name = str(manifest.get("rootName") or "")
    safe_relative_path = safe_folder_copy_relative_path(relative_path, root_name)
    byte_count = int(content_length)
    if byte_count < 0 or byte_count > max(1, int(max_body_bytes)):
        raise ImportRuntimeQuotaExceeded("文件夹副本中的单个文件超过限制", {
            "incomingBytes": byte_count,
            "quotaBytes": int(max_body_bytes),
        })
    existing_files = [dict(item) for item in manifest.get("files") or [] if isinstance(item, Mapping)]
    existing_entry = next((item for item in existing_files if str(item.get("relativePath") or "").casefold() == safe_relative_path.casefold()), None)
    if str(manifest.get("status") or "") == "ready" and existing_entry is None:
        raise ImportRuntimeConflict("文件夹副本已封存，不能继续添加文件")
    copied_bytes = sum(int(item.get("sizeBytes") or 0) for item in existing_files)
    if existing_entry is None and copied_bytes + byte_count > int(manifest.get("expectedBytes") or 0):
        raise ImportRuntimeConflict("文件夹副本接收的文件大小超过确认值")
    target = session_root / "files" / Path(*PurePosixPath(safe_relative_path).parts)
    current = session_root / "files"
    for part in PurePosixPath(safe_relative_path).parts[:-1]:
        current = current / part
        if current.exists() and _path_is_link_like(current):
            raise ImportRuntimeConflict("文件夹副本目录包含不安全链接")
        current.mkdir(exist_ok=True)
    if _path_is_link_like(target):
        raise ImportRuntimeConflict("文件夹副本目标包含不安全链接")
    temporary = target.parent / f".{target.name}.{uuid.uuid4().hex}.copying"
    uncommitted_path = temporary
    digest = hashlib.sha256()
    received = 0
    try:
        with temporary.open("xb") as handle:
            remaining = byte_count
            while remaining:
                chunk = stream.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise ImportRuntimeError("文件夹副本上传连接提前结束")
                handle.write(chunk)
                digest.update(chunk)
                received += len(chunk)
                remaining -= len(chunk)
        sha256 = digest.hexdigest()
        if expected_sha256 and sha256 != expected_sha256:
            raise ImportRuntimeConflict("文件夹副本文件摘要与导入上传不一致")
        if existing_entry is not None:
            if int(existing_entry.get("sizeBytes") or 0) != received or str(existing_entry.get("sha256") or "") != sha256:
                raise ImportRuntimeConflict("文件夹副本相对路径已用于不同文件")
            temporary.unlink(missing_ok=True)
            return _public_folder_copy_receipt(project_root, session_root, manifest)
        if target.exists():
            raise ImportRuntimeConflict("文件夹副本目标已存在但不在可信清单中")
        temporary.replace(target)
        uncommitted_path = target
        existing_files.append({
            "relativePath": safe_relative_path,
            "sizeBytes": received,
            "sha256": sha256,
            "source": source_kind,
            **({"sourceUploadToken": source_reference} if source_reference else {}),
        })
        manifest["files"] = sorted(existing_files, key=lambda item: str(item["relativePath"]).casefold())
        manifest["updatedAt"] = now_text()
        _write_folder_copy_manifest(session_root, manifest)
    except BaseException:
        uncommitted_path.unlink(missing_ok=True)
        raise
    return _public_folder_copy_receipt(project_root, session_root, manifest)


def _copy_import_folder_file_from_upload_locked(
    connection: sqlite3.Connection,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    copy_key: str,
    upload_token: str,
    relative_path: str,
    *,
    max_body_bytes: int = 512 * 1024 * 1024,
) -> dict[str, Any]:
    upload = get_upload(
        connection,
        upload_token,
        user_workspace_key,
        workspace_key,
        require_file=False,
        allow_expired=True,
        project_root=project_root,
    )
    session_root, manifest = _read_folder_copy_manifest(
        project_root,
        user_workspace_key,
        workspace_key,
        copy_key,
    )
    safe_relative_path = safe_folder_copy_relative_path(relative_path, str(manifest.get("rootName") or ""))
    existing_entry = next((
        item for item in manifest.get("files") or []
        if isinstance(item, Mapping)
        and str(item.get("relativePath") or "").casefold() == safe_relative_path.casefold()
    ), None)
    if existing_entry is not None:
        if (
            str(existing_entry.get("sourceUploadToken") or "") != str(upload["uploadToken"])
            or int(existing_entry.get("sizeBytes") or 0) != int(upload["sizeBytes"])
            or str(existing_entry.get("sha256") or "") != str(upload["sha256"])
        ):
            raise ImportRuntimeConflict("文件夹副本相对路径已用于不同的导入上传")
        return _public_folder_copy_receipt(project_root, session_root, manifest)
    upload = get_upload(
        connection,
        upload_token,
        user_workspace_key,
        workspace_key,
        project_root=project_root,
    )
    with Path(str(upload["path"])).open("rb") as stream:
        return _copy_import_folder_stream(
            project_root,
            user_workspace_key,
            workspace_key,
            copy_key,
            relative_path,
            stream,
            int(upload["sizeBytes"]),
            source_kind="import-upload",
            source_reference=str(upload["uploadToken"]),
            expected_sha256=str(upload["sha256"]),
            max_body_bytes=max_body_bytes,
        )


def copy_import_folder_file_from_upload(
    connection: sqlite3.Connection,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    copy_key: str,
    upload_token: str,
    relative_path: str,
    *,
    max_body_bytes: int = 512 * 1024 * 1024,
) -> dict[str, Any]:
    with import_folder_copy_lifecycle(project_root, user_workspace_key, workspace_key):
        return _copy_import_folder_file_from_upload_locked(
            connection,
            project_root,
            user_workspace_key,
            workspace_key,
            copy_key,
            upload_token,
            relative_path,
            max_body_bytes=max_body_bytes,
        )


def _copy_import_folder_file_stream_locked(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    copy_key: str,
    relative_path: str,
    stream: BinaryIO,
    content_length: int,
    *,
    max_body_bytes: int = 512 * 1024 * 1024,
) -> dict[str, Any]:
    return _copy_import_folder_stream(
        project_root,
        user_workspace_key,
        workspace_key,
        copy_key,
        relative_path,
        stream,
        content_length,
        source_kind="folder-copy-only",
        max_body_bytes=max_body_bytes,
    )


def copy_import_folder_file_stream(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    copy_key: str,
    relative_path: str,
    stream: BinaryIO,
    content_length: int,
    *,
    max_body_bytes: int = 512 * 1024 * 1024,
) -> dict[str, Any]:
    with import_folder_copy_lifecycle(project_root, user_workspace_key, workspace_key):
        return _copy_import_folder_file_stream_locked(
            project_root,
            user_workspace_key,
            workspace_key,
            copy_key,
            relative_path,
            stream,
            content_length,
            max_body_bytes=max_body_bytes,
        )


def _complete_import_folder_copy_locked(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    copy_key: str,
) -> dict[str, Any]:
    session_root, manifest = _read_folder_copy_manifest(
        project_root,
        user_workspace_key,
        workspace_key,
        copy_key,
    )
    files = [dict(item) for item in manifest.get("files") or [] if isinstance(item, Mapping)]
    copied_bytes = sum(int(item.get("sizeBytes") or 0) for item in files)
    if len(files) != int(manifest.get("expectedFiles") or 0) or copied_bytes != int(manifest.get("expectedBytes") or 0):
        raise ImportRuntimeConflict("文件夹副本尚未接收完整", {
            "expectedFiles": int(manifest.get("expectedFiles") or 0),
            "copiedFiles": len(files),
            "expectedBytes": int(manifest.get("expectedBytes") or 0),
            "copiedBytes": copied_bytes,
        })
    for item in files:
        relative_path = safe_folder_copy_relative_path(item.get("relativePath"), str(manifest.get("rootName") or ""))
        target = session_root / "files" / Path(*PurePosixPath(relative_path).parts)
        if not target.is_file() or _path_is_link_like(target) or int(target.stat().st_size) != int(item.get("sizeBytes") or 0):
            raise ImportRuntimeConflict("文件夹副本文件缺失或已变化", {"relativePath": relative_path})
    manifest["status"] = "ready"
    manifest["updatedAt"] = now_text()
    _write_folder_copy_manifest(session_root, manifest)
    return _public_folder_copy_receipt(project_root, session_root, manifest)


def complete_import_folder_copy(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    copy_key: str,
) -> dict[str, Any]:
    with import_folder_copy_lifecycle(project_root, user_workspace_key, workspace_key):
        return _complete_import_folder_copy_locked(
            project_root,
            user_workspace_key,
            workspace_key,
            copy_key,
        )


def cancel_import_folder_copy(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    copy_key: str,
) -> dict[str, Any]:
    normalized_key = str(copy_key or "").strip().lower()
    if not IMPORT_FOLDER_COPY_KEY_PATTERN.fullmatch(normalized_key):
        raise ImportRuntimeError("文件夹副本键格式错误")
    with import_folder_copy_lifecycle(project_root, user_workspace_key, workspace_key):
        try:
            session_root, manifest = _read_folder_copy_manifest(
                project_root,
                user_workspace_key,
                workspace_key,
                normalized_key,
            )
        except ImportRuntimeNotFound:
            return {
                "schema": IMPORT_FOLDER_COPY_SCHEMA,
                "copyKey": normalized_key,
                "status": "canceled",
                "cleanupAccepted": True,
                "deleted": False,
            }
        if str(manifest.get("status") or "") == "ready":
            return {
                **_public_folder_copy_receipt(project_root, session_root, manifest),
                "cleanupAccepted": False,
                "deleted": False,
            }
        receipt = {
            **_public_folder_copy_receipt(project_root, session_root, manifest),
            "status": "canceled",
            "cleanupAccepted": True,
            "deleted": True,
        }
        _remove_folder_copy_session(session_root)
        return receipt


def _upload_disk_usage(scope_root: Path) -> tuple[int, int]:
    user_root = scope_root.parent
    scope_bytes = 0
    user_bytes = 0
    for directory in user_root.iterdir():
        if not directory.is_dir() or directory.is_symlink() or bool(
            callable(getattr(directory, "is_junction", None)) and directory.is_junction()
        ):
            if directory.is_symlink() or bool(callable(getattr(directory, "is_junction", None)) and directory.is_junction()):
                raise ImportRuntimeConflict("导入暂存目录包含不安全链接")
            continue
        for candidate in directory.iterdir():
            if candidate.is_symlink() or bool(
                callable(getattr(candidate, "is_junction", None)) and candidate.is_junction()
            ):
                raise ImportRuntimeConflict("导入暂存目录包含不安全链接")
            if not candidate.is_file():
                continue
            size = int(candidate.stat().st_size)
            user_bytes += size
            if directory.resolve() == scope_root.resolve():
                scope_bytes += size
    return scope_bytes, user_bytes


def _find_upload_for_request(
    connection: sqlite3.Connection, user_workspace_key: str, workspace_key: str, request_key: str,
) -> WorkspaceRow | None:
    return connection.execute(
        f'SELECT * FROM {quote_identifier(IMPORT_UPLOAD_TABLE)} '
        f'WHERE {_IMPORT_SCOPE_WHERE} AND "上传请求键" = ?',
        (user_workspace_key, workspace_key, request_key),
    ).fetchone()


def _replay_upload_receipt(row: WorkspaceRow, filename: str, digest: str) -> dict[str, Any]:
    prior = _upload_from_row(row)
    if prior["sha256"] != digest or prior["filename"] != filename:
        raise ImportRuntimeConflict("requestKey 已用于不同的上传文件")
    return {key: prior[key] for key in (
        "uploadToken", "filename", "suffix", "sizeBytes", "sha256", "status", "createdAt", "expiresAt"
    )}


def persist_upload_stream(
    connection: sqlite3.Connection,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    filename: str,
    stream: BinaryIO,
    content_length: int,
    *,
    request_key: str,
    max_body_bytes: int,
    scope_quota_bytes: int = 2 * 1024 * 1024 * 1024,
    user_quota_bytes: int = 8 * 1024 * 1024 * 1024,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    safe_name = Path(str(filename or "")).name.strip()
    suffix = Path(safe_name).suffix.lower()
    if not safe_name or suffix not in TABULAR_IMPORT_SUFFIXES:
        raise ImportRuntimeError("请选择 CSV、XLS、XLSX、XLSM 或 XLSB 文件")
    if content_length <= 0:
        raise ImportRuntimeError("上传文件为空")
    if content_length > max(1, int(max_body_bytes)):
        raise ImportRuntimeError(f"上传文件超过限制：最多 {max_body_bytes // 1024 // 1024} MB")
    ensure_import_runtime_tables(connection)
    stable_request_key = str(request_key or "").strip()
    if not stable_request_key:
        raise ImportRuntimeError("上传请求必须提供 requestKey")
    if len(stable_request_key) > 200:
        raise ImportRuntimeError("上传 requestKey 最多 200 个字符")
    existing = _find_upload_for_request(connection, user_workspace_key, workspace_key, stable_request_key)
    if existing is not None:
        digest = hashlib.sha256()
        received = 0
        remaining = int(content_length)
        while remaining:
            chunk = stream.read(min(1024 * 1024, remaining))
            if not chunk:
                raise ImportRuntimeError("上传连接提前结束")
            digest.update(chunk)
            received += len(chunk)
            remaining -= len(chunk)
            if on_progress:
                on_progress(received, content_length)
        return _replay_upload_receipt(existing, safe_name, digest.hexdigest())
    token = f"upload_{uuid.uuid4().hex}"
    root = import_runtime_root(project_root, user_workspace_key, workspace_key)
    root_metadata = _path_lstat(root)
    if root_metadata is None:
        raise ImportRuntimeConflict("导入暂存目录不存在")
    root_identity = _metadata_identity(root_metadata, "导入暂存目录")
    target_name = f"{token}{suffix}"
    target = root / target_name
    digest = hashlib.sha256()
    received = 0
    directory: TrustedDirectory | None = None
    target_descriptor = -1
    try:
        directory = TrustedDirectory(
            root,
            expected_identity=root_identity,
            trusted_anchor=Path(os.path.abspath(project_root)),
        )
        target = directory.path / target_name
        scope_bytes, user_bytes = _upload_disk_usage(directory.path)
        if scope_bytes + content_length > max(1, int(scope_quota_bytes)):
            raise ImportRuntimeQuotaExceeded(
                "当前工作区的导入暂存空间不足，请等待任务完成或清理过期上传",
                {"scopeBytes": scope_bytes, "incomingBytes": content_length, "quotaBytes": int(scope_quota_bytes)},
            )
        if user_bytes + content_length > max(1, int(user_quota_bytes)):
            raise ImportRuntimeQuotaExceeded(
                "当前用户工作区的导入暂存空间不足，请等待任务完成或清理过期上传",
                {"userBytes": user_bytes, "incomingBytes": content_length, "quotaBytes": int(user_quota_bytes)},
            )
        target_descriptor = directory.create_file(target_name)
        remaining = int(content_length)
        while remaining:
            chunk = stream.read(min(1024 * 1024, remaining))
            if not chunk:
                raise ImportRuntimeError("上传连接提前结束")
            offset = 0
            while offset < len(chunk):
                written = os.write(target_descriptor, chunk[offset:])
                if written <= 0:
                    raise ImportRuntimeConflict("无法安全写入上传暂存文件")
                offset += written
            digest.update(chunk)
            received += len(chunk)
            remaining -= len(chunk)
            if on_progress:
                on_progress(received, content_length)
        os.fsync(target_descriptor)
        rechecked_root = import_runtime_root(project_root, user_workspace_key, workspace_key)
        rechecked_root_metadata = _path_lstat(rechecked_root)
        target_metadata = _path_lstat(target)
        descriptor_metadata = os.fstat(target_descriptor)
        if (
            rechecked_root_metadata is None
            or target_metadata is None
            or _metadata_identity(rechecked_root_metadata, "导入暂存目录") != root_identity
            or _regular_file_state(descriptor_metadata, "上传暂存文件")[2] != received
            or _regular_file_state(target_metadata, "上传暂存文件")[:2]
            != _regular_file_state(descriptor_metadata, "上传暂存文件")[:2]
            or not hmac.compare_digest(
                _descriptor_digest(target_descriptor, received, "上传暂存文件"),
                digest.hexdigest(),
            )
        ):
            raise ImportRuntimeConflict("上传暂存文件在持久化期间发生变化")
        timestamp = now_text()
        expires_at = future_text(IMPORT_UPLOAD_TTL_SECONDS)
        existing = _find_upload_for_request(connection, user_workspace_key, workspace_key, stable_request_key)
        if existing is not None:
            directory.discard_file(target_descriptor, target_name)
            target_descriptor = -1
            return _replay_upload_receipt(existing, safe_name, digest.hexdigest())
        connection.execute(
            f"""
            INSERT INTO {quote_identifier(IMPORT_UPLOAD_TABLE)}
            ("上传令牌", "用户工作区键", "沙盒工作区键", "上传请求键", "文件名", "扩展名",
             "文件大小", "文件摘要", "存储路径", "状态", "认领任务键", "暂存表名", "暂存JSON",
             "创建时间", "更新时间", "过期时间")
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ready', '', ?, '{{}}', ?, ?, ?)
            """,
            (
                token,
                user_workspace_key,
                workspace_key,
                stable_request_key,
                safe_name,
                suffix,
                received,
                digest.hexdigest(),
                str(target),
                stage_table_for_upload(token),
                timestamp,
                timestamp,
                expires_at,
            ),
        )
        os.close(target_descriptor)
        target_descriptor = -1
        return {
            "uploadToken": token,
            "filename": safe_name,
            "suffix": suffix,
            "sizeBytes": received,
            "sha256": digest.hexdigest(),
            "status": "ready",
            "createdAt": timestamp,
            "expiresAt": expires_at,
        }
    except BaseException:
        if target_descriptor >= 0 and directory is not None:
            try:
                directory.discard_file(target_descriptor, target_name)
            finally:
                target_descriptor = -1
        raise
    finally:
        if target_descriptor >= 0:
            os.close(target_descriptor)
        if directory is not None:
            directory.close()


def _upload_from_row(row: WorkspaceRow | Mapping[str, Any]) -> dict[str, Any]:
    return {
        "uploadToken": str(row["上传令牌"]),
        "userWorkspaceKey": str(row["用户工作区键"]),
        "workspaceKey": str(row["沙盒工作区键"]),
        "requestKey": str(row["上传请求键"]),
        "filename": str(row["文件名"]),
        "suffix": str(row["扩展名"]),
        "sizeBytes": int(row["文件大小"] or 0),
        "sha256": str(row["文件摘要"]),
        "path": str(row["存储路径"]),
        "status": str(row["状态"]),
        "claimedJobKey": str(row["认领任务键"] or ""),
        "stagingTable": str(row["暂存表名"]),
        "staging": parse_json_object(row["暂存JSON"]),
        "createdAt": str(row["创建时间"]),
        "updatedAt": str(row["更新时间"]),
        "expiresAt": str(row["过期时间"]),
    }


def get_upload(
    connection: sqlite3.Connection,
    upload_token: str,
    user_workspace_key: str,
    workspace_key: str,
    *,
    require_file: bool = True,
    allow_expired: bool = False,
    project_root: Path | None = None,
    ensure_tables: bool = True,
) -> dict[str, Any]:
    if ensure_tables:
        ensure_import_runtime_tables(connection)
    else:
        _require_duckdb_connection(connection, writable=True)
    token = safe_token(upload_token, "上传令牌")
    return _validated_upload_row(
        _read_scoped_runtime_row(connection, IMPORT_UPLOAD_TABLE, "上传令牌", token, user_workspace_key, workspace_key),
        user_workspace_key,
        workspace_key,
        require_file=require_file,
        allow_expired=allow_expired,
        project_root=project_root,
    )


def _read_scoped_runtime_row(
    connection: sqlite3.Connection, table_name: str, key_column: str, key: str,
    user_workspace_key: str, workspace_key: str,
) -> WorkspaceRow | None:
    # Keep the indexed key probe separate from the exact scope filter.
    return connection.execute(
        f'SELECT * FROM (SELECT * FROM {quote_identifier(table_name)} '
        f'WHERE {quote_identifier(key_column)} = ? LIMIT 1) AS candidate '
        f'WHERE {_IMPORT_SCOPE_WHERE}',
        (key, user_workspace_key, workspace_key),
    ).fetchone()


def _runtime_key_candidates_sql(table_name: str, key_column: str) -> str:
    key = quote_identifier(key_column)
    return (
        f'SELECT {key}, "用户工作区键", "沙盒工作区键" FROM {quote_identifier(table_name)} '
        f'WHERE {key} = ? LIMIT 2'
    )


def _unique_scoped_runtime_key_sql(table_name: str, key_column: str) -> str:
    # Authorize a single indexed key. A legacy collation may match two stored keys.
    return (
        f'WITH candidates AS ({_runtime_key_candidates_sql(table_name, key_column)}) '
        f'SELECT MAX({quote_identifier(key_column)}) FILTER (WHERE {_IMPORT_SCOPE_WHERE}) '
        'FROM candidates HAVING COUNT(*) = 1'
    )


def _validated_upload_row(
    row: WorkspaceRow | Mapping[str, Any] | None,
    user_workspace_key: str,
    workspace_key: str,
    *,
    require_file: bool,
    allow_expired: bool,
    project_root: Path | None,
) -> dict[str, Any]:
    if row is None:
        raise ImportRuntimeNotFound("上传暂存不存在或已过期")
    upload = _upload_from_row(row)
    if not allow_expired and upload["status"] not in IMPORT_REUSABLE_UPLOAD_STATUSES:
        raise ImportRuntimeConflict("上传暂存已不可用", {"status": upload["status"]})
    if not allow_expired and upload["expiresAt"] <= now_text():
        raise ImportRuntimeConflict("上传暂存已过期，请重新选择文件")
    expected_root = import_runtime_root(project_root or Path(__file__).resolve().parent, user_workspace_key, workspace_key)
    _validate_upload_path(Path(upload["path"]), expected_root.resolve(), require_file=require_file)
    return upload


def _validate_upload_path(path: Path, expected_root: Path, *, require_file: bool) -> None:
    try:
        resolved_path = path.resolve(strict=require_file)
    except (OSError, ValueError) as error:
        raise ImportRuntimeConflict("上传暂存文件缺失，请重新选择文件") from error
    is_junction = getattr(path, "is_junction", None)
    if resolved_path.parent != expected_root or path.is_symlink() or bool(callable(is_junction) and is_junction()):
        raise ImportRuntimeConflict("上传暂存文件路径不安全")
    if require_file and not path.is_file():
        raise ImportRuntimeConflict("上传暂存文件缺失，请重新选择文件")


def job_intent_digest(payload: Mapping[str, Any]) -> str:
    intent = {
        "uploadToken": str(payload.get("uploadToken") or ""),
        "execution": str(payload.get("execution") or "direct"),
        "action": str(payload.get("action") or "create"),
        "tableKey": str(payload.get("tableKey") or ""),
        "uniqueFields": [str(item) for item in payload.get("uniqueFields") or []],
        "conflictRule": str(payload.get("conflictRule") or ""),
    }
    batch_key = str(payload.get("batchKey") or "")
    if batch_key:
        intent["batchKey"] = batch_key
    if payload.get("updateBatch"):
        intent["updateBatch"] = payload["updateBatch"]
    return sha256_compact_sorted_json(intent)


def create_import_job(
    connection: sqlite3.Connection,
    *,
    upload_token: str,
    user_workspace_key: str,
    workspace_key: str,
    execution: str,
    action: str,
    table_key: str = "",
    unique_fields: list[str] | None = None,
    conflict_rule: str = "",
    batch_key: str = "",
    update_batch: dict[str, Any] | None = None,
    request_key: str = "",
    operation_key: str = "",
    project_root: Path | None = None,
    actor: str = "local-owner",
    role: str = "owner",
    source: str = "frontend",
) -> tuple[dict[str, Any], bool]:
    ensure_import_runtime_tables(connection)
    normalized_execution = str(execution or "direct").strip()
    normalized_action = str(action or "create").strip()
    if normalized_execution not in IMPORT_EXECUTIONS:
        raise ImportRuntimeError("未知的导入执行方式")
    if normalized_action not in IMPORT_ACTIONS:
        raise ImportRuntimeError("未知的导入动作")
    if normalized_action != "create" and not str(table_key or "").strip():
        raise ImportRuntimeError("请选择目标数据表")
    normalized_fields = [str(item).strip() for item in unique_fields or [] if str(item).strip()]
    if normalized_action == "merge" and not normalized_fields:
        raise ImportRuntimeError("覆盖合并前需要设置唯一键")
    normalized_upload_token = safe_token(upload_token, "上传令牌")
    normalized_batch_key = _normalize_import_batch_key(batch_key) if str(batch_key or "").strip() else ""
    intent = {
        "uploadToken": normalized_upload_token,
        "batchKey": normalized_batch_key,
        "updateBatch": update_batch,
        "execution": normalized_execution,
        "action": normalized_action,
        "tableKey": str(table_key or "").strip(),
        "uniqueFields": normalized_fields,
        "conflictRule": str(conflict_rule or "").strip(),
    }
    intent_digest = job_intent_digest(intent)
    fallback_job_key = f"importjob_{uuid.uuid4().hex}"
    stable_request_key = str(request_key or f"module-import-{fallback_job_key}").strip()
    if not stable_request_key or len(stable_request_key) > 200:
        raise ImportRuntimeError("导入 requestKey 必须为 1-200 个字符")

    def validate_replay(existing: Mapping[str, Any]) -> dict[str, Any]:
        _assert_import_subject(existing, actor, role, source)
        if existing["intentDigest"] != intent_digest:
            raise ImportRuntimeConflict("requestKey 已用于另一项导入任务")
        expected_intent = {
            "uploadToken": normalized_upload_token,
            "batchKey": normalized_batch_key,
            "updateBatch": update_batch,
            "execution": normalized_execution,
            "action": normalized_action,
            "tableKey": intent["tableKey"],
            "uniqueFields": normalized_fields,
            "conflictRule": intent["conflictRule"],
        }
        actual_intent = {
            "uploadToken": existing["uploadToken"],
            "batchKey": existing["batchKey"],
            "updateBatch": existing.get("updateBatch"),
            "execution": existing["execution"],
            "action": existing["action"],
            "tableKey": existing["tableKey"],
            "uniqueFields": list(existing["uniqueFields"]),
            "conflictRule": existing["conflictRule"],
        }
        if existing["userWorkspaceKey"] != user_workspace_key or existing["workspaceKey"] != workspace_key:
            raise ImportRuntimeConflict("requestKey 已用于另一工作区的导入任务")
        if actual_intent != expected_intent:
            raise ImportRuntimeConflict("requestKey 已用于另一项导入任务")
        return dict(existing)

    # A completed job may already have reclaimed its upload file and staging
    # table.  Idempotent replay must therefore resolve and verify the durable
    # job before requiring the transient upload to remain available.
    existing = find_import_job_for_request(connection, stable_request_key, user_workspace_key, workspace_key)
    if existing is not None:
        return validate_replay(existing), False

    # Only a replay miss followed by a refusal before INSERT rules out a
    # durable job. A failure during commit or later polling remains uncertain.
    try:
        assert_first_import_batch_job_allowed(connection, {
            **intent,
            "userWorkspaceKey": user_workspace_key,
            "workspaceKey": workspace_key,
            "actor": actor,
            "role": role,
            "source": source,
        }, activate=True)
        upload = get_upload(
            connection,
            normalized_upload_token,
            user_workspace_key,
            workspace_key,
            project_root=project_root,
            ensure_tables=False,
        )
    except ImportRuntimeError as error:
        if error.http_status < 500:
            error.details.setdefault("committed", False)
        raise
    job_key = fallback_job_key
    timestamp = now_text()
    expires_at = future_text(IMPORT_PREVIEW_TTL_SECONDS if normalized_execution == "preview" else IMPORT_UPLOAD_TTL_SECONDS)
    stage_table = upload["stagingTable"]
    inserted = connection.execute(
        f"""
        INSERT INTO {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)}
        ("任务键", "上传令牌", "用户工作区键", "沙盒工作区键", "请求幂等键", "操作键",
         "执行方式", "导入动作", "目标表键", "唯一键JSON", "冲突规则", "意图摘要",
         "计划摘要", "目标版本", "暂存表名", "首次批次键", "更新批次JSON", "状态", "阶段", "进度", "消息",
         "预演JSON", "结果JSON", "错误JSON", "运行实例键", "操作者", "角色", "来源",
         "创建时间", "更新时间", "过期时间")
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, ?, 'staging', 'staging', 0,
                '等待解析上传文件', '{{}}', '{{}}', '{{}}', ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT ("用户工作区键", "沙盒工作区键", "请求幂等键") DO NOTHING
        RETURNING "任务键"
        """,
        (
            job_key,
            upload["uploadToken"],
            user_workspace_key,
            workspace_key,
            stable_request_key,
            str(operation_key or "").strip(),
            normalized_execution,
            normalized_action,
            intent["tableKey"],
            compact_sorted_json(normalized_fields),
            intent["conflictRule"],
            intent_digest,
            stage_table,
            normalized_batch_key,
            compact_sorted_json(update_batch) if update_batch else "",
            PROCESS_INSTANCE_KEY,
            str(actor or "local-owner"),
            str(role or "owner"),
            str(source or "frontend"),
            timestamp,
            timestamp,
            expires_at,
        ),
    ).fetchone()
    if inserted is not None:
        return get_import_job(
            connection, str(inserted["任务键"]), user_workspace_key, workspace_key, ensure_tables=False,
        ), True

    # Idempotent replay is an expected branch, not an exceptional write.  In
    # particular, DuckDB aborts the active transaction after a constraint
    # error, so exception-driven replay cannot safely query the original job.
    existing = find_import_job_for_request(connection, stable_request_key, user_workspace_key, workspace_key)
    if existing is None:
        raise ImportRuntimeError("导入任务幂等回放未找到原任务")
    return validate_replay(existing), False


def _update_upload_status(
    connection: sqlite3.Connection,
    upload_token: str,
    user_workspace_key: str,
    workspace_key: str,
    status: Literal["staged", "consumed", "expired"],
    *,
    staging: Mapping[str, Any] | None = None,
    timestamp: str | None = None,
    match_stored_token: bool = False,
) -> None:
    assignments = ['"状态" = ?', '"更新时间" = ?']
    values: list[Any] = [status, timestamp or now_text()]
    if staging is not None:
        assignments.append('"暂存JSON" = ?')
        values.append(compact_sorted_json(dict(staging)))
    values.extend((safe_token(upload_token, "上传令牌"), user_workspace_key, workspace_key))
    raw_token_guard = ""
    if match_stored_token:
        raw_token_guard = ' AND "上传令牌" COLLATE "binary" = ?'
        values.append(upload_token)
    updated = connection.execute(
        f'UPDATE {quote_identifier(IMPORT_UPLOAD_TABLE)} SET {", ".join(assignments)} '
        f'WHERE "上传令牌" = ({_unique_scoped_runtime_key_sql(IMPORT_UPLOAD_TABLE, "上传令牌")}){raw_token_guard}',
        values,
    )
    if updated.rowcount == 0:
        raise ImportRuntimeNotFound("上传暂存不存在或已过期")


def update_upload_staging(
    connection: sqlite3.Connection, upload_token: str, user_workspace_key: str, workspace_key: str,
    staging: Mapping[str, Any],
) -> None:
    _update_upload_status(connection, upload_token, user_workspace_key, workspace_key, "staged", staging=staging)


def seal_import_staging(
    connection: sqlite3.Connection,
    upload_token: str,
    user_workspace_key: str,
    workspace_key: str,
    staging_table: str,
    staged: dict[str, Any],
    verified_upload_digest: str,
) -> dict[str, Any]:
    """Persist the ready staging receipt in the caller's transaction."""
    staged["status"] = "ready"
    staged["uploadDigest"] = verified_upload_digest
    staged["stagingDigest"] = calculate_staging_table_digest(connection, staging_table)
    update_upload_staging(connection, upload_token, user_workspace_key, workspace_key, staged)
    return staged


def _import_job_worker_fields(row: sqlite3.Row) -> dict[str, str]:
    return {
        "actor": str(row["操作者"] or "local-owner"),
        "role": str(row["角色"] or "owner"),
        "source": str(row["来源"] or "frontend"),
    }


def import_result_has_pending_postprocess(result: Any) -> bool:
    postprocess = result.get("postprocess") if isinstance(result, dict) else None
    return isinstance(postprocess, dict) and postprocess.get("status") == "pending"


def import_job_needs_worker(job: Mapping[str, Any]) -> bool:
    # Cancellation is durable across process restarts. A detail/cancel request
    # settles an abandoned cancel; recovery must never restart business work.
    if bool(job.get("cancelRequested")):
        return False
    status = str(job.get("status") or "")
    return status in IMPORT_ACTIVE_STATUSES or (
        status == "succeeded" and import_result_has_pending_postprocess(job.get("result"))
    )


def _job_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "schema": IMPORT_RUNTIME_SCHEMA,
        "jobKey": str(row["任务键"]),
        "uploadToken": str(row["上传令牌"]),
        "userWorkspaceKey": str(row["用户工作区键"]),
        "workspaceKey": str(row["沙盒工作区键"]),
        "requestKey": str(row["请求幂等键"]),
        "operationKey": str(row["操作键"] or ""),
        "execution": str(row["执行方式"]),
        "action": str(row["导入动作"]),
        "tableKey": str(row["目标表键"] or ""),
        "uniqueFields": list(json.loads(str(row["唯一键JSON"] or "[]"))),
        "conflictRule": str(row["冲突规则"] or ""),
        "intentDigest": str(row["意图摘要"]),
        "planDigest": str(row["计划摘要"] or ""),
        "targetRevision": str(row["目标版本"] or ""),
        "stagingTable": str(row["暂存表名"]),
        "batchKey": str(row["首次批次键"] or ""),
        **({"updateBatch": json.loads(row["更新批次JSON"])}
           if "更新批次JSON" in row.keys() and row["更新批次JSON"] else {}),
        "status": str(row["状态"]),
        "stage": str(row["阶段"]),
        "progress": int(row["进度"] or 0),
        "message": str(row["消息"] or ""),
        "preview": parse_json_object(row["预演JSON"]),
        "result": parse_json_object(row["结果JSON"]),
        "error": parse_json_object(row["错误JSON"]),
        "workerInstance": str(row["运行实例键"] or ""),
        **_import_job_worker_fields(row),
        "cancelRequested": bool(row["取消请求"]),
        "createdAt": str(row["创建时间"]),
        "updatedAt": str(row["更新时间"]),
        "expiresAt": str(row["过期时间"]),
    }


def get_import_job(
    connection: sqlite3.Connection,
    job_key: str,
    user_workspace_key: str,
    workspace_key: str,
    *,
    ensure_tables: bool = True,
) -> dict[str, Any]:
    if ensure_tables:
        ensure_import_runtime_tables(connection)
    key = safe_token(job_key, "导入任务键")
    row = None
    if ensure_tables or table_exists(connection, IMPORT_EXECUTION_JOB_TABLE):
        row = _read_scoped_runtime_row(
            connection, IMPORT_EXECUTION_JOB_TABLE, "任务键", key, user_workspace_key, workspace_key,
        )
    if row is None:
        raise ImportRuntimeNotFound("未找到导入任务")
    return _job_from_row(row)


def find_import_job_for_request(
    connection: sqlite3.Connection,
    request_key: str,
    user_workspace_key: str,
    workspace_key: str,
    *,
    ensure_tables_on_match: bool = False,
) -> dict[str, Any] | None:
    """Resolve a scoped request through the existing durable job-key lookup."""
    row = connection.execute(
        f'SELECT "任务键" FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        f'WHERE {_IMPORT_SCOPE_WHERE} AND "请求幂等键" = ?',
        (user_workspace_key, workspace_key, request_key),
    ).fetchone()
    if row is None:
        return None
    return get_import_job(
        connection, str(row[0]), user_workspace_key, workspace_key,
        ensure_tables=ensure_tables_on_match,
    )


def read_cli_import_progress(
    connection: WorkspaceDatabaseConnection,
    user_workspace_key: str,
    workspace_key: str,
    *,
    job_key: str | None = None,
    request_key: str | None = None,
) -> dict[str, Any]:
    """Read an existing CLI job without creating tables, waking a worker or exposing the plan."""
    if (job_key is None) == (request_key is None) or not str(job_key or request_key or "").strip():
        raise ImportRuntimeError("请指定一个非空的持久任务键或原始导入请求键")
    if not table_exists(connection, IMPORT_EXECUTION_JOB_TABLE):
        raise ImportRuntimeNotFound("未找到导入任务")
    if job_key is not None:
        job = get_import_job(connection, job_key.strip(), user_workspace_key, workspace_key, ensure_tables=False)
    else:
        job = find_import_job_for_request(connection, str(request_key).strip(), user_workspace_key, workspace_key)
    if (
        not job or not _same_import_subject(job, "local-owner", "owner", "cli")
        or (request_key is not None and job["requestKey"] != request_key.strip())
        or (job_key is not None and job["jobKey"] != job_key.strip())
    ):
        raise ImportRuntimeNotFound("未找到导入任务")
    status = job["status"]
    result = job["result"]
    if status in IMPORT_ACTIVE_STATUSES:
        next_step = "wait"
    elif status == "preview-ready":
        next_step = "preview-again" if import_job_preview_is_expired(job) or blocked_shop_check(job["preview"]) else "review-preview"
    elif status == "succeeded" and result.get("committed") is True:
        next_step = "inspect-result"
    else:
        next_step = {"failed": "inspect-error", "preview-stale": "preview-again", "canceled": "stop"}.get(
            status, "reconcile",
        )
    return {
        "jobKey": job["jobKey"],
        "requestScope": {"userWorkspaceKey": user_workspace_key, "workspaceKey": workspace_key},
        "status": status,
        "terminal": status in IMPORT_TERMINAL_STATUSES,
        "cancelRequested": job["cancelRequested"],
        "progress": job["progress"],
        "nextStep": next_step,
        "postprocessPending": import_result_has_pending_postprocess(result),
        "updatedAt": job["updatedAt"],
    }


def update_import_job(
    connection: sqlite3.Connection,
    job_key: str,
    user_workspace_key: str,
    workspace_key: str,
    *,
    status: str | None = None,
    stage: str | None = None,
    progress: int | None = None,
    message: str | None = None,
    preview: Mapping[str, Any] | None = None,
    result: Mapping[str, Any] | None = None,
    error: Mapping[str, Any] | None = None,
    plan_digest: str | None = None,
    target_revision: str | None = None,
    operation_key: str | None = None,
    worker_instance: str | None = None,
    cancel_requested: bool | None = None,
) -> None:
    if status is not None and status not in IMPORT_JOB_STATUSES:
        raise ImportRuntimeError("未知的导入任务状态")
    assignments = ['"更新时间" = ?']
    values: list[Any] = [now_text()]
    fields = {
        '"状态"': status,
        '"阶段"': stage,
        '"消息"': message,
        '"计划摘要"': plan_digest,
        '"目标版本"': target_revision,
        '"操作键"': operation_key,
        '"运行实例键"': worker_instance,
    }
    for column, value in fields.items():
        if value is not None:
            assignments.append(f"{column} = ?")
            values.append(str(value))
    if progress is not None:
        assignments.append('"进度" = ?')
        values.append(max(0, min(100, int(progress))))
    if cancel_requested is not None:
        assignments.append('"取消请求" = ?')
        values.append(1 if cancel_requested else 0)
    for column, value in (("预演JSON", preview), ("结果JSON", result), ("错误JSON", error)):
        if value is not None:
            assignments.append(f'{quote_identifier(column)} = ?')
            values.append(compact_sorted_json(dict(value)))
    identity = (safe_token(job_key, "导入任务键"), user_workspace_key, workspace_key)
    values.extend(identity)
    guard = ""
    allowed: tuple[str, ...] = ()
    if status is not None:
        allowed = IMPORT_JOB_ALLOWED_FROM[status]
    elif any(value is not None for value in (
        stage, progress, preview, error, plan_digest, target_revision, cancel_requested,
    )):
        # Do not let late progress or cancellation overwrite a settled receipt.
        allowed = tuple(sorted(IMPORT_ACTIVE_STATUSES))
    elif operation_key is not None or worker_instance is not None:
        # The HTTP commit first assigns a worker to the sealed preview.
        allowed = tuple(sorted(IMPORT_JOB_STATUSES - IMPORT_TERMINAL_STATUSES))
    # A message or result alone may add details without changing the lifecycle.
    if allowed:
        guard = f' AND {_IMPORT_STATUS_SQL} IN ({", ".join("?" for _ in allowed)})'
        values.extend(allowed)
    scoped_key = _unique_scoped_runtime_key_sql(IMPORT_EXECUTION_JOB_TABLE, "任务键")
    updated = connection.execute(
        f'UPDATE {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} SET {", ".join(assignments)} '
        f'WHERE "任务键" = ({scoped_key}){guard}',
        values,
    )
    if updated.rowcount == 0:
        # Repeat the same uniqueness and scope check on the exceptional path
        # only. Never disclose a foreign or ambiguous job's state.
        if guard:
            row = connection.execute(
                f'SELECT "状态" FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} WHERE "任务键" = ({scoped_key})',
                identity,
            ).fetchone()
            if row is not None:
                raise ImportRuntimeConflict(
                    "导入任务状态已变化，请核对原任务回执",
                    {"code": "IMPORT_JOB_STATE_CONFLICT", "jobKey": job_key, "status": str(row[0])},
                )
        raise ImportRuntimeNotFound("未找到导入任务")


def mark_import_job_preview_expired(connection: sqlite3.Connection, job: Mapping[str, Any]) -> ImportRuntimeConflict:
    """Record expiry in the caller's transaction and return the conflict to report after commit."""
    message = "导入预演已过期，请重新预演"
    update_import_job(
        connection,
        str(job["jobKey"]),
        str(job["userWorkspaceKey"]),
        str(job["workspaceKey"]),
        status=_IMPORT_EXPIRED_PREVIEW_STATUS,
        stage=_IMPORT_EXPIRED_PREVIEW_STATUS,
        progress=100,
        message=message,
        error={"code": _IMPORT_PREVIEW_EXPIRED_CODE, "message": message},
    )
    return ImportRuntimeConflict(message, {"code": _IMPORT_PREVIEW_EXPIRED_CODE})


def mark_import_job_canceled(
    connection: sqlite3.Connection, job_key: str, user_workspace_key: str, workspace_key: str,
) -> None:
    """Persist an accepted terminal cancel in the caller's transaction."""
    update_import_job(
        connection,
        job_key,
        user_workspace_key,
        workspace_key,
        status="canceled",
        stage="canceled",
        progress=100,
        message="导入已取消",
        error={"code": "OPERATION_CANCELED", "message": "导入已取消"},
        cancel_requested=True,
    )


def import_cancel_needs_settlement(
    job: Mapping[str, Any], operation_receipt: Mapping[str, Any] | None,
) -> bool:
    return (
        job["status"] in IMPORT_ACTIVE_STATUSES
        and bool(job.get("cancelRequested"))
        and (operation_receipt is None or operation_receipt.get("status") == "canceled")
    )


def _preview_cleanup_pending(connection: sqlite3.Connection, job: Mapping[str, Any]) -> bool:
    if (
        job["status"] != "canceled"
        or IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN not in database_table_columns(connection, IMPORT_EXECUTION_JOB_TABLE)
    ):
        return False
    row = connection.execute(
        f'SELECT {quote_identifier(IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN)} '
        f'FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        f'WHERE "任务键" = ({_unique_scoped_runtime_key_sql(IMPORT_EXECUTION_JOB_TABLE, "任务键")})',
        (safe_token(job["jobKey"], "导入任务键"), job["userWorkspaceKey"], job["workspaceKey"]),
    ).fetchone()
    return row is not None and row[0] == 1


def _set_preview_cleanup_pending(
    connection: sqlite3.Connection, job: Mapping[str, Any], pending: bool,
) -> None:
    updated = connection.execute(
        f'UPDATE {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        f'SET {quote_identifier(IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN)} = ? '
        f'WHERE "任务键" = ({_unique_scoped_runtime_key_sql(IMPORT_EXECUTION_JOB_TABLE, "任务键")})',
        (int(pending), safe_token(job["jobKey"], "导入任务键"), job["userWorkspaceKey"], job["workspaceKey"]),
    )
    if updated.rowcount == 0:
        raise ImportRuntimeNotFound("未找到导入任务")


def record_import_job_cancel_request(
    connection: sqlite3.Connection,
    job: Mapping[str, Any],
    operation_receipt: Mapping[str, Any] | None,
) -> Literal["canceled-preview", "canceled", "interrupt", "rejected"]:
    """Record the durable decision before the caller can interrupt a live job."""
    job_key = str(job["jobKey"])
    user_workspace_key, workspace_key = str(job["userWorkspaceKey"]), str(job["workspaceKey"])
    status = job["status"]
    if status == "preview-ready":
        if IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN not in database_table_columns(connection, IMPORT_EXECUTION_JOB_TABLE):
            ensure_import_runtime_tables(connection)
        mark_import_job_canceled(connection, job_key, user_workspace_key, workspace_key)
        _set_preview_cleanup_pending(connection, job, True)
        return "canceled-preview"
    if status in IMPORT_TERMINAL_STATUSES:
        if _preview_cleanup_pending(connection, job):
            return "canceled-preview"
        return "canceled" if status == "canceled" else "rejected"
    if operation_receipt is None or operation_receipt.get("status") == "canceled":
        # A missing process-local operation cannot still own an uncommitted write.
        mark_import_job_canceled(connection, job_key, user_workspace_key, workspace_key)
        return "canceled"
    if operation_receipt.get("status") in {"queued", "running", "canceling"} and operation_receipt.get("cancelable"):
        update_import_job(
            connection, job_key, user_workspace_key, workspace_key,
            message="正在取消导入", cancel_requested=True,
        )
        return "interrupt"
    # A terminal operation or its non-cancelable commit boundary takes precedence.
    return "rejected"


def calculate_plan_digest(
    job: Mapping[str, Any],
    preview: Mapping[str, Any],
    target_revision: str,
    staging_digest: str,
) -> str:
    return sha256_compact_sorted_json({
        "schema": IMPORT_RUNTIME_SCHEMA,
        "intentDigest": str(job.get("intentDigest") or ""),
        "preview": dict(preview),
        "targetRevision": str(target_revision or ""),
        "stagingDigest": str(staging_digest or ""),
    })


def import_job_replace_schema_change(job: Mapping[str, Any]) -> dict[str, Any]:
    preview = job.get("preview") if isinstance(job.get("preview"), Mapping) else {}
    schema_change = preview.get("schemaChange") if isinstance(preview, Mapping) else None
    if not isinstance(schema_change, Mapping):
        return {}
    normalized = dict(schema_change)
    if (
        normalized.get("kind") != "replace-schema"
        or normalized.get("confirmationRequired") is not True
        or str(job.get("action") or "") != "replace"
    ):
        return {}
    return normalized


def mark_import_job_replace_schema_confirmed(connection: Any, job: Mapping[str, Any]) -> dict[str, Any]:
    schema_change = import_job_replace_schema_change(job)
    if not schema_change:
        return dict(job)
    confirmation = {
        **schema_change,
        "confirmed": True,
        "confirmedAt": now_text(),
        "planDigest": str(job.get("planDigest") or ""),
        "targetRevision": str(job.get("targetRevision") or ""),
    }
    result = {**dict(job.get("result") or {}), "schemaConfirmation": confirmation}
    update_import_job(
        connection, str(job["jobKey"]), str(job["userWorkspaceKey"]), str(job["workspaceKey"]), result=result,
    )
    return {**dict(job), "result": result}


def import_job_replace_schema_is_confirmed(job: Mapping[str, Any]) -> bool:
    result = job.get("result") if isinstance(job.get("result"), Mapping) else {}
    confirmation = result.get("schemaConfirmation") if isinstance(result, Mapping) else None
    return bool(
        isinstance(confirmation, Mapping)
        and confirmation.get("kind") == "replace-schema"
        and confirmation.get("confirmed") is True
        and str(confirmation.get("targetTableKey") or "") == str(job.get("tableKey") or "")
        and str(confirmation.get("planDigest") or "") == str(job.get("planDigest") or "")
        and str(confirmation.get("targetRevision") or "") == str(job.get("targetRevision") or "")
    )


def assert_import_job_replace_schema_confirmed(job: Mapping[str, Any]) -> None:
    schema_change = import_job_replace_schema_change(job)
    if not schema_change:
        return
    if not import_job_replace_schema_is_confirmed(job):
        raise ImportRuntimeConflict(
            "替换整表字段结构尚未显式确认，未执行写入",
            {
                "jobKey": str(job.get("jobKey") or ""),
                "code": "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED",
                "schemaChange": dict(schema_change),
            },
        )


def import_job_replace_schema_audit_details(
    job: Mapping[str, Any],
    *,
    field_limit: int = 100,
) -> dict[str, Any]:
    """Return a bounded audit summary only for a durably confirmed schema replace."""

    schema_change = import_job_replace_schema_change(job)
    if not schema_change or not import_job_replace_schema_is_confirmed(job):
        return {}
    added_fields = [str(field) for field in schema_change.get("addedFields") or []]
    removed_fields = [str(field) for field in schema_change.get("removedFields") or []]
    limit = max(0, int(field_limit))
    return {
        "schemaChange": {
            "kind": "replace-schema",
            "confirmation": True,
            "planDigest": str(job.get("planDigest") or ""),
            "targetTableKey": str(schema_change.get("targetTableKey") or job.get("tableKey") or ""),
            "addedFieldCount": len(added_fields),
            "removedFieldCount": len(removed_fields),
            "addedFields": added_fields[:limit],
            "removedFields": removed_fields[:limit],
            "fieldsTruncated": len(added_fields) > limit or len(removed_fields) > limit,
        }
    }


def mark_upload_consumed(
    connection: sqlite3.Connection, upload_token: str, user_workspace_key: str, workspace_key: str,
) -> None:
    _update_upload_status(connection, upload_token, user_workspace_key, workspace_key, "consumed")


def _drop_owned_import_stages(
    connection: WorkspaceDatabaseConnection,
    candidates: list[tuple[str, str]],
    user_workspace_key: str,
    workspace_key: str,
) -> None:
    owned: list[tuple[str, str, str]] = []
    for token, table in candidates:
        if not IMPORT_STAGING_TABLE_PATTERN.fullmatch(table):
            continue
        try:
            if stage_table_for_upload(token) == table:
                owned.append((token, table, _normalize_token(token)))
        except ImportRuntimeError:
            continue
    if not owned:
        return

    tokens, tables, normalized_tokens = (list(values) for values in zip(*owned))
    uploads = quote_identifier(IMPORT_UPLOAD_TABLE)
    other_owner = f'NOT COALESCE(({_IMPORT_SCOPE_WHERE}) AND "上传令牌" COLLATE "binary" = candidate.token, FALSE)'
    if not connection.in_transaction:
        connection.execute("BEGIN TRANSACTION")
    # A physical table has one name across the database. Return only the local
    # candidates, and let ambiguous claims veto deletion without resolving them.
    safe_tables = connection.execute(
        'SELECT DISTINCT candidate.stage FROM '
        '(SELECT UNNEST(?) AS token, UNNEST(?) AS stage, UNNEST(?) AS normalized_token) AS candidate '
        f'WHERE NOT EXISTS (SELECT 1 FROM {uploads} WHERE "暂存表名" COLLATE "binary" = candidate.stage '
        f'AND {other_owner}) '
        f'AND NOT EXISTS (SELECT 1 FROM {uploads} WHERE lower(trim("上传令牌")) COLLATE "binary" = candidate.normalized_token '
        f'AND {other_owner})',
        (tokens, tables, normalized_tokens, user_workspace_key, workspace_key, user_workspace_key, workspace_key),
    ).fetchall()
    for (table,) in safe_tables:
        if table_exists(connection, table):
            connection.execute(f"DROP TABLE {quote_identifier(table)}")


def cleanup_job_artifacts(
    connection: WorkspaceDatabaseConnection,
    job: Mapping[str, Any],
    *,
    delete_upload: bool,
    project_root: Path | None = None,
) -> None:
    if not delete_upload:
        return
    upload_token = str(job.get("uploadToken") or "")
    user_workspace_key = str(job.get("userWorkspaceKey") or "")
    workspace_key = str(job.get("workspaceKey") or "")
    terminal_statuses = tuple(sorted(IMPORT_TERMINAL_STATUSES))
    placeholders = ", ".join("?" for _ in terminal_statuses)
    blocking_job = connection.execute(
        f'SELECT 1 FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        f'WHERE {_IMPORT_SCOPE_WHERE} AND "上传令牌" = ? AND {_IMPORT_STATUS_SQL} NOT IN ({placeholders}) LIMIT 1',
        (user_workspace_key, workspace_key, upload_token, *terminal_statuses),
    ).fetchone()
    if blocking_job is not None:
        return

    upload = {}
    try:
        ensure_import_runtime_tables(connection)
        key = safe_token(upload_token, "上传令牌")
        total, scoped = connection.execute(
            f'SELECT COUNT(*), COUNT(*) FILTER (WHERE {_IMPORT_SCOPE_WHERE}) '
            f'FROM ({_runtime_key_candidates_sql(IMPORT_UPLOAD_TABLE, "上传令牌")}) AS candidates',
            (user_workspace_key, workspace_key, key),
        ).fetchone()
        # A missing upload still permits cleaning the job's recorded staging table.
        if total > 1 or scoped != total:
            return
        if total:
            row = _read_scoped_runtime_row(connection, IMPORT_UPLOAD_TABLE, "上传令牌", key, user_workspace_key, workspace_key)
            upload = _validated_upload_row(
                row, user_workspace_key, workspace_key,
                require_file=False,
                allow_expired=True,
                project_root=project_root,
            )
    except ImportRuntimeError:
        pass
    _drop_owned_import_stages(
        connection,
        [(str(upload.get("uploadToken") or upload_token), str(upload.get("stagingTable") or job.get("stagingTable") or ""))],
        user_workspace_key,
        workspace_key,
    )
    if not upload:
        return
    root = Path(os.path.abspath(project_root or Path(__file__).resolve().parent))
    directory: TrustedDirectory | None = None
    try:
        directory = _trusted_import_runtime_directory(root, user_workspace_key, workspace_key)
        name = _scoped_upload_filename(directory, upload["uploadToken"], upload["suffix"], upload["path"])
        if name is None:
            return
        files: dict[str, tuple[int, ...]] = {}
        try:
            descriptor = directory.open_file(name)
        except FileNotFoundError:
            pass
        else:
            try:
                files[name] = _regular_file_state(os.fstat(descriptor), "上传暂存文件")
            finally:
                os.close(descriptor)
        mark_upload_consumed(connection, upload["uploadToken"], user_workspace_key, workspace_key)
        if files:
            connection.after_commit(partial(
                _discard_committed_import_files, directory.path, directory.identity, root, files,
            ))
    except (OSError, ImportRuntimeError, TrustedPathError):
        return
    finally:
        if directory is not None:
            directory.close()


def finalize_canceled_preview_artifacts(
    connection: WorkspaceDatabaseConnection, job: Mapping[str, Any], *, project_root: Path,
) -> None:
    """Settle the durable preview cleanup in the same transaction as its artifact updates."""
    if _preview_cleanup_pending(connection, job):
        cleanup_job_artifacts(connection, job, delete_upload=True, project_root=project_root)
        _set_preview_cleanup_pending(connection, job, False)


def list_import_runtime_jobs_for_summary(
    connection: sqlite3.Connection,
    user_workspace_key: str,
    workspace_key: str,
    *,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Read scoped jobs for summaries and scheduling without loading their preview details."""
    ensure_import_runtime_tables(connection)
    rows = connection.execute(
        f'SELECT * REPLACE (NULL::VARCHAR AS "预演JSON") FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        f'WHERE {_IMPORT_SCOPE_WHERE} '
        'ORDER BY "更新时间" DESC, "创建时间" DESC LIMIT ?',
        (user_workspace_key, workspace_key, max(1, min(500, int(limit)))),
    ).fetchall()
    return [_job_from_row(row) for row in rows]


_POSSIBLE_PENDING_POSTPROCESS_SQL = """
    CASE
        WHEN contains("结果JSON", '"postprocess":{"status":"pending"') THEN TRUE
        WHEN strlen("结果JSON") > 65536 THEN TRUE
        WHEN json_valid("结果JSON") IS NOT TRUE THEN TRUE
        WHEN json_extract_string("结果JSON", '$.postprocess.status') COLLATE "binary" = 'pending' THEN TRUE
        WHEN len(list_filter(json_keys("结果JSON"), name -> name COLLATE "binary" = 'postprocess')) > 1 THEN TRUE
        WHEN len(list_filter(json_keys("结果JSON", '$.postprocess'), name -> name COLLATE "binary" = 'status')) > 1 THEN TRUE
        ELSE FALSE
    END
"""


def read_import_job_recovery_page(
    connection: sqlite3.Connection,
    user_workspace_key: str,
    workspace_key: str,
    *,
    excluded_job_keys: tuple[str, ...],
    after: tuple[str, str] | None,
    limit: int,
) -> tuple[list[dict[str, str]], tuple[str, str] | None]:
    """Discover recoverable jobs in stable pages without a separate persisted index."""
    active_statuses = tuple(sorted(IMPORT_ACTIVE_STATUSES))
    status_placeholders = ", ".join("?" for _ in active_statuses)
    excluded_placeholders = ", ".join("?" for _ in excluded_job_keys)
    excluded_clause = f'AND "任务键" COLLATE "binary" NOT IN ({excluded_placeholders}) ' if excluded_job_keys else ""
    after_clause = (
        'AND ("创建时间" COLLATE "binary" > ? OR '
        '("创建时间" COLLATE "binary" = ? AND "任务键" COLLATE "binary" > ?)) '
        if after is not None else ""
    )
    after_params = (after[0], after[0], after[1]) if after is not None else ()
    # The cheap lexical gate runs first. Keep ambiguous and oversized receipts
    # for Python, which decides escaped values, duplicates, and legacy decode errors.
    rows = connection.execute(
        'SELECT "任务键", "操作者", "角色", "来源", "状态", "创建时间", '
        f'CASE WHEN {_IMPORT_STATUS_SQL} = \'succeeded\' THEN "结果JSON" END AS stored_result '
        f'FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        f'WHERE {_IMPORT_SCOPE_WHERE} '
        f'AND ({_IMPORT_STATUS_SQL} IN ({status_placeholders}) OR ({_IMPORT_STATUS_SQL} = \'succeeded\' AND '
        'CASE WHEN (contains("结果JSON", ?) AND contains("结果JSON", ?)) OR contains("结果JSON", ?) '
        'THEN CASE WHEN regexp_matches("结果JSON", ?) '
        f'THEN {_POSSIBLE_PENDING_POSTPROCESS_SQL} ELSE FALSE END ELSE FALSE END)) '
        'AND COALESCE("取消请求", 0) = 0 '
        f'{excluded_clause}{after_clause}ORDER BY "创建时间" COLLATE "binary", "任务键" COLLATE "binary" LIMIT ?',
        (user_workspace_key, workspace_key, *active_statuses, '"postprocess"', '"pending"', r"\u",
         _PENDING_JSON_STATUS_PATTERN, *excluded_job_keys, *after_params, limit),
    ).fetchall()
    jobs = []
    for row in rows:
        if row["状态"] == "succeeded":
            try:
                if not import_result_has_pending_postprocess(parse_json_object(row["stored_result"])):
                    continue
            except (ValueError, RecursionError):
                # Do not dispatch a legacy receipt the stored reader cannot decode.
                continue
        jobs.append({"jobKey": str(row["任务键"]), **_import_job_worker_fields(row)})
    next_cursor = (str(rows[-1]["创建时间"]), str(rows[-1]["任务键"])) if len(rows) == limit else None
    return jobs, next_cursor


def _read_summary_upload_matches(
    connection: sqlite3.Connection,
    jobs: list[dict[str, Any]],
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, WorkspaceRow]:
    if not jobs:
        return {}
    ensure_import_runtime_tables(connection)
    tokens = sorted({_normalize_token(job.get("uploadToken")) for job in jobs})
    placeholders = ", ".join("(?)" for _ in tokens)
    # Count all token matches because legacy collations can match more than one row.
    rows = connection.execute(
        f'WITH requested(lookup_token) AS (VALUES {placeholders}) '
        'SELECT requested.lookup_token, count(*) AS match_count, first(upload_row) FILTER ('
        f'WHERE {_IMPORT_SCOPE_WHERE}'
        ') AS scoped_upload FROM requested '
        f'JOIN (SELECT * REPLACE (NULL::VARCHAR AS "暂存JSON") FROM {quote_identifier(IMPORT_UPLOAD_TABLE)}) AS upload_row '
        'ON upload_row."上传令牌" = requested.lookup_token '
        'GROUP BY requested.lookup_token',
        (*tokens, user_workspace_key, workspace_key),
    ).fetchall()
    return {str(row["lookup_token"]): row for row in rows}


def list_import_job_summaries(
    connection: sqlite3.Connection,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    legacy_jobs: list[dict[str, Any]] | None = None,
    durable_jobs: list[dict[str, Any]] | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Project durable jobs and legacy receipts into one public task list."""
    from import_dashboard_data import load_import_commit_receipts

    jobs = durable_jobs if durable_jobs is not None else list_import_runtime_jobs_for_summary(
        connection,
        user_workspace_key,
        workspace_key,
        limit=limit,
    )
    upload_matches = _read_summary_upload_matches(connection, jobs, user_workspace_key, workspace_key)
    linked_summaries: list[tuple[str, dict[str, Any]]] = []
    normalized: list[dict[str, Any]] = []
    for job in jobs:
        result = job.get("result") if isinstance(job.get("result"), dict) else {}
        import_result = result.get("importResult") if isinstance(result.get("importResult"), dict) else {}
        business_job_key = str(import_result.get("jobKey") or "")
        token = safe_token(str(job["uploadToken"]), "上传令牌")
        match = upload_matches.get(token)
        row = None
        if match is not None:
            # Keep the historical point selection before scope validation when the token is ambiguous.
            row = match["scoped_upload"]
            if match["match_count"] > 1:
                row = _read_scoped_runtime_row(
                    connection, IMPORT_UPLOAD_TABLE, "上传令牌", token, user_workspace_key, workspace_key,
                )
        upload = _validated_upload_row(
            row,
            user_workspace_key,
            workspace_key,
            require_file=False,
            allow_expired=True,
            project_root=project_root,
        )
        error = job.get("error") if isinstance(job.get("error"), dict) else {}
        summary = {
            "id": 0,
            "jobKey": job["jobKey"],
            "requestScope": {
                "userWorkspaceKey": job["userWorkspaceKey"],
                "workspaceKey": job["workspaceKey"],
            },
            "jobType": "import",
            "source": str(job.get("source") or "web"),
            "status": job["status"],
            "execution": job["execution"],
            "stage": job["stage"],
            "progress": job["progress"],
            "planDigest": job["planDigest"],
            "operationKey": job["operationKey"],
            "uploadToken": job["uploadToken"],
            "message": job["message"],
            "error": error or None,
            "expiresAt": job["expiresAt"],
            "filename": upload["filename"],
            "action": job["action"],
            "tableKey": str(import_result.get("tableKey") or job["tableKey"]),
            "moduleKey": str(import_result.get("moduleKey") or job["tableKey"]),
            "tableName": str(import_result.get("tableName") or job["tableKey"]),
            "importedRows": int(import_result.get("importedRows") or 0),
            "insertedRows": int(import_result.get("insertedRows") or 0),
            "overwrittenRows": int(import_result.get("overwrittenRows") or 0),
            "updatedRows": int(import_result.get("updatedRows") or 0),
            "skippedRows": int(import_result.get("skippedRows") or 0),
            "duplicateRowsInFile": int(import_result.get("duplicateRowsInFile") or 0),
            "emptyKeyRows": int(import_result.get("emptyKeyRows") or 0),
            "partialEmptyKeyRows": int(import_result.get("partialEmptyKeyRows") or 0),
            "beforeRows": int(import_result.get("beforeRows") or 0),
            "afterRows": int(import_result.get("afterRows") or 0),
            "uniqueFields": list(job["uniqueFields"]),
            "conflictRule": str(job["conflictRule"]),
            "result": result,
            "errorMessage": str(error.get("message") or ""),
            "createdAt": job["createdAt"],
            "updatedAt": job["updatedAt"],
        }
        normalized.append(summary)
        if business_job_key:
            linked_summaries.append((business_job_key, summary))

    legacy_rows = legacy_jobs or []
    legacy_by_key = {str(row.get("jobKey") or ""): row for row in legacy_rows}
    durable_business_job_keys = {key for key, _ in linked_summaries}
    commit_receipts = load_import_commit_receipts(connection, durable_business_job_keys - legacy_by_key.keys())
    for key, summary in linked_summaries:
        legacy = legacy_by_key.get(key)
        receipt = commit_receipts.get(key)
        if legacy and legacy.get("status") == "success":
            receipt = (str(legacy.get("tableKey") or ""), str(legacy.get("createdAt") or ""))
        if receipt and receipt[0] == summary["tableKey"] and receipt[1]:
            summary["committedAt"] = receipt[1]

    return [
        *normalized,
        *[
            legacy
            for legacy in legacy_rows
            if str(legacy.get("jobKey") or "") not in durable_business_job_keys
        ],
    ]


def _discard_committed_import_files(
    directory_path: Path,
    directory_identity: tuple[int, int],
    project_root: Path,
    files: dict[str, tuple[int, ...]],
    *,
    on_removed: Callable[[str], None] | None = None,
) -> None:
    try:
        directory = TrustedDirectory(directory_path, expected_identity=directory_identity, trusted_anchor=project_root)
    except (OSError, TrustedPathError):
        return
    try:
        for name, previous_state in files.items():
            descriptor = -1
            try:
                descriptor = directory.open_file(name)
                if _regular_file_state(os.fstat(descriptor), "导入暂存文件") != previous_state:
                    continue
                owned_descriptor, descriptor = descriptor, -1
                directory.discard_file(owned_descriptor, name)
                if on_removed is not None:
                    on_removed(name)
            except (OSError, ImportRuntimeError, TrustedPathError):
                continue
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
    finally:
        directory.close()


def cleanup_expired_import_runtime(
    connection: WorkspaceDatabaseConnection,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, int]:
    """Expire receipts transactionally and count physical orphan removals after commit."""
    ensure_import_runtime_tables(connection)
    timestamp = now_text()
    directory = _trusted_import_runtime_directory(
        project_root,
        user_workspace_key,
        workspace_key,
    )
    expired_uploads = 0
    expired_names: set[str] = set()
    protected_names: set[str] = set()
    rejected_tokens: set[str] = set()
    upload_status_placeholders = ", ".join("?" for _ in IMPORT_REUSABLE_UPLOAD_STATUSES)
    reusable_upload_sql = f"{_IMPORT_STATUS_SQL} IN ({upload_status_placeholders})"
    active_statuses = tuple(sorted(IMPORT_ACTIVE_STATUSES))
    active_status_placeholders = ", ".join("?" for _ in active_statuses)
    try:
        expected_root = directory.path.resolve(strict=True)
        message = "预演已过期，请重新预演"
        stale_previews = connection.execute(
            f'UPDATE {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
            'SET "状态" = ?, "阶段" = ?, "进度" = 100, "消息" = ?, "错误JSON" = ?, "更新时间" = ? '
            f'WHERE {_IMPORT_SCOPE_WHERE} AND {_IMPORT_STATUS_SQL} = \'preview-ready\' AND "过期时间" <= ?',
            (
                _IMPORT_EXPIRED_PREVIEW_STATUS, _IMPORT_EXPIRED_PREVIEW_STATUS, message,
                compact_sorted_json({"code": _IMPORT_PREVIEW_EXPIRED_CODE, "message": message}),
                timestamp, user_workspace_key, workspace_key, timestamp,
            ),
        ).rowcount
        due_uploads = connection.execute(
            f'SELECT "上传令牌", "扩展名", "存储路径", "暂存表名" FROM {quote_identifier(IMPORT_UPLOAD_TABLE)} '
            f'WHERE {_IMPORT_SCOPE_WHERE} AND {reusable_upload_sql} AND "过期时间" <= ?',
            (user_workspace_key, workspace_key, *IMPORT_REUSABLE_UPLOAD_STATUSES, timestamp),
        ).fetchall()
        active_uploads: set[str] = set()
        if due_uploads:
            # Bind raw tokens so the job column still determines how legacy tokens match.
            active_uploads = {
                str(row[0]) for row in connection.execute(
                    'SELECT due.token FROM UNNEST(?) AS due(token) WHERE EXISTS ('
                    f'SELECT 1 FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} WHERE {_IMPORT_SCOPE_WHERE} '
                    f'AND "上传令牌" = due.token AND {_IMPORT_STATUS_SQL} IN ({active_status_placeholders}))',
                    ([str(upload[0]) for upload in due_uploads], user_workspace_key, workspace_key, *active_statuses),
                ).fetchall()
            }
        due_stages: list[tuple[str, str]] = []
        for raw_token, suffix, stored_path, stage in due_uploads:
            token = str(raw_token)
            path = Path(str(stored_path or ""))
            try:
                safe_token(token, "上传令牌")
                _validate_upload_path(path, expected_root, require_file=False)
            except ImportRuntimeError:
                # Keep possible artifacts of an invalid local receipt out of
                # the orphan sweep without trusting its stored directory.
                rejected_tokens.add(token)
                name = _upload_filename(token, suffix)
                if name is not None:
                    protected_names.add(name)
                if path.parent == directory.path and IMPORT_UPLOAD_FILE_PATTERN.fullmatch(path.name):
                    protected_names.add(path.name)
                continue
            if token in active_uploads:
                continue
            try:
                _update_upload_status(
                    connection, token, user_workspace_key, workspace_key, "expired",
                    timestamp=timestamp, match_stored_token=True,
                )
            except ImportRuntimeNotFound:
                continue
            due_stages.append((token, str(stage or "")))
            try:
                name = _scoped_upload_filename(directory, token, suffix, stored_path)
                if name is not None:
                    expired_names.add(name)
            except (OSError, ImportRuntimeError, TrustedPathError):
                pass
            expired_uploads += 1

        _drop_owned_import_stages(connection, due_stages, user_workspace_key, workspace_key)
        protected_rows = connection.execute(
            'SELECT "上传令牌", "扩展名", "存储路径" '
            f"FROM {quote_identifier(IMPORT_UPLOAD_TABLE)} "
            f'WHERE {_IMPORT_SCOPE_WHERE} '
            f"AND {reusable_upload_sql}",
            (user_workspace_key, workspace_key, *IMPORT_REUSABLE_UPLOAD_STATUSES),
        ).fetchall()
        for upload_token, suffix, stored_path in protected_rows:
            if str(upload_token) in rejected_tokens:
                continue
            name = _scoped_upload_filename(directory, upload_token, suffix, stored_path)
            if name is not None:
                protected_names.add(name)

        # Direct-final CREATE_NEW and verified parser copies can leave a file if
        # the process exits before publishing or cleaning its receipt. Never
        # race a live writer: only a strictly named file older than the normal
        # upload TTL is reclaimed through its verified descriptor under the
        # locked root.
        orphan_cutoff = (datetime.now() - timedelta(seconds=IMPORT_UPLOAD_TTL_SECONDS)).timestamp()
        files: dict[str, tuple[int, ...]] = {}
        for name in dict.fromkeys((*expired_names, *directory.list_names())):
            direct_upload = bool(IMPORT_UPLOAD_FILE_PATTERN.fullmatch(name))
            sealed_upload = bool(IMPORT_SEALED_UPLOAD_FILE_PATTERN.fullmatch(name))
            if name in protected_names or not (direct_upload or sealed_upload):
                continue
            descriptor = -1
            try:
                descriptor = directory.open_file(name)
                orphan_metadata = os.fstat(descriptor)
                if name not in expired_names and max(
                    float(orphan_metadata.st_mtime),
                    float(orphan_metadata.st_ctime),
                ) > orphan_cutoff:
                    continue
                files[name] = _regular_file_state(orphan_metadata, "导入暂存文件")
            except (OSError, ImportRuntimeError, TrustedPathError):
                pass
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
        report = {
            "stalePreviews": stale_previews,
            "expiredUploads": expired_uploads,
            "orphanUploads": 0,
            "orphanSealedUploads": 0,
        }
        if files:
            def count_orphan_removal(name: str) -> None:
                if name not in expired_names:
                    kind = "orphanSealedUploads" if IMPORT_SEALED_UPLOAD_FILE_PATTERN.fullmatch(name) else "orphanUploads"
                    report[kind] += 1

            connection.after_commit(partial(
                _discard_committed_import_files,
                directory.path, directory.identity, Path(os.path.abspath(project_root)), files,
                on_removed=count_orphan_removal,
            ))
        return report
    finally:
        directory.close()


def stage_import_job_upload(
    connection: Any,
    job: Mapping[str, Any],
    upload: Mapping[str, Any],
    *,
    project_root: Path,
    import_engine: Any,
    operation: Any = None,
) -> tuple[dict[str, Any], str]:
    """Parse a verified copy. The caller owns failure reporting and sealing."""
    from import_dashboard_data import stage_uploaded_table

    with verified_upload_staging_source(upload, project_root=project_root) as (source, digest):
        with operation.database_connection(connection) if operation is not None else nullcontext():
            staged = stage_uploaded_table(
                connection, str(job["stagingTable"]), str(upload["filename"]), source, operation,
                import_engine=import_engine, allowed_root=source.parent,
            )
    return staged, digest


def build_import_job_preview(
    connection: Any, job: Mapping[str, Any], upload: Mapping[str, Any], *, compute_target_revision: bool,
) -> tuple[dict[str, Any], str]:
    from import_dashboard_data import build_staged_import_preview

    return build_staged_import_preview(
        connection,
        str(job["stagingTable"]),
        str(upload["filename"]),
        action=str(job["action"]),
        target_table_key=str(job["tableKey"]),
        unique_fields=list(job["uniqueFields"]),
        conflict_rule=str(job["conflictRule"]),
        compute_target_revision=compute_target_revision,
    )


def blocked_shop_check(preview: Mapping[str, Any]) -> dict | None:
    plan = (preview.get("customRulePreview") or {}).get("mergePlan") or {}
    check = (plan.get("review") or {}).get("shopCheck")
    # A still-live preview sealed before this guard may have only an advisory.
    if check and plan.get("conflictRule") in {"overwrite", "fillEmpty"} and (
        check.get("blocked") or check.get("collisionRows") or check.get("fileCollisionGroups")
    ):
        return check
    return None


def assert_import_merge_allowed(job: Mapping[str, Any]) -> None:
    if job.get("action") != "merge":
        return
    check = blocked_shop_check(job.get("preview") or {})
    if check:
        raise ImportRuntimeConflict(
            shop_conflict_message(check),
            {"code": "IMPORT_MERGE_SHOP_CONFLICT", "committed": False, "jobKey": job["jobKey"],
             "planDigest": job["planDigest"], "tableKey": job["tableKey"], "uniqueFields": job["uniqueFields"],
             "conflictRule": job["conflictRule"], "shopCheck": check},
        )


def import_needs_recovery(job: Mapping[str, Any]) -> bool:
    if job["action"] != "merge":
        return job["action"] == "replace"
    preview = job.get("preview") or {}
    plan = (preview.get("customRulePreview") or {}).get("mergePlan") or {}
    # Older seals did not distinguish unchanged overwrites. Protect them conservatively.
    return bool(plan.get("recoveryRequired", plan.get("overwrittenRows") or plan.get("updatedRows")))


def merge_recovery_ready(
    job: Mapping[str, Any], snapshot: Mapping[str, Any] | None, *, request_key: str | None = None,
) -> bool:
    """Bind the verified recovery receipt to the exact write, including a separate CLI commit key."""
    if job["action"] != "merge" or not snapshot:
        return False
    scope = snapshot.get("scope") or {}
    reason = "before-connector-merge" if str(job.get("source")).startswith("connector:") else "before-import-merge"
    return bool(
        snapshot.get("status") == "ready" and snapshot.get("manifestSha256")
        and snapshot.get("snapshotKey") == automatic_snapshot_key(
            job["userWorkspaceKey"], job["workspaceKey"], request_key or job["requestKey"], reason,
        )
        and snapshot.get("reason") == reason
        and scope.get("userWorkspaceKey", snapshot.get("userWorkspaceKey")) == job["userWorkspaceKey"]
        and scope.get("workspaceKey", snapshot.get("sourceWorkspaceKey")) == job["workspaceKey"]
    )


def seal_import_job_plan(
    connection: Any,
    job: Mapping[str, Any],
    staging: Mapping[str, Any],
    preview: Mapping[str, Any],
    target_revision: str,
    *,
    committing_message: str,
) -> tuple[str, bool]:
    """Seal the plan. A shop collision can be re-planned, never confirmed as-is."""
    plan_digest = calculate_plan_digest(job, preview, target_revision, str(staging.get("stagingDigest") or ""))
    schema_change = preview.get("schemaChange")
    requires_confirmation = bool(
        isinstance(schema_change, dict)
        and schema_change.get("kind") == "replace-schema"
        and schema_change.get("confirmationRequired") is True
    )
    blocked = blocked_shop_check(preview)
    wait_for_approval = job["execution"] == "preview" or requires_confirmation or bool(blocked)
    status = "preview-ready" if wait_for_approval else "committing"
    update_import_job(
        connection,
        str(job["jobKey"]),
        str(job["userWorkspaceKey"]),
        str(job["workspaceKey"]),
        status=status,
        stage=status,
        progress=100 if wait_for_approval else 55,
        message=(
            shop_conflict_message(blocked) if blocked
            else "替换整表字段发生变化，等待显式确认" if requires_confirmation
            else "预演完成，等待确认" if wait_for_approval
            else committing_message
        ),
        preview=preview,
        plan_digest=plan_digest,
        target_revision=target_revision,
        error={},
        worker_instance=PROCESS_INSTANCE_KEY,
    )
    return plan_digest, wait_for_approval


def import_job_target_revision(connection: Any, job: Mapping[str, Any]) -> str:
    from import_dashboard_data import replace_schema_plan_revision, table_import_revision

    schema_change = import_job_replace_schema_change(job)
    if schema_change:
        return replace_schema_plan_revision(connection, str(job["tableKey"]), schema_change)
    if job["action"] == "create":
        return "new-table"
    return table_import_revision(connection, str(job["tableKey"]))


def import_job_plan_is_current(
    connection: Any,
    job: Mapping[str, Any],
    upload: Mapping[str, Any],
    *,
    validate_target_revision: bool,
    staging_error: ImportRuntimeConflict,
) -> bool:
    """Check the sealed upload and stage on every commit, even under a continuous target lock."""
    staging = upload.get("staging") if isinstance(upload.get("staging"), dict) else {}
    upload_digest = str(upload.get("sha256") or "")
    stored_digest = str(staging.get("stagingDigest") or "")
    try:
        actual_digest = calculate_staging_table_digest(connection, str(job["stagingTable"]))
    except Exception as error:
        raise staging_error from error
    if not (
        staging.get("status") == "ready"
        and upload_digest
        and stored_digest
        and staging_receipt_digest_matches(upload_digest, str(staging.get("uploadDigest") or ""))
        and staging_receipt_digest_matches(stored_digest, actual_digest)
    ):
        raise staging_error
    revision = import_job_target_revision(connection, job) if validate_target_revision else str(job["targetRevision"])
    digest = calculate_plan_digest(job, dict(job.get("preview") or {}), revision, actual_digest)
    return revision == str(job["targetRevision"]) and digest == str(job["planDigest"])


def _record_import_preparation_failure(
    connection: Any, job: Mapping[str, Any], error: BaseException,
) -> None:
    job_key = str(job["jobKey"])
    details = getattr(error, "details", {})
    fail_synchronous_import_job(
        connection, job_key, error,
        user_workspace_key=str(job["userWorkspaceKey"]),
        workspace_key=str(job["workspaceKey"]),
        details=details,
    )
    if isinstance(details, dict):
        details.setdefault("persistentJobKey", job_key)


def prepare_synchronous_import_job(
    connection: Any,
    *,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    source_path: Path,
    action: str,
    table_key: str = "",
    unique_fields: list[str] | None = None,
    conflict_rule: str = "",
    request_key: str,
    import_engine: Any | None = None,
    actor: str = "local-owner",
    role: str = "owner",
    source: str = "cli",
    compute_target_revision: bool = False,
    execution: str = "direct",
    max_body_bytes: int = 512 * 1024 * 1024,
    scope_quota_bytes: int = 2 * 1024 * 1024 * 1024,
    user_quota_bytes: int = 8 * 1024 * 1024 * 1024,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], bool]:
    """Prepare a non-Web import through the durable upload/job/staging contract.

    The helper stops at ``committing`` so the caller can keep its own recovery
    point and audit mutation around the final business transaction.
    """

    path = Path(os.path.abspath(Path(source_path).expanduser()))
    stable_request_key = str(request_key or "").strip()
    if not stable_request_key:
        raise ImportRuntimeError("导入任务必须提供 requestKey")
    upload_request_key = (
        f"{stable_request_key}:upload"
        if len(stable_request_key) <= 193
        else f"import-upload-{hashlib.sha256(stable_request_key.encode('utf-8')).hexdigest()}"
    )
    ensure_import_runtime_tables(connection)
    job = find_import_job_for_request(connection, stable_request_key, user_workspace_key, workspace_key)
    created = False
    if job is not None:
        _assert_import_subject(job, actor, role, source)
        upload = get_upload(
            connection,
            str(job["uploadToken"]),
            user_workspace_key,
            workspace_key,
            allow_expired=True,
            project_root=project_root,
        )
        expected_intent = {
            "execution": str(execution),
            "action": str(action),
            "tableKey": str(table_key or ""),
            "uniqueFields": [str(item).strip() for item in unique_fields or [] if str(item).strip()],
            "conflictRule": str(conflict_rule or "").strip(),
        }
        actual_intent = {key: job[key] for key in expected_intent}
        source_identity: tuple[int, str] | None = None
        if path.is_file():
            try:
                source_identity = _file_identity(path)
            except FileNotFoundError:
                source_identity = None
        if (
            actual_intent != expected_intent
            or str(upload["filename"]) != path.name
            or (
                source_identity is not None
                and source_identity != (int(upload["sizeBytes"]), str(upload["sha256"]))
            )
        ):
            raise ImportRuntimeConflict("requestKey 已用于另一项导入任务")
        if source_identity is None and job["status"] != "succeeded":
            raise ImportRuntimeNotFound(f"未找到导入文件：{path}")
    else:
        if _path_lstat(path) is None:
            raise ImportRuntimeNotFound(f"未找到导入文件：{path}")
        with trusted_source_stream(path, project_root=project_root) as (stream, source_metadata):
            upload = persist_upload_stream(
                connection,
                project_root,
                user_workspace_key,
                workspace_key,
                path.name,
                stream,
                int(source_metadata.st_size),
                request_key=upload_request_key,
                max_body_bytes=max_body_bytes,
                scope_quota_bytes=scope_quota_bytes,
                user_quota_bytes=user_quota_bytes,
            )
        job, created = create_import_job(
            connection,
            upload_token=str(upload["uploadToken"]),
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            execution=execution,
            action=action,
            table_key=table_key,
            unique_fields=unique_fields or [],
            conflict_rule=conflict_rule,
            request_key=stable_request_key,
            operation_key=f"cliimport_{hashlib.sha256(stable_request_key.encode('utf-8')).hexdigest()[:24]}",
            project_root=project_root,
            actor=actor,
            role=role,
            source=source,
        )
    upload = get_upload(
        connection,
        str(job["uploadToken"]),
        user_workspace_key,
        workspace_key,
        allow_expired=True,
        project_root=project_root,
    )
    if job["status"] == "succeeded":
        return job, upload, {}, created
    preview_only = job["execution"] == "preview"
    if preview_only and job["status"] == "preview-ready":
        return job, upload, upload.get("staging") or {}, created
    if job["status"] == "preview-ready":
        assert_import_merge_allowed(job)
    if job["status"] in {"failed", "canceled", "preview-stale", "preview-ready"}:
        raise ImportRuntimeConflict(
            "requestKey 已对应不可直接续传的导入任务，请使用新 requestKey",
            {"jobKey": job["jobKey"], "status": job["status"]},
        )
    staging = reusable_import_staging(
        connection, upload, str(job["stagingTable"]), sealed=job["status"] == "committing",
    )
    if staging is None:
        try:
            staged, verified_upload_digest = stage_import_job_upload(
                connection, job, upload, project_root=project_root, import_engine=import_engine,
            )
        except BaseException as error:
            _record_import_preparation_failure(connection, job, error)
            raise
        staging = seal_import_staging(
            connection, str(upload["uploadToken"]), user_workspace_key, workspace_key,
            str(job["stagingTable"]), staged, verified_upload_digest,
        )
    job = get_import_job(connection, str(job["jobKey"]), user_workspace_key, workspace_key)
    try:
        preview, target_revision = build_import_job_preview(
            connection, job, upload, compute_target_revision=compute_target_revision,
        )
    except BaseException as error:
        _record_import_preparation_failure(connection, job, error)
        raise
    plan_digest, wait_for_approval = seal_import_job_plan(
        connection, job, staging, preview, target_revision, committing_message="导入计划已确认，等待 CLI 事务写入",
    )
    connection.commit()
    if wait_for_approval and not preview_only:
        assert_import_merge_allowed({**job, "preview": preview, "planDigest": plan_digest})
        raise ImportRuntimeConflict(
            "替换整表检测到字段变化，必须预览差异并显式确认后才能覆盖",
            {
                "code": "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED",
                "jobKey": str(job["jobKey"]),
                "planDigest": plan_digest,
                "schemaChange": dict(preview["schemaChange"]),
            },
        )
    return (
        get_import_job(connection, str(job["jobKey"]), user_workspace_key, workspace_key),
        upload,
        staging,
        created,
    )


def fail_synchronous_import_job(
    connection: Any,
    job_key: str,
    error: BaseException,
    *,
    user_workspace_key: str,
    workspace_key: str,
    details: Mapping[str, Any] | None = None,
) -> None:
    if not str(job_key or "").strip():
        return
    update_import_job(
        connection,
        job_key,
        user_workspace_key,
        workspace_key,
        status="failed",
        stage="failed",
        message=str(error) or "导入失败",
        error={
            "code": str(getattr(error, "code", "IMPORT_VALIDATION_FAILED")),
            "message": str(error),
            "details": dict(details or getattr(error, "details", {}) or {}),
        },
        worker_instance=PROCESS_INSTANCE_KEY,
    )
    connection.commit()


def record_import_job_success(
    connection: Any,
    job: Mapping[str, Any],
    mutation_result: Mapping[str, Any],
    *,
    recovery_snapshot: dict[str, Any] | None,
    warnings: list[Any],
    audit: dict[str, Any],
    postprocess_completed: bool = False,
    worker_instance: str | None = None,
) -> dict[str, Any]:
    """Save the durable receipt without committing the caller's transaction."""
    stored = job.get("result") if isinstance(job.get("result"), Mapping) else {}
    confirmation = stored.get("schemaConfirmation")
    result_payload = {
        **mutation_result,
        "schemaConfirmation": dict(confirmation) if isinstance(confirmation, Mapping) else None,
        "recoverySnapshot": recovery_snapshot,
        "warnings": warnings,
        "postprocess": {
            "status": "completed" if postprocess_completed else "pending",
            "updatedAt": now_text(),
        },
        "audit": audit,
        "committed": True,
    }
    update_import_job(
        connection, str(job["jobKey"]), str(job["userWorkspaceKey"]), str(job["workspaceKey"]),
        status="succeeded", stage="succeeded", progress=100, message="导入完成",
        result=result_payload, error={}, worker_instance=worker_instance,
    )
    return result_payload


def commit_synchronous_import_job(
    connection: Any,
    *,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    job_key: str,
    plan_digest: str,
    request_key: str,
    source: str,
    recovery_snapshot: Mapping[str, Any] | None = None,
    audit: Mapping[str, Any] | None = None,
    include_recommendations: bool = False,
    validate_target_revision: bool = False,
    confirm_replace_schema: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Commit one sealed synchronous job inside the caller-owned transaction.

    Upload persistence, staging and plan sealing happen before this function.
    The caller retains its audit/recovery/lock boundary around this final
    set-based mutation. No commit is issued here.
    """

    from import_dashboard_data import execute_staged_import

    job = get_import_job(connection, job_key, user_workspace_key, workspace_key)
    if job["status"] == "succeeded":
        stored = job.get("result") if isinstance(job.get("result"), dict) else {}
        result = stored.get("importResult") if isinstance(stored, dict) else None
        if not isinstance(result, dict):
            raise ImportRuntimeConflict(
                "导入任务已完成，但持久回执缺失",
                {"jobKey": job_key},
            )
        return dict(result), True
    assert_import_merge_allowed(job)
    schema_change = import_job_replace_schema_change(job)
    already_confirmed = import_job_replace_schema_is_confirmed(job)
    if schema_change and not confirm_replace_schema and not already_confirmed:
        raise ImportRuntimeConflict(
            "替换整表字段发生变化，必须显式确认字段结构覆盖",
            {
                "jobKey": job_key,
                "code": "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED",
                "schemaChange": schema_change,
            },
        )
    if job["status"] != "committing":
        raise ImportRuntimeConflict(
            "持久导入任务不在可提交状态",
            {"jobKey": job_key, "status": job["status"]},
        )
    if not bool(getattr(connection, "in_transaction", False)):
        raise RuntimeError("持久导入提交必须位于调用方事务内")
    if schema_change and confirm_replace_schema:
        job = mark_import_job_replace_schema_confirmed(connection, job)
        already_confirmed = True
    if schema_change and not already_confirmed:
        assert_import_job_replace_schema_confirmed(job)
    sealed_digest = str(job.get("planDigest") or "")
    supplied_digest = str(plan_digest or "")
    if not supplied_digest or supplied_digest != sealed_digest:
        raise ImportRuntimeConflict(
            "导入计划摘要不匹配，请重新准备导入",
            {"jobKey": job_key, "code": "IMPORT_PREVIEW_STALE"},
        )
    upload = get_upload(
        connection,
        str(job["uploadToken"]),
        user_workspace_key,
        workspace_key,
        allow_expired=True,
        project_root=project_root,
    )
    staging = upload.get("staging") if isinstance(upload.get("staging"), dict) else {}
    if staging.get("status") != "ready" or not table_exists(connection, str(job["stagingTable"])):
        raise ImportRuntimeConflict(
            "持久导入暂存数据不存在或已失效",
            {"jobKey": job_key},
        )
    if not import_job_plan_is_current(
        connection, job, upload,
        validate_target_revision=validate_target_revision,
        staging_error=ImportRuntimeConflict(
            "持久导入暂存摘要缺失或不一致",
            {"jobKey": job_key, "code": "IMPORT_STAGING_DIGEST_MISMATCH"},
        ),
    ):
        raise ImportRuntimeConflict(
            "目标数据在导入计划后已变化，请重新执行导入",
            {"jobKey": job_key, "code": "IMPORT_PREVIEW_STALE"},
        )
    result = execute_staged_import(
        connection,
        staging_table=str(job["stagingTable"]),
        filename=str(upload["filename"]),
        action=str(job["action"]),
        table_key=str(job["tableKey"]),
        unique_fields=list(job["uniqueFields"]),
        conflict_rule=str(job["conflictRule"]),
        source=source,
        request_key=request_key,
        include_recommendations=include_recommendations,
        confirm_replace_schema=bool(schema_change and already_confirmed),
        merge_recovery_ready=merge_recovery_ready(job, recovery_snapshot, request_key=request_key),
    )
    record_import_job_success(
        connection,
        job,
        {"importResult": result},
        recovery_snapshot=dict(recovery_snapshot or {}) or None,
        warnings=[str(item) for item in staging.get("warnings") or []],
        audit=dict(audit or {}),
        postprocess_completed=include_recommendations,
    )
    return result, False


def complete_synchronous_import_postprocess(
    connection: Any,
    *,
    user_workspace_key: str,
    workspace_key: str,
    job_key: str,
) -> tuple[dict[str, Any], list[str]]:
    """Run rebuildable recommendations after the business/audit commit."""

    from import_dashboard_data import build_post_import_recommendations

    job = get_import_job(connection, job_key, user_workspace_key, workspace_key)
    stored = dict(job.get("result") or {})
    result = dict(stored.get("importResult") or {})
    if job["status"] != "succeeded" or not result:
        return result, []
    postprocess = stored.get("postprocess") if isinstance(stored.get("postprocess"), dict) else {}
    if postprocess.get("status") == "completed":
        return result, [str(item) for item in stored.get("warnings") or []]
    warnings = [str(item) for item in stored.get("warnings") or []]

    def persist_postprocess(import_result: dict[str, Any], state: dict[str, Any]) -> None:
        update_import_job(
            connection,
            job_key,
            user_workspace_key,
            workspace_key,
            result={
                **stored,
                "importResult": import_result,
                "postprocess": state,
                "warnings": warnings,
            },
        )
        connection.commit()

    try:
        recommendations = build_post_import_recommendations(connection, str(result["tableKey"]))
        enriched_result = {**result, "postImportRecommendations": recommendations}
        persist_postprocess(enriched_result, {"status": "completed", "updatedAt": now_text()})
        return enriched_result, warnings
    except Exception as error:
        # Roll back only the derived changes and their receipt. The source data
        # and audit were committed before this post-process transaction began.
        if connection.in_transaction:
            connection.rollback()
        warning = f"数据已导入，但派生语义与推荐刷新失败：{error}"
        warnings.append(warning)
        persist_postprocess(result, {"status": "failed", "updatedAt": now_text(), "message": str(error)})
        return result, warnings


def interrupted_job(job: Mapping[str, Any]) -> bool:
    return str(job.get("status") or "") in IMPORT_ACTIVE_STATUSES and str(job.get("workerInstance") or "") != PROCESS_INSTANCE_KEY
