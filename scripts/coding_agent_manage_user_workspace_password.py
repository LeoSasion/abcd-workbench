from __future__ import annotations

import argparse
import getpass
import json
import sqlite3
import sys
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "financial_reports.sqlite"
sys.path.insert(0, str(ROOT))

from product_hardening import (  # noqa: E402
    AuditEventSpec,
    AuditRequestConflict,
    run_control_plane_audited_mutation,
)
from workspace_paths import credential_database_path  # noqa: E402
from workspace_registry import (  # noqa: E402
    find_user_workspace,
    list_user_workspaces,
    set_user_workspace_password,
)
from workspace_service_probe import ABCD_WEB_SERVICE_CONNECTION_REFUSED, probe_abcd_web_service  # noqa: E402


ServiceProbe = Callable[[], tuple[str, str]]


class CodingAgentWorkspacePasswordError(RuntimeError):
    pass


def public_user_workspace(project_root: Path, default_db_path: Path, user_workspace_key: str) -> dict[str, Any]:
    return next(
        (
            item
            for item in list_user_workspaces(project_root, default_db_path)
            if item["key"] == user_workspace_key
        ),
        {},
    )


def require_offline_coding_agent_maintenance_window(service_probe: ServiceProbe = probe_abcd_web_service) -> None:
    state, detail = service_probe()
    if state == ABCD_WEB_SERVICE_CONNECTION_REFUSED:
        return
    raise CodingAgentWorkspacePasswordError(
        "CodingAgent 密码维护要求本仓库 8765 服务已停止且端口空闲；"
        f"当前状态：{detail}。停止服务后重试，成功后必须重新启动服务以清除旧会话。"
    )


def manage_user_workspace_password(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    password: str | None,
    *,
    request_key: str = "",
    service_probe: ServiceProbe = probe_abcd_web_service,
) -> dict[str, Any]:
    require_offline_coding_agent_maintenance_window(service_probe)
    key = str(find_user_workspace(project_root, default_db_path, user_workspace_key)["key"])
    action = "clear-password" if password is None else "update-password"
    stable_request_key = request_key or f"coding-agent-user-workspace-password-{uuid.uuid4().hex}"
    audit_spec = AuditEventSpec(
        request_key=stable_request_key,
        user_workspace_key=key,
        workspace_key="registry",
        actor="coding-agent",
        role="owner",
        source="coding-agent",
        object_type="user-workspace",
        object_key=key,
        action=action,
        details={"authority": "coding-agent", "passwordChanged": True},
    )
    try:
        with closing(sqlite3.connect(credential_database_path(project_root), timeout=30)) as connection:
            connection.row_factory = sqlite3.Row
            outcome = run_control_plane_audited_mutation(
                connection,
                audit_spec,
                lambda target: set_user_workspace_password(
                    project_root,
                    default_db_path,
                    key,
                    password,
                    connection=target,
                ),
            )
            connection.commit()
    except AuditRequestConflict as error:
        raise CodingAgentWorkspacePasswordError(str(error)) from error

    user_workspace = outcome.value or public_user_workspace(project_root, default_db_path, key)
    if not user_workspace:
        raise CodingAgentWorkspacePasswordError("审计重放对应的用户工作区不存在")
    return {
        "dryRun": False,
        "authority": "coding-agent",
        "action": action,
        "userWorkspace": user_workspace,
        "audit": {
            "eventKey": outcome.event_key,
            "requestKey": outcome.request_key,
            "replayed": outcome.replayed,
            "source": "coding-agent",
        },
        "serviceRestartRequired": True,
    }


def read_new_password(from_stdin: bool) -> str:
    if from_stdin:
        password = sys.stdin.readline()
        if password == "":
            raise CodingAgentWorkspacePasswordError("标准输入中没有可读取的新密码")
        password = password.rstrip("\r\n")
        if not password:
            raise CodingAgentWorkspacePasswordError("新密码不能为空")
        return password
    if not sys.stdin.isatty():
        raise CodingAgentWorkspacePasswordError("当前不是交互终端，请使用 --password-stdin 从标准输入传入新密码")
    password = getpass.getpass("输入新密码：")
    confirmation = getpass.getpass("再次输入新密码：")
    if password != confirmation:
        raise CodingAgentWorkspacePasswordError("两次输入的密码不一致")
    return password


def print_payload(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="仅供 .agents/skills/coding-agent 使用的用户工作区密码维护入口"
    )
    parser.add_argument("user_workspace", help="用户工作区键")
    parser.add_argument("--password-stdin", action="store_true", help="从标准输入读取一行新密码")
    parser.add_argument("--clear", action="store_true", help="清除密码保护")
    parser.add_argument("--yes", action="store_true", help="确认修改或清除密码")
    parser.add_argument("--request-key", "--request-id", dest="request_key", default="")
    parser.add_argument("--json", action="store_true")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        target = public_user_workspace(ROOT, DB_PATH, str(args.user_workspace))
        if not target:
            raise CodingAgentWorkspacePasswordError(f"用户工作区不存在：{args.user_workspace}")
        if args.clear and args.password_stdin:
            raise CodingAgentWorkspacePasswordError("--clear 不能与 --password-stdin 同时使用")
        if not args.yes:
            print_payload(
                {
                    "dryRun": True,
                    "authority": "coding-agent",
                    "action": "clear-password" if args.clear else "update-password",
                    "userWorkspace": target,
                    "message": "确认 CodingAgent 维护窗口并添加 --yes 后执行；当前未读取新密码，也未修改凭据。",
                },
                args.json,
            )
            return
        require_offline_coding_agent_maintenance_window()
        password = None if args.clear else read_new_password(args.password_stdin)
        print_payload(
            manage_user_workspace_password(
                ROOT,
                DB_PATH,
                str(args.user_workspace),
                password,
                request_key=str(args.request_key or ""),
            ),
            args.json,
        )
    except (CodingAgentWorkspacePasswordError, ValueError, sqlite3.Error) as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
