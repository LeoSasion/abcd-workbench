from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "financial_reports.sqlite"
sys.path.insert(0, str(ROOT))

from storage_migration import MIGRATION_MANIFEST_NAME  # noqa: E402
from workspace_paths import workspaces_root  # noqa: E402
from workspace_registry import (  # noqa: E402
    WorkspaceStorageConfirmationMismatch,
    activate_workspace_duckdb_candidate,
    find_user_workspace,
    list_user_workspaces,
    prepare_workspace_duckdb_candidate,
    resolve_workspace_storage_path,
    rollback_workspace_duckdb_activation,
    verify_user_workspace_password,
    verify_workspace_snapshot,
)
from workspace_service_probe import ABCD_WEB_SERVICE_CONNECTION_REFUSED, probe_abcd_web_service  # noqa: E402
from workspace_snapshot import create_workspace_snapshot  # noqa: E402


RECEIPT_SCHEMA = "abcd.coding-agent-storage-migration/v1"
ACTIVATION_KEY_PATTERN = re.compile(r"^[0-9a-f]{64}$")
ServiceProbe = Callable[[], tuple[str, str]]


class CodingAgentStorageMigrationError(RuntimeError):
    pass


def _public_user_workspace(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
) -> dict[str, Any]:
    key = str(find_user_workspace(project_root, default_db_path, user_workspace_key).get("key") or "")
    return next(
        (
            item
            for item in list_user_workspaces(project_root, default_db_path)
            if str(item.get("key") or "") == key
        ),
        {},
    )


def require_migration_workspace_authentication(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    password: str | None,
) -> None:
    workspace = _public_user_workspace(
        project_root,
        default_db_path,
        user_workspace_key,
    )
    if not workspace:
        raise CodingAgentStorageMigrationError("用户工作区不存在")
    if not bool(workspace.get("passwordRequired")):
        return
    if password is None:
        raise CodingAgentStorageMigrationError(
            "目标用户工作区受密码保护；必须通过隐藏交互或 --password-stdin 提供密码"
        )
    if not verify_user_workspace_password(
        project_root,
        default_db_path,
        str(workspace.get("key") or ""),
        password,
    ):
        raise CodingAgentStorageMigrationError("用户工作区密码错误")


