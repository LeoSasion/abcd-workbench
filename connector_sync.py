import json
import hashlib
import hmac
import os
import re
import sqlite3
import stat
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

from deterministic_json import compact_sorted_json
from safe_file_runtime import TrustedDirectory, TrustedPathError, stat_metadata_is_link_like

from import_dashboard_data import (
    assert_generic_import_target_writable,
)
from import_job_runtime import (
    complete_synchronous_import_postprocess,
    commit_synchronous_import_job,
    fail_synchronous_import_job,
    find_import_job_for_request,
    import_needs_recovery,
    prepare_synchronous_import_job,
)
from import_job_schema import IMPORT_EXECUTION_JOB_TABLE
from stored_json import decode_json_object_or_empty
from sqlite_helpers import quote_identifier, table_exists
from storage_engine import workspace_store
from tabular_file_utils import TABULAR_IMPORT_SUFFIXES
from workspace_database import WorkspaceDatabaseConnection, engine_identity_column_sql
from workspace_paths import WORKSPACES_DIRECTORY_NAME, WORKSPACE_KEY_PATTERN


ROOT = Path(__file__).resolve().parent
CONNECTOR_TABLE = "数据连接器"
FILE_CONNECTOR_TYPE = "file"
PAUSED_CONNECTOR_TYPES = ("api", "erp", "database")
VALID_CONNECTOR_TYPES = {FILE_CONNECTOR_TYPE, *PAUSED_CONNECTOR_TYPES}
VALID_CONNECTOR_STATUSES = {"draft", "active", "paused"}
VALID_SYNC_MODES = {"auto", "create", "merge", "append", "replace"}
ALLOWED_DIRS_ENV = "BI_CONNECTOR_ALLOWED_DIRS"
CONNECTOR_FILE_ROOT_NAME = ".connector-files"
CONNECTOR_SNAPSHOT_DIRECTORY_PATTERN = re.compile(r"^\.connector-snapshot-[0-9a-f]{32}$")
CONNECTOR_SNAPSHOT_TTL_SECONDS = 6 * 60 * 60
CONNECTOR_EXECUTOR_PAUSED = "CONNECTOR_EXECUTOR_PAUSED"
CONNECTOR_SCHEDULING_PAUSED = "CONNECTOR_SCHEDULING_PAUSED"
CONNECTOR_NOT_ACTIVE = "CONNECTOR_NOT_ACTIVE"
HISTORICAL_CONNECTOR_COLUMNS = (
    "连接器键",
    "连接器名称",
    "连接器类型",
    "提供方",
    "状态",
    "配置JSON",
    "调度JSON",
    "最近同步时间",
    "排序",
    "创建时间",
    "更新时间",
)


