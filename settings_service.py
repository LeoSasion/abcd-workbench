"""偏好、主题和模型配置的校验、审计与重放。入口负责鉴权和确认。"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, TypedDict

from bi_metadata import (
    delete_theme_palette,
    load_llm_private_config,
    load_llm_status,
    public_llm_status,
    read_theme_palette,
    save_llm_config,
    upsert_theme_palette,
)
from llm_client import DEEPSEEK_BASE_URL, DEEPSEEK_PROVIDER
from llm_config_registry import (
    build_global_llm_candidate,
    initialize_global_llm_config,
    load_global_llm_private_config,
)
from product_hardening import (
    AuditEventSpec,
    commit_audited_global_llm_config,
    run_audited_mutation,
    run_control_plane_audited_mutation,
)
from settings_registry import (
    clear_setting_overrides,
    load_settings_state,
    save_setting_overrides,
    setting_overrides_intent_digest,
    setting_scope_key,
)
from workspace_database import WorkspaceDatabaseConnection
from workspace_paths import credential_database_path


class SettingsAudit(TypedDict):
    request_key: str
    actor: str
    role: str
    source: str


def validate_preference_theme(themes: list[dict[str, Any]], theme_key: str, scope: str) -> None:
    selected = next((theme for theme in themes if theme["themeKey"] == theme_key), None)
    if selected is None:
        raise ValueError(f"主题不存在或未启用：{theme_key}")
    if scope != "workspace" and str(selected.get("createdBy") or "system") != "system":
        raise ValueError("全局和用户设置只能选择内置主题；自定义主题属于当前沙盒")


def commit_preferences(
    project_root: Path,
    default_db_path: Path,
    user_workspace_key: str,
    workspace_key: str,
    *,
    audit: SettingsAudit,
    scope: str,
    action: str,
    updates: dict[str, Any],
    base_overrides: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """CLI 传入当前覆盖项做增量修改，HTTP 整层替换。幂等意图只绑定本次请求。"""
    spec = AuditEventSpec(
        **audit,
        user_workspace_key="global" if scope == "global" else user_workspace_key,
        workspace_key="registry" if scope in {"global", "user"} else workspace_key,
        object_type="settings",
        object_key=setting_scope_key(scope, user_workspace_key, workspace_key),
        action=f"{action}-{scope}",
        details={
            "scope": scope,
            "keys": sorted(str(key) for key in updates if key not in {"requestKey", "requestId", "actionLogKey"}),
        },
    )

    def mutate(target: sqlite3.Connection) -> dict[str, Any]:
        if action == "clear":
            return clear_setting_overrides(
                project_root, default_db_path, user_workspace_key, workspace_key, scope, connection=target,
            )
        return save_setting_overrides(
            project_root, default_db_path, user_workspace_key, workspace_key, scope,
            {**(base_overrides or {}), **updates}, connection=target,
        )

    with closing(sqlite3.connect(credential_database_path(project_root), timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        outcome = run_control_plane_audited_mutation(
            connection, spec, mutate,
            settings_intent_digest=None if action == "clear" else setting_overrides_intent_digest(scope, updates),
        )
        connection.commit()
    settings = outcome.value or load_settings_state(project_root, default_db_path, user_workspace_key, workspace_key)
    return settings, outcome.receipt()


def apply_theme_change(
    connection: WorkspaceDatabaseConnection,
    user_workspace_key: str,
    workspace_key: str,
    *,
    audit: SettingsAudit,
    action: str,
    theme: dict[str, Any],
) -> dict[str, Any]:
    """主题与审计留在调用方事务中，运行时载荷生成失败时一起回滚。"""
    if action not in {"delete", "upsert", "save"}:
        raise ValueError(f"未知主题操作：{action}")
    if not isinstance(theme, dict):
        raise ValueError("theme 必须是对象")
    deleting = action == "delete"
    theme_key = str(theme.get("themeKey") or "").strip()
    details = {"themeKey": theme_key}
    if not deleting:
        details["name"] = str(theme.get("name") or "").strip()
    spec = AuditEventSpec(
        **audit,
        user_workspace_key=user_workspace_key,
        workspace_key=workspace_key,
        object_type="theme-palette",
        object_key=theme_key,
        action="delete" if deleting else "save",
        details=details,
    )
    if deleting:
        outcome = run_audited_mutation(connection, spec, lambda target: delete_theme_palette(target, theme_key))
        deleted = outcome.value or {"themeKey": theme_key, "replayed": True}
        return {"deletedThemePalette": deleted, "audit": outcome.receipt()}
    outcome = run_audited_mutation(connection, spec, lambda target: upsert_theme_palette(target, theme))
    saved = outcome.value if outcome.value is not None else read_theme_palette(connection, theme_key)
    if saved is None:
        raise RuntimeError("主题幂等重放后无法恢复结果")
    return {"savedThemePalette": saved, "audit": outcome.receipt()}


ModelTest = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class ModelSaveResult:
    status: dict[str, Any]
    test: dict[str, Any] | None
    audit: dict[str, Any]


class GlobalModelCommitError(sqlite3.IntegrityError):
    """仅标记模型和审计的原子写入失败，不把初始化或重放读取错误当作回滚。"""


def save_global_model_settings(
    project_root: Path,
    *,
    audit: SettingsAudit,
    api_key: str,
    model_variant: str,
    test_candidate: ModelTest | None,
    invalidate_status: Callable[[], None] | None = None,
) -> ModelSaveResult:
    initialize_global_llm_config(project_root)
    candidate = build_global_llm_candidate(project_root, api_key=api_key, model_variant=model_variant)
    test = test_candidate(candidate) if test_candidate is not None else None
    try:
        outcome = commit_audited_global_llm_config(
            project_root,
            **audit,
            api_key=api_key,
            model_variant=model_variant,
            candidate=candidate,
            bind_tested_values=test_candidate is not None,
            connection_test_passed=bool(test),
        )
    except sqlite3.IntegrityError as error:
        raise GlobalModelCommitError(*error.args) from error
    if invalidate_status is not None:
        invalidate_status()
    config = outcome.value or load_global_llm_private_config(project_root)
    return ModelSaveResult(public_llm_status(config), test, outcome.receipt())


def save_local_model_settings(
    connection: WorkspaceDatabaseConnection,
    project_root: Path,
    default_db_path: Path,
    *,
    audit: SettingsAudit,
    local_key: str,
    api_key: str,
    base_url: str,
    model: str,
    reasoning_effort: str,
    thinking: bool,
    test_candidate: ModelTest | None,
) -> ModelSaveResult:
    existing = load_llm_private_config(connection, project_root=project_root, default_db_path=default_db_path)
    candidate = {
        "provider": DEEPSEEK_PROVIDER,
        "apiKey": api_key or str(existing.get("apiKey") or ""),
        "baseUrl": str(base_url or DEEPSEEK_BASE_URL).rstrip("/"),
        "model": model,
        "matchModel": model,
        "reasoningEffort": reasoning_effort,
        "thinking": thinking,
    }
    test = test_candidate(candidate) if test_candidate is not None else None
    spec = AuditEventSpec(
        **audit,
        user_workspace_key="local-db",
        workspace_key=local_key,
        object_type="llm-config-local",
        object_key=local_key,
        action="save",
        details={
            "scope": "local-database",
            "model": model,
            "apiKeyUpdated": bool(api_key),
            "connectionTest": "passed" if test else "not-requested",
        },
    )
    outcome = run_audited_mutation(
        connection, spec,
        lambda target: save_llm_config(
            target, provider=DEEPSEEK_PROVIDER, api_key=api_key, base_url=base_url,
            model=model, match_model=model, reasoning_effort=reasoning_effort, thinking=thinking,
            project_root=project_root, default_db_path=default_db_path,
        ),
    )
    connection.commit()
    status = outcome.value or load_llm_status(connection, project_root=project_root, default_db_path=default_db_path)
    return ModelSaveResult(status, test, outcome.receipt())
