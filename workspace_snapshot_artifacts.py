"""Read, verify and write snapshot artifacts without consulting the mutation ledger."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
from collections import OrderedDict
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from typing import Any

from storage_engine import (
    DATABASE_NAMES_BY_ENGINE,
    StorageEngineError,
    sha256_file,
    snapshot_adapter_for_engine,
)
from workspace_paths import path_is_symlink_or_junction
from workspace_snapshot_lifecycle import (
    WorkspaceSnapshotError,
    safe_snapshot_child,
    snapshot_directory,
    validated_snapshot_key,
)


SNAPSHOT_SCHEMA_VERSION = 2
SUPPORTED_SNAPSHOT_SCHEMA_VERSIONS = frozenset({1, SNAPSHOT_SCHEMA_VERSION})
SNAPSHOT_DATABASE_NAME = "workspace.sqlite"
SNAPSHOT_MANIFEST_NAME = "manifest.json"
SNAPSHOT_MANIFEST_DIGEST_NAME = "manifest.sha256"
SNAPSHOT_RUNTIME_SANITIZER_VERSION = "abcd.snapshot-runtime-sanitizer.v1"
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_SNAPSHOT_VERIFICATION_CACHE_TTL_SECONDS = 30.0
_SNAPSHOT_VERIFICATION_CACHE_MAX_ENTRIES = 256
_SNAPSHOT_PUBLISH_RETRY_ATTEMPTS = 41
_SNAPSHOT_PUBLISH_RETRY_DELAY_SECONDS = 0.05
_SNAPSHOT_VERIFICATION_CACHE_LOCK = threading.Lock()
_SNAPSHOT_VERIFICATION_CACHE: OrderedDict[
    tuple[str, str, str, str],
    tuple[
        float,
        tuple[tuple[str, int, int, int, int, int], ...],
        dict[str, Any],
        Path,
        str,
    ],
] = OrderedDict()


def publish_snapshot_directory(temporary: Path, target: Path) -> None:
    """Publish atomically, tolerating only short-lived Windows file scanners."""
    for attempt in range(_SNAPSHOT_PUBLISH_RETRY_ATTEMPTS):
        try:
            temporary.replace(target)
            return
        except PermissionError as error:
            retryable = (
                os.name == "nt"
                and getattr(error, "winerror", None) in {5, 32}
                and temporary.exists()
                and not target.exists()
                and attempt + 1 < _SNAPSHOT_PUBLISH_RETRY_ATTEMPTS
            )
            if not retryable:
                raise
            time.sleep(_SNAPSHOT_PUBLISH_RETRY_DELAY_SECONDS)


def _snapshot_verification_cache_key(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
) -> tuple[str, str, str, str]:
    return (
        str(project_root.resolve()),
        validated_snapshot_key(user_workspace_key, "用户工作区键"),
        validated_snapshot_key(workspace_key, "工作区键"),
        validated_snapshot_key(snapshot_key, "快照键"),
    )


def _snapshot_verification_fingerprint(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
) -> tuple[tuple[str, int, int, int, int, int], ...] | None:
    """Return cheap identities for every trusted snapshot artifact.

    The cache never treats a path alone as identity. A replacement, resize or
    metadata-time change forces the full manifest digest, database digest and
    SQLite integrity checks to run again.
    """
    directory = snapshot_directory(
        project_root,
        user_workspace_key,
        workspace_key,
        snapshot_key,
    )
    database_candidates = [
        directory / name
        for name in DATABASE_NAMES_BY_ENGINE.values()
        if (directory / name).exists()
    ]
    if len(database_candidates) != 1:
        return None
    paths = (
        directory,
        directory / SNAPSHOT_MANIFEST_NAME,
        directory / SNAPSHOT_MANIFEST_DIGEST_NAME,
        database_candidates[0],
    )
    fingerprint: list[tuple[str, int, int, int, int, int]] = []
    try:
        for index, path in enumerate(paths):
            if path_is_symlink_or_junction(path):
                return None
            metadata = path.stat(follow_symlinks=False)
            expected_type = stat.S_ISDIR if index == 0 else stat.S_ISREG
            if not expected_type(metadata.st_mode):
                return None
            fingerprint.append((
                path.name,
                int(metadata.st_dev),
                int(metadata.st_ino),
                int(metadata.st_size),
                int(metadata.st_mtime_ns),
                int(metadata.st_ctime_ns),
            ))
    except OSError:
        return None
    return tuple(fingerprint)


def _clear_snapshot_verification_cache() -> None:
    """Clear process-local verification results (also used by regressions)."""
    with _SNAPSHOT_VERIFICATION_CACHE_LOCK:
        _SNAPSHOT_VERIFICATION_CACHE.clear()


def _cached_verified_snapshot(
    cache_key: tuple[str, str, str, str],
    fingerprint: tuple[tuple[str, int, int, int, int, int], ...] | None,
) -> tuple[dict[str, Any], Path, str] | None:
    if fingerprint is None:
        return None
    now = time.monotonic()
    with _SNAPSHOT_VERIFICATION_CACHE_LOCK:
        cached = _SNAPSHOT_VERIFICATION_CACHE.get(cache_key)
        if cached is None:
            return None
        verified_at, cached_fingerprint, manifest, database_path, manifest_digest = cached
        if (
            now - verified_at > _SNAPSHOT_VERIFICATION_CACHE_TTL_SECONDS
            or cached_fingerprint != fingerprint
        ):
            _SNAPSHOT_VERIFICATION_CACHE.pop(cache_key, None)
            return None
        _SNAPSHOT_VERIFICATION_CACHE.move_to_end(cache_key)
        return deepcopy(manifest), database_path, manifest_digest


def _cache_verified_snapshot(
    cache_key: tuple[str, str, str, str],
    fingerprint: tuple[tuple[str, int, int, int, int, int], ...],
    verified: tuple[dict[str, Any], Path, str],
) -> None:
    manifest, database_path, manifest_digest = verified
    with _SNAPSHOT_VERIFICATION_CACHE_LOCK:
        _SNAPSHOT_VERIFICATION_CACHE[cache_key] = (
            time.monotonic(),
            fingerprint,
            deepcopy(manifest),
            database_path,
            manifest_digest,
        )
        _SNAPSHOT_VERIFICATION_CACHE.move_to_end(cache_key)
        while len(_SNAPSHOT_VERIFICATION_CACHE) > _SNAPSHOT_VERIFICATION_CACHE_MAX_ENTRIES:
            _SNAPSHOT_VERIFICATION_CACHE.popitem(last=False)


def open_readonly_sqlite_snapshot(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True, timeout=30)


def _check_sqlite_integrity(path: Path) -> None:
    try:
        with closing(open_readonly_sqlite_snapshot(path)) as connection:
            rows = [str(row[0]) for row in connection.execute("PRAGMA integrity_check").fetchall()]
    except sqlite3.Error as error:
        raise WorkspaceSnapshotError(f"快照数据库无法读取：{error}") from error
    if rows != ["ok"]:
        detail = "; ".join(rows[:5]) or "无结果"
        raise WorkspaceSnapshotError(f"快照数据库完整性检查失败：{detail}")


def backup_sqlite_snapshot_database(source: Path, target: Path) -> None:
    if target.exists():
        raise WorkspaceSnapshotError("快照临时数据库已存在")
    if not source.is_file() or path_is_symlink_or_junction(source):
        raise WorkspaceSnapshotError("源工作区数据库不存在或不是可信普通文件")
    try:
        with closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True, timeout=30)) as source_connection, closing(
            sqlite3.connect(target, timeout=30)
        ) as target_connection:
            source_connection.backup(target_connection)
            target_connection.execute("PRAGMA journal_mode = DELETE")
            target_connection.commit()
    except sqlite3.Error as error:
        raise WorkspaceSnapshotError(f"创建一致性数据库副本失败：{error}") from error
    _check_sqlite_integrity(target)


def snapshot_engine_and_name(manifest: dict[str, Any]) -> tuple[str, str]:
    schema_version = manifest.get("schemaVersion")
    database = manifest.get("database") if isinstance(manifest.get("database"), dict) else {}
    engine = str(database.get("engine") or ("sqlite" if schema_version == 1 else "")).strip().lower()
    if engine not in DATABASE_NAMES_BY_ENGINE:
        raise WorkspaceSnapshotError("快照数据库引擎无效")
    database_name = DATABASE_NAMES_BY_ENGINE[engine]
    if database.get("relativePath") != database_name:
        raise WorkspaceSnapshotError("快照数据库路径不受信任或与存储引擎不一致")
    return engine, database_name


def _validate_snapshot_database(project_root: Path, engine: str, path: Path) -> None:
    if engine == "sqlite":
        _check_sqlite_integrity(path)
        return
    try:
        snapshot_adapter_for_engine(engine, project_root=project_root).validate_database(path)
    except StorageEngineError as error:
        raise WorkspaceSnapshotError(str(error)) from error


def _manifest_bytes(payload: dict[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_snapshot_manifest(directory: Path, manifest: dict[str, Any]) -> None:
    content = _manifest_bytes(manifest)
    manifest_path = directory / SNAPSHOT_MANIFEST_NAME
    manifest_path.write_bytes(content)
    (directory / SNAPSHOT_MANIFEST_DIGEST_NAME).write_text(
        hashlib.sha256(content).hexdigest() + "\n",
        encoding="ascii",
    )


def public_snapshot_manifest(manifest: dict[str, Any], manifest_sha256: str) -> dict[str, Any]:
    database = dict(manifest["database"])
    public = {
        **manifest,
        "database": database,
        "manifestSha256": manifest_sha256,
        "sizeBytes": int(database["sizeBytes"]),
        "sha256": str(database["sha256"]),
    }
    public.pop("workspaceSettingsOverride", None)
    return public


def _load_verified_snapshot_files(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
) -> tuple[dict[str, Any], Path, str]:
    user_key = validated_snapshot_key(user_workspace_key, "用户工作区键")
    source_key = validated_snapshot_key(workspace_key, "工作区键")
    key = validated_snapshot_key(snapshot_key, "快照键")
    directory = snapshot_directory(project_root, user_key, source_key, key)
    if path_is_symlink_or_junction(directory):
        raise WorkspaceSnapshotError("快照目录不能是符号链接或目录联接")
    if not directory.exists() or not directory.is_dir():
        raise WorkspaceSnapshotError(f"快照不存在：{key}", status="missing")

    manifest_path = directory / SNAPSHOT_MANIFEST_NAME
    digest_path = directory / SNAPSHOT_MANIFEST_DIGEST_NAME
    if path_is_symlink_or_junction(manifest_path) or path_is_symlink_or_junction(digest_path):
        raise WorkspaceSnapshotError("快照清单不能是符号链接或目录联接")
    if not manifest_path.is_file() or not digest_path.is_file():
        raise WorkspaceSnapshotError("快照清单或清单摘要缺失", status="missing")
    content = manifest_path.read_bytes()
    if len(content) > 1024 * 1024:
        raise WorkspaceSnapshotError("快照清单超过大小限制")
    try:
        expected_manifest_digest = digest_path.read_text(encoding="ascii").strip().lower()
    except UnicodeDecodeError as error:
        raise WorkspaceSnapshotError("快照清单摘要格式错误") from error
    if not _SHA256_PATTERN.fullmatch(expected_manifest_digest):
        raise WorkspaceSnapshotError("快照清单摘要格式错误")
    actual_manifest_digest = hashlib.sha256(content).hexdigest()
    if actual_manifest_digest != expected_manifest_digest:
        raise WorkspaceSnapshotError("快照清单已被篡改")
    try:
        manifest = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise WorkspaceSnapshotError("快照清单格式错误") from error
    if not isinstance(manifest, dict):
        raise WorkspaceSnapshotError("快照清单必须是对象")
    if manifest.get("schemaVersion") not in SUPPORTED_SNAPSHOT_SCHEMA_VERSIONS:
        raise WorkspaceSnapshotError("不支持的快照清单版本")
    if manifest.get("status") != "ready":
        raise WorkspaceSnapshotError("快照尚未就绪")
    scope = manifest.get("scope")
    if not isinstance(scope, dict):
        raise WorkspaceSnapshotError("快照作用域缺失")
    if scope.get("userWorkspaceKey") != user_key or scope.get("workspaceKey") != source_key:
        raise WorkspaceSnapshotError("快照作用域与请求不一致")
    if manifest.get("snapshotKey") != key:
        raise WorkspaceSnapshotError("快照键与目录不一致")
    if not str(manifest.get("createdAt") or "").strip():
        raise WorkspaceSnapshotError("快照创建时间缺失")
    if not isinstance(manifest.get("workspaceSettingsOverride"), dict):
        raise WorkspaceSnapshotError("快照工作区设置格式错误")
    runtime_sanitizer = manifest.get("runtimeSanitizer")
    if runtime_sanitizer is not None:
        if not isinstance(runtime_sanitizer, dict):
            raise WorkspaceSnapshotError("快照运行态净化清单格式错误")
        if runtime_sanitizer.get("sanitizerVersion") != SNAPSHOT_RUNTIME_SANITIZER_VERSION:
            raise WorkspaceSnapshotError("快照运行态净化版本无效")
        sanitizer_counts = runtime_sanitizer.get("counts")
        required_counts = {
            "matchedStageReferences",
            "removedStageTables",
            "terminatedImportJobs",
            "consumedImportUploads",
            "cleanedJobStageReferences",
            "cleanedUploadArtifacts",
        }
        if not isinstance(sanitizer_counts, dict) or set(sanitizer_counts) != required_counts:
            raise WorkspaceSnapshotError("快照运行态净化计数格式错误")
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0
            for value in sanitizer_counts.values()
        ):
            raise WorkspaceSnapshotError("快照运行态净化计数无效")

    database = manifest.get("database")
    if not isinstance(database, dict):
        raise WorkspaceSnapshotError("快照数据库清单缺失")
    engine, database_name = snapshot_engine_and_name(manifest)
    expected_database_digest = str(database.get("sha256") or "").lower()
    if not _SHA256_PATTERN.fullmatch(expected_database_digest):
        raise WorkspaceSnapshotError("快照数据库摘要格式错误")
    expected_size = database.get("sizeBytes")
    if isinstance(expected_size, bool) or not isinstance(expected_size, int) or expected_size < 0:
        raise WorkspaceSnapshotError("快照数据库大小格式错误")
    database_path = safe_snapshot_child(directory, database_name)
    if path_is_symlink_or_junction(database_path):
        raise WorkspaceSnapshotError("快照数据库不能是符号链接或目录联接")
    if not database_path.is_file():
        raise WorkspaceSnapshotError("快照数据库缺失", status="missing")
    if database_path.stat().st_size != expected_size:
        raise WorkspaceSnapshotError("快照数据库大小与清单不一致")
    if sha256_file(database_path) != expected_database_digest:
        raise WorkspaceSnapshotError("快照数据库摘要不一致，文件可能已被篡改")
    _validate_snapshot_database(project_root, engine, database_path)
    return manifest, database_path, actual_manifest_digest


def load_verified_snapshot(
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    snapshot_key: str,
) -> tuple[dict[str, Any], Path, str]:
    cache_key = _snapshot_verification_cache_key(
        project_root,
        user_workspace_key,
        workspace_key,
        snapshot_key,
    )
    initial_fingerprint = _snapshot_verification_fingerprint(
        project_root,
        user_workspace_key,
        workspace_key,
        snapshot_key,
    )
    cached = _cached_verified_snapshot(cache_key, initial_fingerprint)
    if cached is not None:
        return cached
    try:
        verified = _load_verified_snapshot_files(
            project_root,
            user_workspace_key,
            workspace_key,
            snapshot_key,
        )
    except OSError as error:
        raise WorkspaceSnapshotError(f"快照文件无法读取：{error}") from error
    final_fingerprint = _snapshot_verification_fingerprint(
        project_root,
        user_workspace_key,
        workspace_key,
        snapshot_key,
    )
    if initial_fingerprint is not None and final_fingerprint != initial_fingerprint:
        raise WorkspaceSnapshotError("快照文件在校验过程中发生变化，请重试")
    if final_fingerprint is not None:
        _cache_verified_snapshot(cache_key, final_fingerprint, verified)
    return verified