class ConnectorCapabilityError(ValueError):
    def __init__(self, message: str, code: str, connector_type: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.connector_type = connector_type

    def payload(self) -> dict[str, str]:
        return {"error": str(self), "code": self.code, "connectorType": self.connector_type}


def validate_connector_metadata(
    connector_key: str,
    *,
    name: object,
    connector_type: object,
    status: object,
) -> list[str]:
    """Check persisted metadata, including kinds with paused executors."""
    errors: list[str] = []
    if not str(name or "").strip():
        errors.append(f"连接器名称为空：{connector_key}")
    if connector_type not in VALID_CONNECTOR_TYPES:
        errors.append(f"连接器类型无效：{connector_key} -> {connector_type}")
    if status not in VALID_CONNECTOR_STATUSES:
        errors.append(f"连接器状态无效：{connector_key} -> {status}")
    return errors


def connector_capabilities(connector_type: str, status: str = "active") -> dict[str, Any]:
    normalized_type = str(connector_type or "").strip().lower()
    normalized_status = str(status or "").strip().lower()
    if normalized_type != FILE_CONNECTOR_TYPE:
        return {
            "configurable": False,
            "executable": False,
            "scheduling": False,
            "code": CONNECTOR_EXECUTOR_PAUSED,
            "reason": "执行器暂停，仅保留历史配置",
        }
    executable = normalized_status == "active"
    return {
        "configurable": True,
        "executable": executable,
        "scheduling": False,
        "code": "" if executable else CONNECTOR_NOT_ACTIVE,
        "reason": "" if executable else "文件连接器未启用，不能执行同步",
    }


def assert_connector_save_allowed(connector_type: str, schedule: dict[str, Any]) -> None:
    normalized_type = str(connector_type or "").strip().lower()
    if normalized_type != FILE_CONNECTOR_TYPE:
        raise ConnectorCapabilityError(
            f"{normalized_type or '未知'} 连接器执行器已暂停；历史配置仅支持查看和删除。",
            CONNECTOR_EXECUTOR_PAUSED,
            normalized_type,
        )
    schedule_mode = str(schedule.get("mode") or "manual").strip().lower()
    if schedule_mode != "manual":
        raise ConnectorCapabilityError(
            "连接器当前只支持手动同步，不能保存定时计划。",
            CONNECTOR_SCHEDULING_PAUSED,
            normalized_type,
        )


def read_connector_edit_metadata(
    connection: sqlite3.Connection, connector_key: str, *, with_sort: bool = False,
) -> sqlite3.Row | None:
    """Read existing settings metadata and enforce the historical edit guard."""
    columns = '"创建时间", "排序", "连接器类型"' if with_sort else '"创建时间", "连接器类型"'
    row = connection.execute(
        f'SELECT {columns} FROM {quote_identifier(CONNECTOR_TABLE)} WHERE "连接器键" = ?',
        (connector_key,),
    ).fetchone()
    existing_type = str(row["连接器类型"] or "").strip().lower() if row else ""
    if existing_type and existing_type != FILE_CONNECTOR_TYPE:
        raise ConnectorCapabilityError(
            f"{existing_type} 历史连接器是只读记录，只支持查看和显式删除。",
            CONNECTOR_EXECUTOR_PAUSED,
            existing_type,
        )
    return row


def _normalized_historical_value(column: str, value: Any) -> Any:
    if column in {"配置JSON", "调度JSON"}:
        try:
            return compact_sorted_json(json.loads(str(value or "{}")))
        except json.JSONDecodeError:
            return str(value or "")
    if column == "排序":
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return value
    return "" if value is None else str(value)


def assert_connector_restore_allowed(connection: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    existing_rows: dict[str, dict[str, Any]] = {}
    if table_exists(connection, CONNECTOR_TABLE):
        selected = connection.execute(
            f"SELECT {', '.join(quote_identifier(column) for column in HISTORICAL_CONNECTOR_COLUMNS)} "
            f"FROM {quote_identifier(CONNECTOR_TABLE)}"
        ).fetchall()
        existing_rows = {
            str(row["连接器键"] or ""): {column: row[column] for column in HISTORICAL_CONNECTOR_COLUMNS}
            for row in selected
        }
    incoming_rows = {str(row.get("连接器键") or ""): row for row in rows}

    for connector_key, incoming in incoming_rows.items():
        incoming_type = str(incoming.get("连接器类型") or "").strip().lower()
        existing = existing_rows.get(connector_key)
        if incoming_type != FILE_CONNECTOR_TYPE and (
            not existing or str(existing.get("连接器类型") or "").strip().lower() == FILE_CONNECTOR_TYPE
        ):
            raise ConnectorCapabilityError(
                f"配置恢复不能新建或转换为 {incoming_type or '未知'} 历史连接器。",
                CONNECTOR_EXECUTOR_PAUSED,
                incoming_type,
            )

    for connector_key, existing in existing_rows.items():
        existing_type = str(existing.get("连接器类型") or "").strip().lower()
        if existing_type == FILE_CONNECTOR_TYPE:
            continue
        incoming = incoming_rows.get(connector_key)
        unchanged = incoming is not None and all(
            _normalized_historical_value(column, incoming.get(column))
            == _normalized_historical_value(column, existing.get(column))
            for column in HISTORICAL_CONNECTOR_COLUMNS
        )
        if not unchanged:
            raise ConnectorCapabilityError(
                f"配置恢复不能修改或移除只读的 {existing_type} 历史连接器：{connector_key}",
                CONNECTOR_EXECUTOR_PAUSED,
                existing_type,
            )


def configured_allowed_dirs(project_root: Path = ROOT) -> list[Path]:
    """Return connector base directories; every file still needs a scope suffix."""

    roots = [Path(project_root) / WORKSPACES_DIRECTORY_NAME / CONNECTOR_FILE_ROOT_NAME]
    raw_value = os.environ.get(ALLOWED_DIRS_ENV, "")
    for item in raw_value.split(os.pathsep):
        text = item.strip()
        if text:
            roots.append(Path(text).expanduser())
    resolved: list[Path] = []
    for root in roots:
        try:
            resolved.append(Path(os.path.abspath(root)))
        except OSError:
            continue
    return resolved


def _path_lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ValueError(f"无法安全验证文件连接器路径：{path}") from error


def _is_link_like(path: Path) -> bool:
    """Detect symlinks and every Windows reparse-point flavor without following it."""

    metadata = _path_lstat(path)
    if metadata is None:
        return False
    if stat_metadata_is_link_like(metadata):
        return True
    is_junction = getattr(path, "is_junction", None)
    try:
        return bool(callable(is_junction) and is_junction())
    except OSError as error:
        raise ValueError(f"无法安全验证文件连接器路径：{path}") from error


def _assert_link_free_path(path: Path, root: Path, message: str) -> None:
    lexical_path = Path(os.path.abspath(path))
    lexical_root = Path(os.path.abspath(root))
    if not is_path_under(lexical_path, lexical_root):
        raise ValueError(message)
    current = lexical_root
    candidates = [current]
    for part in lexical_path.relative_to(lexical_root).parts:
        current = current / part
        candidates.append(current)
    if any(_is_link_like(candidate) for candidate in candidates):
        raise ValueError(message)


def _file_identity(metadata: os.stat_result) -> tuple[int, int]:
    identity = (int(metadata.st_dev), int(metadata.st_ino))
    if identity[1] == 0:
        raise ValueError("文件连接器无法验证源文件唯一身份")
    return identity


def _assert_regular_single_link_file(path: Path, metadata: os.stat_result) -> None:
    if stat_metadata_is_link_like(metadata):
        raise ValueError(f"文件连接器路径包含不安全链接：{path}")
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError(f"连接器路径不是普通文件：{path}")
    if int(metadata.st_nlink) != 1:
        raise ValueError(f"文件连接器拒绝具有多个目录项的 hard link：{path}")


def _file_state(metadata: os.stat_result) -> tuple[int, int, int, int, int, int]:
    device, inode = _file_identity(metadata)
    return (
        device,
        inode,
        int(metadata.st_size),
        int(metadata.st_mtime_ns),
        int(metadata.st_ctime_ns),
        int(metadata.st_nlink),
    )


def _descriptor_content_digest(descriptor: int, expected_size: int, label: str) -> str:
    try:
        os.lseek(descriptor, 0, os.SEEK_SET)
    except OSError as error:
        raise ValueError(f"无法重新验证{label}") from error
    digest = hashlib.sha256()
    remaining = int(expected_size)
    while remaining:
        try:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
        except OSError as error:
            raise ValueError(f"读取{label}失败") from error
        if not chunk:
            raise ValueError(f"{label}在读取期间发生变化")
        digest.update(chunk)
        remaining -= len(chunk)
    try:
        extra = os.read(descriptor, 1)
    except OSError as error:
        raise ValueError(f"读取{label}失败") from error
    if extra:
        raise ValueError(f"{label}在读取期间发生变化")
    return digest.hexdigest()


def _connector_snapshot_content_digest(snapshot_path: Path) -> str:
    flags = os.O_RDONLY | int(getattr(os, "O_BINARY", 0)) | int(getattr(os, "O_CLOEXEC", 0))
    flags |= int(getattr(os, "O_NOFOLLOW", 0))
    try:
        descriptor = os.open(snapshot_path, flags)
    except OSError as error:
        raise ValueError("文件连接器临时快照无法安全打开") from error
    try:
        before = os.fstat(descriptor)
        _assert_regular_single_link_file(snapshot_path, before)
        current = _path_lstat(snapshot_path)
        if current is None or _file_identity(before) != _file_identity(current):
            raise ValueError("文件连接器临时快照在校验期间被替换")
        digest = _descriptor_content_digest(descriptor, int(before.st_size), "文件连接器临时快照")
        after = os.fstat(descriptor)
        current = _path_lstat(snapshot_path)
        if current is not None:
            _assert_regular_single_link_file(snapshot_path, current)
        if (
            current is None
            or _file_state(before) != _file_state(after)
            or _file_identity(after) != _file_identity(current)
            or int(after.st_size) != int(current.st_size)
            or int(after.st_nlink) != int(current.st_nlink)
        ):
            raise ValueError("文件连接器临时快照在校验期间发生变化")
        return digest
    finally:
        os.close(descriptor)


def _assert_connector_snapshot_digest(snapshot_path: Path, expected_digest: str) -> None:
    actual = _connector_snapshot_content_digest(snapshot_path)
    if not hmac.compare_digest(str(expected_digest or ""), actual):
        raise ValueError("文件连接器临时快照内容摘要不一致")


def _validated_connector_scope_key(value: str, label: str) -> str:
    key = str(value or "").strip().lower()
    if not WORKSPACE_KEY_PATTERN.fullmatch(key):
        raise ValueError(f"{label}格式错误")
    return key


def connector_scope_allowed_dirs(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> list[Path]:
    """Bind every connector base directory to one user/workspace pair."""

    user_key = _validated_connector_scope_key(user_workspace_key, "用户工作区键")
    scope_key = _validated_connector_scope_key(workspace_key, "沙盒工作区键")
    scoped: list[Path] = []
    trusted_project_root = Path(os.path.abspath(project_root))
    for base in configured_allowed_dirs(project_root):
        lexical_base = Path(os.path.abspath(base))
        ancestor_root = (
            trusted_project_root
            if is_path_under(lexical_base, trusted_project_root)
            else Path(lexical_base.anchor)
        )
        _assert_link_free_path(
            lexical_base,
            ancestor_root,
            "文件连接器允许目录包含不安全链接",
        )
        user_root = base / user_key
        scope_root = user_root / scope_key
        _assert_link_free_path(scope_root, base, "文件连接器作用域目录包含不安全链接")
        resolved_base = base.resolve(strict=False)
        resolved_scope = scope_root.resolve(strict=False)
        if resolved_scope.parent.parent != resolved_base:
            raise ValueError("文件连接器作用域目录越界")
        _assert_link_free_path(scope_root, base, "文件连接器作用域目录包含不安全链接")
        scoped.append(scope_root)
    return scoped


def is_path_under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def ensure_connector_table(connection: sqlite3.Connection) -> None:
    connector_identity = engine_identity_column_sql(connection, CONNECTOR_TABLE)
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {quote_identifier(CONNECTOR_TABLE)} (
            "id" {connector_identity},
            "连接器键" TEXT NOT NULL UNIQUE,
            "连接器名称" TEXT NOT NULL,
            "连接器类型" TEXT NOT NULL,
            "提供方" TEXT NOT NULL DEFAULT '',
            "状态" TEXT NOT NULL DEFAULT 'draft',
            "配置JSON" TEXT NOT NULL DEFAULT '{{}}',
            "调度JSON" TEXT NOT NULL DEFAULT '{{}}',
            "最近同步时间" TEXT NOT NULL DEFAULT '',
            "排序" INTEGER NOT NULL DEFAULT 0,
            "创建时间" TEXT NOT NULL,
            "更新时间" TEXT NOT NULL
        )
        """
    )


def upsert_connector_settings(
    connection: sqlite3.Connection,
    connector_key: str,
    *,
    name: str,
    connector_type: str,
    provider: str,
    status: str,
    config: dict[str, Any],
    schedule: dict[str, Any],
    sort: int,
    created_at: str,
    updated_at: str,
) -> None:
    """Persist connector settings within the caller's audited mutation."""
    connection.execute(
        f"""
        INSERT INTO {quote_identifier(CONNECTOR_TABLE)}
        ("连接器键", "连接器名称", "连接器类型", "提供方", "状态",
         "配置JSON", "调度JSON", "最近同步时间", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)
        ON CONFLICT("连接器键") DO UPDATE SET
            "连接器名称" = excluded."连接器名称",
            "连接器类型" = excluded."连接器类型",
            "提供方" = excluded."提供方",
            "状态" = excluded."状态",
            "配置JSON" = excluded."配置JSON",
            "调度JSON" = excluded."调度JSON",
            "排序" = excluded."排序",
            "更新时间" = excluded."更新时间"
        """,
        (
            connector_key,
            name,
            connector_type,
            provider,
            status,
            json.dumps(config, ensure_ascii=False, separators=(",", ":")),
            json.dumps(schedule, ensure_ascii=False, separators=(",", ":")),
            sort,
            created_at,
            updated_at,
        ),
    )


def read_connector_delete_key(
    connection: sqlite3.Connection, connector_ref: str, *, match_name: bool = False,
) -> str | None:
    """Find the deletion target without reading its private configuration."""
    condition = '"连接器键" = ?'
    params = (connector_ref,)
    if match_name:
        condition += ' OR "连接器名称" = ?'
        params += (connector_ref,)
    row = connection.execute(
        f'SELECT "连接器键" FROM {quote_identifier(CONNECTOR_TABLE)} WHERE {condition}',
        params,
    ).fetchone()
    return str(row["连接器键"]) if row else None


def delete_connector_settings(connection: sqlite3.Connection, connector_key: str) -> int:
    return connection.execute(
        f'DELETE FROM {quote_identifier(CONNECTOR_TABLE)} WHERE "连接器键" = ?', (connector_key,),
    ).rowcount


def connector_row_to_dict(
    row: sqlite3.Row,
    *,
    decode_json_object: Callable[[Any], dict[str, Any]] = decode_json_object_or_empty,
) -> dict[str, Any]:
    connector = {
        "id": row["id"],
        "connectorKey": row["连接器键"],
        "name": row["连接器名称"],
        "type": row["连接器类型"],
        "provider": row["提供方"],
        "status": row["状态"],
        "config": decode_json_object(row["配置JSON"]),
        "schedule": decode_json_object(row["调度JSON"]),
        "lastSyncAt": row["最近同步时间"],
        "sort": row["排序"],
        "createdAt": row["创建时间"],
        "updatedAt": row["更新时间"],
    }
    connector["capabilities"] = connector_capabilities(connector["type"], connector["status"])
    return connector


_CONNECTOR_ROW_SELECT = (
    'SELECT "id", "连接器键", "连接器名称", "连接器类型", "提供方", "状态", '
    '"配置JSON", "调度JSON", "最近同步时间", "排序", "创建时间", "更新时间" '
    f'FROM {quote_identifier(CONNECTOR_TABLE)}'
)


def read_connector_catalog(
    connection: sqlite3.Connection,
    *,
    decode_json_object: Callable[[Any], dict[str, Any]] = decode_json_object_or_empty,
) -> list[dict[str, Any]]:
    """Read connector settings in catalog order from an existing table."""
    rows = connection.execute(f'{_CONNECTOR_ROW_SELECT} ORDER BY "排序", "id"').fetchall()
    return [connector_row_to_dict(row, decode_json_object=decode_json_object) for row in rows]


def load_connector(connection: sqlite3.Connection, connector_ref: str) -> dict[str, Any]:
    ensure_connector_table(connection)
    row = connection.execute(
        f'{_CONNECTOR_ROW_SELECT} WHERE "连接器键" = ? OR "连接器名称" = ? ORDER BY "id" LIMIT 1',
        (connector_ref, connector_ref),
    ).fetchone()
    if not row:
        raise ValueError(f"未找到连接器：{connector_ref}")
    return connector_row_to_dict(row)


def resolve_file_path(
    value: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
    project_root: Path = ROOT,
) -> Path:
    text = str(value or "").strip()
    if not text:
        raise ValueError("文件连接器缺少文件路径。请在接口地址/文件目录中填写 CSV 或 Excel 工作簿路径。")
    allowed_dirs = connector_scope_allowed_dirs(project_root, user_workspace_key, workspace_key)
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = allowed_dirs[0] / path
    lexical_path = Path(os.path.abspath(path))
    lexical_root = next(
        (
            Path(os.path.abspath(root))
            for root in allowed_dirs
            if is_path_under(lexical_path, Path(os.path.abspath(root)))
        ),
        None,
    )
    if lexical_root is None:
        resolved = path.resolve(strict=False)
        allowed_hint = "、".join(str(root) for root in allowed_dirs)
        raise ValueError(
            f"文件连接器路径不属于当前 userWorkspaceKey/workspaceKey：{resolved}。"
            f"当前作用域目录：{allowed_hint}。如需外部目录，请在 {ALLOWED_DIRS_ENV} 中配置基目录，"
            "并把文件放入其 userWorkspaceKey/workspaceKey 子目录。"
        )
    _assert_link_free_path(lexical_path, lexical_root, "文件连接器路径包含不安全链接")
    resolved = path.resolve(strict=False)
    resolved_allowed_dirs = [root.resolve(strict=False) for root in allowed_dirs]
    allowed_root = next((root for root in resolved_allowed_dirs if is_path_under(resolved, root)), None)
    if allowed_root is None:
        raise ValueError("文件连接器路径经过链接后越出当前工作区作用域")
    _assert_link_free_path(lexical_path, lexical_root, "文件连接器路径包含不安全链接")
    return resolved


def read_connector_file(
    config: dict[str, Any],
    *,
    user_workspace_key: str,
    workspace_key: str,
    project_root: Path = ROOT,
) -> Path:
    raw_path = config.get("filePath") or config.get("path") or config.get("endpoint")
    file_path = resolve_file_path(
        str(raw_path or ""),
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        project_root=project_root,
    )
    metadata = _path_lstat(file_path)
    if metadata is None:
        raise ValueError(f"连接器文件不存在：{file_path}")
    _assert_regular_single_link_file(file_path, metadata)
    if file_path.suffix.lower() not in TABULAR_IMPORT_SUFFIXES:
        raise ValueError("文件连接器只支持 CSV、XLS、XLSX、XLSM 或 XLSB。")
    return file_path


def _open_verified_connector_file(
    file_path: Path,
    *,
    user_workspace_key: str,
    workspace_key: str,
    project_root: Path,
) -> tuple[int, os.stat_result, TrustedDirectory]:
    initial_roots = connector_scope_allowed_dirs(project_root, user_workspace_key, workspace_key)
    initial_resolved = file_path.resolve(strict=False)
    initial_root = next(
        (root for root in initial_roots if is_path_under(initial_resolved, root.resolve(strict=False))),
        None,
    )
    if initial_root is None:
        raise ValueError(f"文件连接器源文件不属于当前工作区作用域：{file_path}")
    initial_root_metadata = _path_lstat(initial_root)
    if (
        initial_root_metadata is None
        or stat_metadata_is_link_like(initial_root_metadata)
        or not stat.S_ISDIR(initial_root_metadata.st_mode)
    ):
        raise ValueError(f"文件连接器作用域目录不安全：{initial_root}")
    initial_root_identity = _file_identity(initial_root_metadata)
    initial_resolved_root = initial_root.resolve(strict=True)
    initial_base = initial_root.parent.parent
    initial_base_metadata = _path_lstat(initial_base)
    if (
        initial_base_metadata is None
        or stat_metadata_is_link_like(initial_base_metadata)
        or not stat.S_ISDIR(initial_base_metadata.st_mode)
    ):
        raise ValueError(f"文件连接器允许目录不安全：{initial_base}")
    initial_base_identity = _file_identity(initial_base_metadata)
    initial_resolved_base = initial_base.resolve(strict=True)
    source_parent = file_path.parent
    source_parent_metadata = _path_lstat(source_parent)
    if source_parent_metadata is None or not stat.S_ISDIR(source_parent_metadata.st_mode):
        raise ValueError(f"文件连接器源文件父目录不安全：{source_parent}")
    trusted_project_root = Path(os.path.abspath(project_root))
    trusted_anchor = trusted_project_root if is_path_under(initial_base, trusted_project_root) else initial_base
    try:
        source_directory = TrustedDirectory(
            source_parent,
            expected_identity=_file_identity(source_parent_metadata),
            trusted_anchor=trusted_anchor,
        )
        descriptor = source_directory.open_file(file_path.name)
    except (OSError, TrustedPathError) as error:
        raise ValueError(f"无法安全打开文件连接器源文件：{file_path}") from error
    try:
        opened = os.fstat(descriptor)
        _assert_regular_single_link_file(file_path, opened)
        current = _path_lstat(file_path)
        if current is None:
            raise ValueError(f"文件连接器源文件在打开期间消失：{file_path}")
        _assert_regular_single_link_file(file_path, current)
        if _file_identity(opened) != _file_identity(current):
            raise ValueError(f"文件连接器源文件在打开期间被替换：{file_path}")
        rechecked_roots = connector_scope_allowed_dirs(project_root, user_workspace_key, workspace_key)
        rechecked_root = next(
            (
                root
                for root in rechecked_roots
                if Path(os.path.abspath(root)) == Path(os.path.abspath(initial_root))
            ),
            None,
        )
        if rechecked_root is None:
            raise ValueError("文件连接器允许目录在打开期间发生变化")
        rechecked_metadata = _path_lstat(rechecked_root)
        rechecked_base = rechecked_root.parent.parent
        rechecked_base_metadata = _path_lstat(rechecked_base)
        if (
            rechecked_metadata is None
            or rechecked_base_metadata is None
            or stat_metadata_is_link_like(rechecked_metadata)
            or stat_metadata_is_link_like(rechecked_base_metadata)
            or not stat.S_ISDIR(rechecked_metadata.st_mode)
            or not stat.S_ISDIR(rechecked_base_metadata.st_mode)
            or _file_identity(rechecked_metadata) != initial_root_identity
            or _file_identity(rechecked_base_metadata) != initial_base_identity
            or rechecked_root.resolve(strict=True) != initial_resolved_root
            or rechecked_base.resolve(strict=True) != initial_resolved_base
        ):
            raise ValueError("文件连接器允许目录在打开期间发生变化")
        resolved_roots = [root.resolve(strict=False) for root in rechecked_roots]
        revalidated = file_path.resolve(strict=False)
        revalidated_root = next((root for root in resolved_roots if is_path_under(revalidated, root)), None)
        if revalidated_root is None:
            raise ValueError(f"文件连接器源文件在校验期间越出工作区作用域：{file_path}")
        _assert_link_free_path(
            revalidated,
            revalidated_root,
            f"文件连接器源文件在校验期间包含不安全链接：{file_path}",
        )
        current = _path_lstat(revalidated)
        if current is None or _file_identity(opened) != _file_identity(current):
            raise ValueError(f"文件连接器源文件在校验期间被替换：{file_path}")
        _assert_regular_single_link_file(revalidated, current)
        return descriptor, opened, source_directory
    except BaseException:
        os.close(descriptor)
        source_directory.close()
        raise


def _ensure_private_snapshot_root(project_root: Path, user_workspace_key: str, workspace_key: str) -> Path:
    user_key = _validated_connector_scope_key(user_workspace_key, "用户工作区键")
    scope_key = _validated_connector_scope_key(workspace_key, "沙盒工作区键")
    trusted_root = Path(os.path.abspath(project_root))
    current = trusted_root
    for part in ("tmp", "connector-snapshots", user_key, scope_key):
        current = current / part
        metadata = _path_lstat(current)
        if metadata is None:
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                metadata = _path_lstat(current)
            else:
                metadata = _path_lstat(current)
        if metadata is None or stat_metadata_is_link_like(metadata) or not stat.S_ISDIR(metadata.st_mode):
            raise ValueError(f"文件连接器临时快照目录不安全：{current}")
    _assert_link_free_path(current, trusted_root, f"文件连接器临时快照目录不安全：{current}")
    return current


def _cleanup_expired_connector_snapshots(snapshot_root: TrustedDirectory) -> int:
    """Reclaim strictly shaped crash leftovers without following untrusted paths."""

    cutoff = (datetime.now() - timedelta(seconds=CONNECTOR_SNAPSHOT_TTL_SECONDS)).timestamp()
    removed = 0
    for name in snapshot_root.list_names():
        if not CONNECTOR_SNAPSHOT_DIRECTORY_PATTERN.fullmatch(name):
            continue
        child_path = snapshot_root.path / name
        metadata = _path_lstat(child_path)
        if (
            metadata is None
            or stat_metadata_is_link_like(metadata)
            or not stat.S_ISDIR(metadata.st_mode)
            or max(float(metadata.st_mtime), float(metadata.st_ctime)) > cutoff
        ):
            continue
        child: TrustedDirectory | None = None
        descriptor = -1
        try:
            child = TrustedDirectory(
                child_path,
                expected_identity=_file_identity(metadata),
                trusted_anchor=snapshot_root.path,
            )
            entries = child.list_names()
            if len(entries) > 1:
                continue
            if entries:
                descriptor = child.open_file(entries[0])
                file_metadata = os.fstat(descriptor)
                if max(float(file_metadata.st_mtime), float(file_metadata.st_ctime)) > cutoff:
                    continue
                child.discard_file(descriptor, entries[0])
                descriptor = -1
            snapshot_root.remove_directory(name, child)
            child = None
            removed += 1
        except (FileNotFoundError, OSError, TrustedPathError):
            # A concurrently changed, non-regular, or non-empty entry is never followed.
            pass
        finally:
            if descriptor >= 0:
                os.close(descriptor)
            if child is not None:
                child.close()
    return removed


@contextmanager
def _connector_file_snapshot(
    config: dict[str, Any],
    *,
    user_workspace_key: str,
    workspace_key: str,
    project_root: Path = ROOT,
) -> Iterator[tuple[Path, str]]:
    """Seal one verified source descriptor into a private, double-scoped snapshot."""

    file_path = read_connector_file(
        config,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        project_root=project_root,
    )
    descriptor, before, source_directory = _open_verified_connector_file(
        file_path,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        project_root=project_root,
    )
    snapshot_root = _ensure_private_snapshot_root(project_root, user_workspace_key, workspace_key)
    snapshot_root_metadata = _path_lstat(snapshot_root)
    if snapshot_root_metadata is None:
        os.close(descriptor)
        source_directory.close()
        raise ValueError("文件连接器临时快照目录不存在")
    snapshot_directory: TrustedDirectory | None = None
    temporary_directory: TrustedDirectory | None = None
    snapshot_descriptor = -1
    temporary_name = f".connector-snapshot-{uuid.uuid4().hex}"
    snapshot_name = file_path.name
    try:
        snapshot_directory = TrustedDirectory(
            snapshot_root,
            expected_identity=_file_identity(snapshot_root_metadata),
            trusted_anchor=Path(os.path.abspath(project_root)),
        )
        _cleanup_expired_connector_snapshots(snapshot_directory)
        temporary_directory = snapshot_directory.create_directory(temporary_name)
        snapshot_path = snapshot_root / temporary_name / snapshot_name
        snapshot_descriptor = temporary_directory.create_file(snapshot_name)
        try:
            remaining = int(before.st_size)
            source_digest = hashlib.sha256()
            try:
                os.lseek(descriptor, 0, os.SEEK_SET)
            except OSError as error:
                raise ValueError(f"无法读取文件连接器源文件：{file_path}") from error
            while remaining:
                try:
                    chunk = os.read(descriptor, min(1024 * 1024, remaining))
                except OSError as error:
                    raise ValueError(f"读取文件连接器源文件失败：{file_path}") from error
                if not chunk:
                    raise ValueError(f"文件连接器源文件在快照期间发生变化：{file_path}")
                offset = 0
                while offset < len(chunk):
                    written = os.write(snapshot_descriptor, chunk[offset:])
                    if written <= 0:
                        raise ValueError("文件连接器临时快照写入失败")
                    offset += written
                source_digest.update(chunk)
                remaining -= len(chunk)
            if os.read(descriptor, 1):
                raise ValueError(f"文件连接器源文件在快照期间发生变化：{file_path}")
            os.fsync(snapshot_descriptor)
            copied = os.fstat(descriptor)
            current = _path_lstat(file_path)
            if current is not None:
                _assert_regular_single_link_file(file_path, current)
            if (
                current is None
                or _file_state(before) != _file_state(copied)
                or _file_identity(copied) != _file_identity(current)
                or int(copied.st_size) != int(current.st_size)
                or int(copied.st_nlink) != int(current.st_nlink)
            ):
                raise ValueError(f"文件连接器源文件在快照期间发生变化：{file_path}")
            copied_digest = source_digest.hexdigest()
            verified_digest = _descriptor_content_digest(
                descriptor,
                int(before.st_size),
                "文件连接器源文件",
            )
            after = os.fstat(descriptor)
            current = _path_lstat(file_path)
            if current is not None:
                _assert_regular_single_link_file(file_path, current)
            if (
                not hmac.compare_digest(copied_digest, verified_digest)
                or current is None
                or _file_state(before) != _file_state(after)
                or _file_identity(after) != _file_identity(current)
                or int(after.st_size) != int(current.st_size)
                or int(after.st_nlink) != int(current.st_nlink)
            ):
                raise ValueError(f"文件连接器源文件在快照期间发生变化：{file_path}")
            snapshot_metadata = os.fstat(snapshot_descriptor)
            lexical_snapshot = _path_lstat(snapshot_path)
            if lexical_snapshot is None or _file_identity(snapshot_metadata) != _file_identity(lexical_snapshot):
                raise ValueError("文件连接器临时快照创建失败")
            _assert_regular_single_link_file(snapshot_path, snapshot_metadata)
            if int(snapshot_metadata.st_size) != int(before.st_size):
                raise ValueError("文件连接器临时快照大小不一致")
            if not hmac.compare_digest(
                _descriptor_content_digest(
                    snapshot_descriptor,
                    int(before.st_size),
                    "文件连接器临时快照",
                ),
                copied_digest,
            ):
                raise ValueError("文件连接器临时快照内容摘要不一致")
            snapshot_writer = snapshot_descriptor
            snapshot_descriptor = -1
            snapshot_descriptor = temporary_directory.seal_file_read_only(
                snapshot_writer,
                snapshot_name,
            )
            sealed_snapshot_metadata = os.fstat(snapshot_descriptor)
            sealed_snapshot_lexical = _path_lstat(snapshot_path)
            if (
                sealed_snapshot_lexical is None
                or _file_state(sealed_snapshot_metadata) != _file_state(snapshot_metadata)
                or _file_identity(sealed_snapshot_metadata) != _file_identity(sealed_snapshot_lexical)
                or not hmac.compare_digest(
                    _descriptor_content_digest(
                        snapshot_descriptor,
                        int(before.st_size),
                        "文件连接器临时快照",
                    ),
                    copied_digest,
                )
            ):
                raise ValueError("文件连接器临时快照在封存期间发生变化")
            yield snapshot_path, copied_digest
        finally:
            if snapshot_descriptor >= 0:
                temporary_directory.discard_file(snapshot_descriptor, snapshot_name)
                snapshot_descriptor = -1
    finally:
        if temporary_directory is not None:
            try:
                if snapshot_directory is not None:
                    snapshot_directory.remove_directory(temporary_name, temporary_directory)
                else:
                    temporary_directory.close()
            except (OSError, TrustedPathError):
                temporary_directory.close()
        if snapshot_directory is not None:
            snapshot_directory.close()
        os.close(descriptor)
        source_directory.close()


def list_value(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


def connector_import_request_key(request_key: str) -> str:
    candidate = f"{str(request_key or '').strip()}:import"
    return candidate if len(candidate) <= 200 else (
        f"connector-import-{hashlib.sha256(candidate.encode('utf-8')).hexdigest()}"
    )


def connector_sync_audit_details(
    connector_type: str, import_mode: str, recovery_snapshot: dict[str, Any] | None,
) -> dict[str, Any]:
    details = {"connectorType": connector_type, "importMode": import_mode}
    if recovery_snapshot:
        details["recoverySnapshotKey"] = recovery_snapshot["snapshotKey"]
        details["recoverySnapshotDigest"] = recovery_snapshot["manifestSha256"]
    return details


def prepare_connector_sync(
    connector_ref: str,
    *,
    connection: Any,
    request_key: str,
    user_workspace_key: str,
    workspace_key: str,
    project_root: Path = ROOT,
    import_engine: Any | None = None,
    allow_paused: bool = False,
) -> dict[str, Any]:
    """Persist and seal a file connector import before the audit transaction."""

    connector = load_connector(connection, connector_ref)
    connector_type = str(connector.get("type") or "")
    if connector_type != FILE_CONNECTOR_TYPE:
        raise ConnectorCapabilityError(
            f"{connector_type or '未知'} 连接器执行器已暂停；历史配置不能执行同步。",
            CONNECTOR_EXECUTOR_PAUSED,
            connector_type,
        )
    status = str(connector.get("status") or "")
    if status != "active" and not (status == "paused" and allow_paused):
        raise ConnectorCapabilityError(
            "文件连接器未启用，不能执行同步。",
            CONNECTOR_NOT_ACTIVE,
            connector_type,
        )
    config = connector.get("config") if isinstance(connector.get("config"), dict) else {}
    schedule = connector.get("schedule") if isinstance(connector.get("schedule"), dict) else {}
    mode = str(config.get("importMode") or schedule.get("importMode") or "create").strip() or "create"
    if mode not in VALID_SYNC_MODES:
        raise ValueError(f"不支持的同步导入方式：{mode}")
    target_table_key = str(
        config.get("targetTableKey")
        or schedule.get("targetTableKey")
        or config.get("tableKey")
        or ""
    ).strip()
    if mode == "auto":
        if target_table_key:
            raise ValueError("连接器已配置目标表，请明确选择 append、merge 或 replace。")
        mode = "create"
    if mode != "create":
        if not target_table_key:
            raise ValueError(f"{mode} 同步需要配置目标数据表。")
        assert_generic_import_target_writable(target_table_key)
    resolved_request_key = str(request_key or "").strip()
    if not resolved_request_key:
        raise ValueError("连接器同步必须提供 requestKey。")
    unique_fields = list_value(config.get("uniqueFields") or schedule.get("uniqueFields"))
    conflict_rule = str(config.get("conflictRule") or schedule.get("conflictRule") or "").strip()
    source = f"connector:{connector['connectorKey']}"
    import_request_key = connector_import_request_key(resolved_request_key)
    existing = (
        find_import_job_for_request(
            connection, import_request_key, user_workspace_key, workspace_key, ensure_tables_on_match=True,
        )
        if table_exists(connection, IMPORT_EXECUTION_JOB_TABLE)
        else None
    )
    if existing is not None:
        expected = {
            "execution": "direct",
            "action": mode,
            "tableKey": target_table_key,
            "uniqueFields": unique_fields,
            "conflictRule": conflict_rule,
            "source": source,
        }
        actual = {key: existing[key] for key in expected}
        if actual != expected:
            raise ValueError("requestKey 已用于不同的连接器同步意图。")
        if existing["status"] == "succeeded":
            return {
                "connectorKey": str(connector["connectorKey"]),
                "jobKey": str(existing["jobKey"]),
                "planDigest": str(existing.get("planDigest") or ""),
                "recoveryRequired": import_needs_recovery(existing),
                "action": mode,
                "source": source,
                "uploadDigest": "",
                "warnings": [],
            }
    engine = import_engine
    if engine is None:
        descriptor = getattr(connection, "descriptor", None)
        if descriptor is not None:
            engine = workspace_store(descriptor, project_root=project_root).import_engine()
    with _connector_file_snapshot(
        config,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        project_root=project_root,
    ) as sealed_snapshot:
        file_path, snapshot_digest = sealed_snapshot
        _assert_connector_snapshot_digest(file_path, snapshot_digest)
        job, upload, staging, _ = prepare_synchronous_import_job(
            connection,
            project_root=project_root,
            user_workspace_key=user_workspace_key,
            workspace_key=workspace_key,
            source_path=file_path,
            action=mode,
            table_key=target_table_key,
            unique_fields=unique_fields,
            conflict_rule=conflict_rule,
            request_key=import_request_key,
            import_engine=engine,
            source=source,
        )
        upload_digest = str(upload.get("sha256") or "")
        if not hmac.compare_digest(snapshot_digest, upload_digest):
            error = ValueError("文件连接器临时快照在导入期间发生变化")
            fail_synchronous_import_job(
                connection,
                str(job.get("jobKey") or ""),
                error,
                user_workspace_key=user_workspace_key,
                workspace_key=workspace_key,
                details={
                    "expectedSha256": snapshot_digest,
                    "actualSha256": upload_digest,
                },
            )
            raise error
    return {
        "connectorKey": str(connector["connectorKey"]),
        "jobKey": str(job["jobKey"]),
        "planDigest": str(job.get("planDigest") or ""),
        "recoveryRequired": import_needs_recovery(job),
        "action": mode,
        "source": source,
        "uploadDigest": str(upload["sha256"]),
        "warnings": [str(item) for item in staging.get("warnings") or []],
    }


def sync_connector(
    connector_ref: str,
    *,
    connection: WorkspaceDatabaseConnection,
    user_workspace_key: str,
    workspace_key: str,
    request_key: str = "",
    project_root: Path = ROOT,
    import_engine: Any | None = None,
    prepared: dict[str, Any] | None = None,
    recovery_snapshot: dict[str, Any] | None = None,
    allow_paused: bool = False,
) -> dict[str, Any]:
    normalized_user_key = str(user_workspace_key or "").strip()
    normalized_workspace_key = str(workspace_key or "").strip()
    if not normalized_user_key or not normalized_workspace_key:
        raise ValueError("连接器同步必须同时提供 userWorkspaceKey 与 workspaceKey。")
    if not isinstance(connection, WorkspaceDatabaseConnection):
        raise ValueError("连接器同步必须使用已注册工作区的受控数据库连接。")
    descriptor = connection.descriptor
    if descriptor.engine != "duckdb":
        raise ValueError("连接器同步只支持 DuckDB 工作区。")
    if (
        descriptor.user_workspace_key != normalized_user_key
        or descriptor.workspace_key != normalized_workspace_key
    ):
        raise ValueError("连接器同步连接与 userWorkspaceKey/workspaceKey 作用域不一致。")
    if connection.read_only:
        raise ValueError("只读工作区连接不能执行连接器同步。")
    prepared_import = prepared or prepare_connector_sync(
        connector_ref,
        connection=connection,
        request_key=request_key,
        user_workspace_key=normalized_user_key,
        workspace_key=normalized_workspace_key,
        project_root=project_root,
        import_engine=import_engine,
        allow_paused=allow_paused,
    )
    connector = load_connector(connection, str(prepared_import["connectorKey"]))
    result, _ = commit_synchronous_import_job(
        connection,
        project_root=project_root,
        user_workspace_key=normalized_user_key,
        workspace_key=normalized_workspace_key,
        job_key=str(prepared_import["jobKey"]),
        plan_digest=str(prepared_import["planDigest"]),
        request_key=str(request_key),
        source=str(prepared_import["source"]),
        recovery_snapshot=recovery_snapshot,
        audit={"requestKey": str(request_key)},
    )

    timestamp = datetime.now().isoformat(timespec="seconds")
    connection.execute(
        f"""
        UPDATE {quote_identifier(CONNECTOR_TABLE)}
        SET "最近同步时间" = ?,
            "更新时间" = ?
        WHERE "连接器键" = ?
        """,
        (timestamp, timestamp, connector["connectorKey"]),
    )
    connector["lastSyncAt"] = timestamp
    connector["updatedAt"] = timestamp
    return {
        "connector": connector,
        "importResult": result,
        "persistentImportJobKey": str(prepared_import["jobKey"]),
        "syncedAt": timestamp,
    }


def connector_sync_result_for_request(
    connection: WorkspaceDatabaseConnection,
    connector_ref: str,
    request_key: str,
    *,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    normalized_request_key = str(request_key or "").strip()
    connector = load_connector(connection, connector_ref)
    scope_user = str(getattr(getattr(connection, "descriptor", None), "user_workspace_key", user_workspace_key))
    scope_workspace = str(getattr(getattr(connection, "descriptor", None), "workspace_key", workspace_key))
    job = find_import_job_for_request(
        connection, connector_import_request_key(normalized_request_key), scope_user, scope_workspace,
        ensure_tables_on_match=True,
    )
    if job is None:
        raise RuntimeError("连接器同步幂等重放后无法恢复持久导入任务")
    stored = job.get("result") if isinstance(job.get("result"), dict) else {}
    result = stored.get("importResult") if isinstance(stored, dict) else None
    if not isinstance(result, dict):
        raise RuntimeError("连接器同步幂等重放后无法恢复导入回执")
    synced_at = str(job.get("updatedAt") or connector.get("lastSyncAt") or "")
    return {
        "connector": {**connector, "lastSyncAt": synced_at},
        "importResult": result,
        "persistentImportJobKey": str(job["jobKey"]),
        "syncedAt": synced_at,
    }


def complete_connector_sync_postprocess(
    connection: Any,
    prepared: dict[str, Any],
    *,
    user_workspace_key: str,
    workspace_key: str,
) -> tuple[dict[str, Any], list[str]]:
    return complete_synchronous_import_postprocess(
        connection,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        job_key=str(prepared["jobKey"]),
    )