def _relative_project_path(project_root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError as error:
        raise CodingAgentStorageMigrationError(f"迁移工件不在当前项目目录内：{path}") from error


def _stable_snapshot_request_key(
    user_workspace_key: str,
    workspace_key: str,
    request_key: str,
) -> str:
    identity = f"prepare\0{user_workspace_key}\0{workspace_key}\0{request_key}"
    return f"coding-agent-storage-snapshot-{hashlib.sha256(identity.encode('utf-8')).hexdigest()}"


def require_offline_coding_agent_storage_window(
    service_probe: ServiceProbe = probe_abcd_web_service,
) -> None:
    state, detail = service_probe()
    if state == ABCD_WEB_SERVICE_CONNECTION_REFUSED:
        return
    raise CodingAgentStorageMigrationError(
        "CodingAgent 存储迁移要求本仓库 8765 服务已停止且端口空闲；"
        f"当前状态：{detail}。停止服务后重试，完成维护后再显式重启服务。"
    )


def _workspace_artifacts(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
) -> dict[str, Any]:
    project = Path(project_root).resolve()
    default_database = Path(default_db_path).resolve()
    user_workspace = find_user_workspace(project, default_database, user_workspace_key)
    canonical_user_key = str(user_workspace.get("key") or "")
    workspace, database_path = resolve_workspace_storage_path(
        project,
        default_database,
        workspace_key,
        allow_archived=True,
        expected_user_workspace_key=canonical_user_key,
        allow_legacy_sqlite=True,
    )
    canonical_workspace_key = str(workspace.get("key") or "")
    engine = str(workspace.get("storageEngine") or "").strip().lower()
    migration = workspace.get("storageMigration") if isinstance(workspace.get("storageMigration"), dict) else {}
    migration_manifest = str(migration.get("manifestPath") or "").strip()
    if migration_manifest:
        manifest_path = (project / migration_manifest).resolve()
    elif engine == "sqlite" and database_path == default_database:
        manifest_path = (
            workspaces_root(project)
            / canonical_user_key
            / canonical_workspace_key
            / MIGRATION_MANIFEST_NAME
        ).resolve()
    else:
        manifest_path = (database_path.parent / MIGRATION_MANIFEST_NAME).resolve()
    candidate_path = manifest_path.parent / "workspace.duckdb"
    if workspaces_root(project) not in manifest_path.parents:
        raise CodingAgentStorageMigrationError("迁移清单路径不在工作区根目录内")
    return {
        "workspace": workspace,
        "userWorkspaceKey": canonical_user_key,
        "workspaceKey": canonical_workspace_key,
        "databasePath": database_path,
        "engine": engine,
        "manifestPath": manifest_path,
        "candidatePath": candidate_path,
    }


def _read_manifest_snapshot(manifest_path: Path) -> tuple[bytes, str]:
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise CodingAgentStorageMigrationError("DuckDB 迁移清单不存在或不是可信普通文件")
    content = manifest_path.read_bytes()
    return content, hashlib.sha256(content).hexdigest()


def _manifest_activation_key(manifest_path: Path) -> str:
    _, activation_key = _read_manifest_snapshot(manifest_path)
    return activation_key


def _inspect_manifest(manifest_path: Path) -> tuple[str | None, dict[str, Any] | None]:
    if not manifest_path.is_file():
        return None, None
    content, activation_key = _read_manifest_snapshot(manifest_path)
    try:
        payload = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CodingAgentStorageMigrationError("DuckDB 迁移清单无法读取") from error
    validation = payload.get("productValidation") if isinstance(payload, dict) else None
    return activation_key, dict(validation) if isinstance(validation, dict) else None


def inspect_workspace_storage_migration(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    password: str | None = None,
    service_probe: ServiceProbe = probe_abcd_web_service,
) -> dict[str, Any]:
    require_offline_coding_agent_storage_window(service_probe)
    require_migration_workspace_authentication(
        project_root, default_db_path, user_workspace_key, password
    )
    artifacts = _workspace_artifacts(
        project_root,
        default_db_path,
        user_workspace_key,
        workspace_key,
    )
    manifest_path = Path(artifacts["manifestPath"])
    candidate_path = Path(artifacts["candidatePath"])
    activation_key, product_validation = _inspect_manifest(manifest_path)
    return {
        "schema": RECEIPT_SCHEMA,
        "ok": True,
        "dryRun": True,
        "authority": "coding-agent",
        "source": "coding-agent",
        "action": "inspect",
        "scope": {
            "userWorkspaceKey": artifacts["userWorkspaceKey"],
            "workspaceKey": artifacts["workspaceKey"],
        },
        "serviceStopped": True,
        "serviceRestartRequired": False,
        "workspace": artifacts["workspace"],
        "storage": {
            "engine": artifacts["engine"],
            "databasePath": _relative_project_path(project_root, Path(artifacts["databasePath"])),
            "candidatePath": _relative_project_path(project_root, candidate_path),
            "candidateExists": candidate_path.is_file(),
            "manifestPath": _relative_project_path(project_root, manifest_path),
            "manifestExists": activation_key is not None,
            "activationKey": activation_key,
            "productValidation": product_validation,
        },
        "preservation": {
            "sourceDatabase": True,
            "candidateDatabase": True,
            "migrationManifest": True,
        },
    }


def prepare_workspace_storage_migration(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    request_key: str = "",
    password: str | None = None,
    service_probe: ServiceProbe = probe_abcd_web_service,
) -> dict[str, Any]:
    require_offline_coding_agent_storage_window(service_probe)
    require_migration_workspace_authentication(
        project_root, default_db_path, user_workspace_key, password
    )
    artifacts = _workspace_artifacts(
        project_root,
        default_db_path,
        user_workspace_key,
        workspace_key,
    )
    if artifacts["engine"] != "sqlite":
        raise CodingAgentStorageMigrationError("只有 SQLite 沙盒可以准备 DuckDB 迁移候选")
    canonical_user_key = str(artifacts["userWorkspaceKey"])
    canonical_workspace_key = str(artifacts["workspaceKey"])
    stable_request_key = str(request_key or f"coding-agent-storage-prepare-{uuid.uuid4().hex}").strip()
    if not stable_request_key or len(stable_request_key) > 200:
        raise CodingAgentStorageMigrationError("requestKey 必须为 1-200 个字符")
    snapshot_request_key = _stable_snapshot_request_key(
        canonical_user_key,
        canonical_workspace_key,
        stable_request_key,
    )
    snapshot = create_workspace_snapshot(
        project_root,
        default_db_path,
        canonical_user_key,
        canonical_workspace_key,
        label="SQLite → DuckDB 迁移前恢复点",
        reason="before-storage-migration",
        request_key=snapshot_request_key,
        actor="coding-agent",
        role="owner",
        source="coding-agent",
        offline_legacy_sqlite=True,
    )
    verified_snapshot = verify_workspace_snapshot(
        project_root,
        default_db_path,
        canonical_user_key,
        canonical_workspace_key,
        str(snapshot.get("snapshotKey") or ""),
    )
    if (
        verified_snapshot.get("status") != "ready"
        or verified_snapshot.get("manifestSha256") != snapshot.get("manifestSha256")
        or str((verified_snapshot.get("database") or {}).get("engine") or "") != "sqlite"
    ):
        raise CodingAgentStorageMigrationError("迁移前 SQLite 恢复点未通过独立校验")

    prepared = prepare_workspace_duckdb_candidate(
        project_root,
        default_db_path,
        canonical_user_key,
        canonical_workspace_key,
    )
    return {
        "schema": RECEIPT_SCHEMA,
        "ok": True,
        "dryRun": False,
        "authority": "coding-agent",
        "source": "coding-agent",
        "action": "prepare",
        "requestKey": stable_request_key,
        "scope": {
            "userWorkspaceKey": canonical_user_key,
            "workspaceKey": canonical_workspace_key,
        },
        "serviceStopped": True,
        "serviceRestartRequired": True,
        "recoverySnapshot": verified_snapshot,
        "migration": prepared,
        "preservation": {
            "sourceDatabase": True,
            "candidateDatabase": True,
            "migrationManifest": True,
        },
    }


def switch_workspace_storage_migration(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    action: str,
    activation_key: str,
    request_key: str,
    confirmed: bool,
    password: str | None = None,
    service_probe: ServiceProbe = probe_abcd_web_service,
) -> dict[str, Any]:
    require_offline_coding_agent_storage_window(service_probe)
    require_migration_workspace_authentication(
        project_root, default_db_path, user_workspace_key, password
    )
    normalized_action = str(action or "").strip().lower()
    if normalized_action not in {"activate", "rollback"}:
        raise CodingAgentStorageMigrationError("存储切换只支持 activate 或 rollback")
    if not confirmed:
        raise CodingAgentStorageMigrationError(f"{normalized_action} 必须显式提供 --yes")
    stable_request_key = str(request_key or "").strip()
    if not stable_request_key or len(stable_request_key) > 200:
        raise CodingAgentStorageMigrationError(
            f"{normalized_action} 必须显式提供 1-200 字符的 --request-key"
        )
    expected_activation_key = str(activation_key or "").strip().lower()
    if not ACTIVATION_KEY_PATTERN.fullmatch(expected_activation_key):
        raise CodingAgentStorageMigrationError(
            f"{normalized_action} 必须显式提供 64 位十六进制 --activation-key"
        )
    artifacts = _workspace_artifacts(
        project_root,
        default_db_path,
        user_workspace_key,
        workspace_key,
    )
    canonical_user_key = str(artifacts["userWorkspaceKey"])
    canonical_workspace_key = str(artifacts["workspaceKey"])
    expected_engine = "sqlite" if normalized_action == "activate" else "duckdb"
    if artifacts["engine"] != expected_engine:
        raise CodingAgentStorageMigrationError(
            f"{normalized_action} 前工作区必须使用 {expected_engine}，当前为 {artifacts['engine']}"
        )
    manifest_path = Path(artifacts["manifestPath"])
    actual_activation_key = _manifest_activation_key(manifest_path)
    if not hmac.compare_digest(expected_activation_key, actual_activation_key):
        raise CodingAgentStorageMigrationError("activationKey 与当前迁移清单摘要不一致")

    switcher = (
        activate_workspace_duckdb_candidate
        if normalized_action == "activate"
        else rollback_workspace_duckdb_activation
    )
    try:
        result = switcher(
            project_root,
            default_db_path,
            canonical_user_key,
            canonical_workspace_key,
            manifest_path,
            expected_activation_key=expected_activation_key,
            request_key=stable_request_key,
            actor="coding-agent",
            role="owner",
            source="coding-agent",
        )
    except WorkspaceStorageConfirmationMismatch as error:
        raise CodingAgentStorageMigrationError(str(error)) from error
    target_engine = "duckdb" if normalized_action == "activate" else "sqlite"
    if str((result.get("workspace") or {}).get("storageEngine") or "") != target_engine:
        raise CodingAgentStorageMigrationError("存储切换回执与目标引擎不一致")
    return {
        "schema": RECEIPT_SCHEMA,
        "ok": True,
        "dryRun": False,
        "authority": "coding-agent",
        "source": "coding-agent",
        "action": normalized_action,
        "requestKey": stable_request_key,
        "scope": {
            "userWorkspaceKey": canonical_user_key,
            "workspaceKey": canonical_workspace_key,
        },
        "serviceStopped": True,
        "serviceRestartRequired": True,
        "migration": result,
        "preservation": {
            "sourceDatabase": True,
            "candidateDatabase": True,
            "migrationManifest": True,
        },
    }


def print_payload(payload: dict[str, Any], *, stream: Any = sys.stdout) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2), file=stream)


