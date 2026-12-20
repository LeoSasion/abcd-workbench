"""Prepare worker plans and confirm synchronous previews against scoped import jobs."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from import_job_runtime import (
    PROCESS_INSTANCE_KEY,
    ImportRuntimeConflict,
    ImportRuntimeError,
    build_import_job_preview,
    get_import_job,
    get_upload,
    import_job_preview_is_expired,
    import_job_replace_schema_audit_details,
    import_job_replace_schema_change,
    import_job_target_revision,
    mark_import_job_preview_expired,
    mark_import_job_replace_schema_confirmed,
    reusable_import_staging,
    seal_import_job_plan,
    seal_import_staging,
    stage_import_job_upload,
    update_import_job,
)
from operation_runtime import OperationContext
from storage_engine import WorkspaceStore


def prepare_worker_import_plan(
    connection: Any,
    job: Mapping[str, Any],
    *,
    project_root: Path,
    store: WorkspaceStore,
    operation: OperationContext,
) -> tuple[dict[str, Any], dict[str, Any], bool] | None:
    """Return the job, upload and whether this lock covers planning, or stop after a preview."""
    job_key = str(job["jobKey"])
    scope = str(job["userWorkspaceKey"]), str(job["workspaceKey"])
    update_import_job(
        connection, job_key, *scope,
        worker_instance=PROCESS_INSTANCE_KEY, message="正在准备导入", stage="staging", progress=2,
    )
    connection.commit()
    operation.progress("staging", 2, "正在准备上传暂存")
    upload = get_upload(
        connection, job["uploadToken"], *scope,
        allow_expired=True, project_root=project_root, ensure_tables=False,
    )
    staging_table = str(job["stagingTable"])
    staging = reusable_import_staging(connection, upload, staging_table, sealed=job["status"] == "committing")
    if staging is None:
        staged, digest = stage_import_job_upload(
            connection, job, upload,
            project_root=project_root, import_engine=store.import_engine(), operation=operation,
        )
        staging = seal_import_staging(
            connection, str(upload["uploadToken"]), *scope, staging_table, staged, digest,
        )
        connection.commit()

    job = get_import_job(connection, job_key, *scope, ensure_tables=False)
    if job["status"] == "committing":
        # A resumed plan predates this lock. Recheck its target before writing.
        return job, upload, False
    operation.progress("planning", 45, "正在计算导入计划")
    update_import_job(
        connection, job_key, *scope,
        status="planning", stage="planning", progress=45, message="正在计算导入计划",
        worker_instance=PROCESS_INSTANCE_KEY,
    )
    connection.commit()
    job = get_import_job(connection, job_key, *scope, ensure_tables=False)
    preview, target_revision = build_import_job_preview(
        connection, job, upload, compute_target_revision=job["execution"] == "preview",
    )
    digest, wait_for_approval = seal_import_job_plan(
        connection, job, staging, preview, target_revision, committing_message="导入计划已确认，正在写入",
    )
    connection.commit()
    if wait_for_approval:
        operation.succeed({"jobKey": job_key, "planDigest": digest, "preview": preview}, "导入预演完成")
        return None
    return get_import_job(connection, job_key, *scope, ensure_tables=False), upload, True


def mark_import_job_preview_stale(
    connection: Any, job: Mapping[str, Any], *, progress: int | None = None,
) -> None:
    """Record a stale target in the caller's transaction, before the failure is reported."""
    update_import_job(
        connection, str(job["jobKey"]), str(job["userWorkspaceKey"]), str(job["workspaceKey"]),
        status="preview-stale", stage="preview-stale", progress=progress,
        message="目标数据在预演后已变化，请重新预演",
        error={"code": "IMPORT_PREVIEW_STALE", "message": "目标数据在预演后已变化"},
    )


def load_cli_import_preview(
    connection: Any,
    *,
    project_root: Path,
    user_workspace_key: str,
    workspace_key: str,
    job_key: str,
    plan_digest: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve the trusted audit target only after validating the requested plan."""
    job = get_import_job(connection, job_key, user_workspace_key, workspace_key)
    if str(job.get("execution")) != "preview" and not import_job_replace_schema_change(job):
        raise ImportRuntimeError("--preview-job 必须引用 preview-import 创建的任务，或字段变化后暂停的 replace 任务")
    if import_job_preview_is_expired(job):
        with connection:
            expiration = mark_import_job_preview_expired(connection, job)
        expiration.details["jobKey"] = job["jobKey"]
        raise expiration
    if str(job.get("planDigest") or "") != plan_digest:
        raise ImportRuntimeError(
            "导入计划摘要不匹配，请重新预演",
            {"code": "IMPORT_PLAN_CHANGED", "jobKey": job["jobKey"]},
        )
    upload = get_upload(
        connection, str(job["uploadToken"]), user_workspace_key, workspace_key,
        allow_expired=True, project_root=project_root,
    )
    return job, upload


def confirm_cli_import_preview(
    connection: Any, job: dict[str, Any], *, confirm_replace_schema: bool,
) -> dict[str, Any]:
    """Confirm once. Preserve the existing job and receipt on retries."""
    if job["status"] in {"committing", "succeeded"}:
        return job
    if job["status"] != "preview-ready":
        raise ImportRuntimeError(
            "当前预演任务不能提交",
            {"status": job["status"], "jobKey": job["jobKey"]},
        )
    schema_change = import_job_replace_schema_change(job)
    if schema_change and not confirm_replace_schema:
        raise ImportRuntimeConflict(
            "替换整表字段发生变化，提交时必须提供 --confirm-replace-schema",
            {
                "code": "IMPORT_REPLACE_SCHEMA_CONFIRMATION_REQUIRED",
                "jobKey": job["jobKey"],
                "planDigest": str(job["planDigest"]),
                "schemaChange": schema_change,
            },
        )
    if import_job_target_revision(connection, job) != str(job["targetRevision"]):
        with connection:
            mark_import_job_preview_stale(connection, job, progress=100)
        raise ImportRuntimeError(
            "目标数据在预演后已变化，请重新预演",
            {"code": "IMPORT_PREVIEW_STALE", "jobKey": job["jobKey"]},
        )
    scope = str(job["userWorkspaceKey"]), str(job["workspaceKey"])
    with connection:
        if schema_change:
            job = mark_import_job_replace_schema_confirmed(connection, job)
        update_import_job(
            connection, str(job["jobKey"]), *scope,
            status="committing", stage="committing", progress=55, message="已确认导入，等待 CLI 事务写入",
        )
    return get_import_job(connection, str(job["jobKey"]), *scope)


def import_plan_audit_details(
    job: Mapping[str, Any], recovery_snapshot: Mapping[str, Any] | None,
) -> dict[str, Any]:
    details = import_job_replace_schema_audit_details(job)
    if recovery_snapshot:
        details["recoverySnapshotKey"] = recovery_snapshot["snapshotKey"]
        details["recoverySnapshotDigest"] = recovery_snapshot["manifestSha256"]
    return details