def read_workspace_password(from_stdin: bool) -> str:
    if from_stdin:
        password = sys.stdin.readline()
        if password == "":
            raise CodingAgentStorageMigrationError("标准输入中没有可读取的用户工作区密码")
        password = password.rstrip("\r\n")
    else:
        if not sys.stdin.isatty():
            raise CodingAgentStorageMigrationError(
                "当前不是交互终端，请使用 --password-stdin 从标准输入传入密码"
            )
        password = getpass.getpass("输入目标用户工作区密码：")
    if not password:
        raise CodingAgentStorageMigrationError("用户工作区密码不能为空")
    return password


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="仅供 .agents/skills/coding-agent 使用的单沙盒 SQLite → DuckDB 迁移维护入口"
    )
    parser.add_argument("user_workspace", help="用户工作区键")
    parser.add_argument("workspace", help="沙盒工作区键")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--prepare", dest="action", action="store_const", const="prepare")
    action.add_argument("--activate", dest="action", action="store_const", const="activate")
    action.add_argument("--rollback", dest="action", action="store_const", const="rollback")
    parser.set_defaults(action="inspect")
    parser.add_argument("--activation-key", default="")
    parser.add_argument("--request-key", "--request-id", dest="request_key", default="")
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="从标准输入读取一行受保护用户工作区密码；交互终端默认隐藏提示",
    )
    parser.add_argument("--yes", action="store_true", help="确认激活或回滚注册表存储指向")
    parser.add_argument("--json", action="store_true", help="保留的结构化输出兼容开关；输出始终为 JSON")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        target_user_workspace = _public_user_workspace(
            ROOT,
            DB_PATH,
            str(args.user_workspace),
        )
        if not target_user_workspace:
            raise CodingAgentStorageMigrationError(f"用户工作区不存在：{args.user_workspace}")
        password = None
        if bool(target_user_workspace.get("passwordRequired")):
            password = read_workspace_password(bool(args.password_stdin))
        elif args.password_stdin:
            raise CodingAgentStorageMigrationError("目标用户工作区未设置密码，不接受 --password-stdin")
        if args.action == "inspect":
            if args.activation_key or args.request_key or args.yes:
                raise CodingAgentStorageMigrationError(
                    "inspect 不接受 --activation-key、--request-key 或 --yes"
                )
            receipt = inspect_workspace_storage_migration(
                ROOT,
                DB_PATH,
                str(args.user_workspace),
                str(args.workspace),
                password=password,
            )
        elif args.action == "prepare":
            if args.activation_key or args.yes:
                raise CodingAgentStorageMigrationError("prepare 不接受 --activation-key 或 --yes")
            receipt = prepare_workspace_storage_migration(
                ROOT,
                DB_PATH,
                str(args.user_workspace),
                str(args.workspace),
                request_key=str(args.request_key or ""),
                password=password,
            )
        else:
            receipt = switch_workspace_storage_migration(
                ROOT,
                DB_PATH,
                str(args.user_workspace),
                str(args.workspace),
                action=str(args.action),
                activation_key=str(args.activation_key or ""),
                request_key=str(args.request_key or ""),
                confirmed=bool(args.yes),
                password=password,
            )
        print_payload(receipt)
    except Exception as error:  # CLI boundary: every maintenance failure returns one structured receipt.
        print_payload(
            {
                "schema": RECEIPT_SCHEMA,
                "ok": False,
                "authority": "coding-agent",
                "source": "coding-agent",
                "action": str(args.action),
                "scope": {
                    "userWorkspaceKey": str(args.user_workspace),
                    "workspaceKey": str(args.workspace),
                },
                "error": {
                    "type": type(error).__name__,
                    "message": str(error),
                },
            },
            stream=sys.stderr,
        )
        raise SystemExit(2)


if __name__ == "__main__":
    main()
