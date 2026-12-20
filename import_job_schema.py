"""Persisted import job states and staging identifiers shared with snapshots."""

import hashlib
import re


IMPORT_UPLOAD_TABLE = "导入上传暂存"
IMPORT_EXECUTION_JOB_TABLE = "导入执行任务"
IMPORT_PREVIEW_CLEANUP_PENDING_COLUMN = "预演产物待清理"
IMPORT_REUSABLE_UPLOAD_STATUSES = ("ready", "claimed", "staged")

IMPORT_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "canceled", "preview-stale"})
IMPORT_ACTIVE_STATUSES = frozenset({"staging", "planning", "committing"})
IMPORT_WORKER_STOP_STATUSES = IMPORT_TERMINAL_STATUSES | {"preview-ready"}
IMPORT_JOB_STATUSES = IMPORT_ACTIVE_STATUSES | IMPORT_WORKER_STOP_STATUSES

# The current status must still match when UPDATE executes. Recovered workers
# may resume the same phase. Grouped imports finish staging and writing in one
# transaction, while synchronous imports can seal a plan without "planning".
IMPORT_JOB_ALLOWED_FROM = {
    "staging": ("staging",),
    "planning": ("staging", "planning"),
    "preview-ready": ("staging", "planning"),
    "committing": ("staging", "planning", "preview-ready", "committing"),
    "succeeded": ("staging", "committing"),
    "preview-stale": ("preview-ready", "committing"),
    "failed": ("staging", "planning", "committing", "preview-ready"),
    "canceled": ("staging", "planning", "committing", "preview-ready"),
}

_STAGING_TABLE_PREFIX = "__abcd_import_stage_"
_STAGING_DIGEST_LENGTH = 24
IMPORT_STAGING_TABLE_PATTERN = re.compile(
    rf"^{_STAGING_TABLE_PREFIX}[0-9a-f]{{{_STAGING_DIGEST_LENGTH}}}$"
)


def import_staging_table_name(token: str) -> str:
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:_STAGING_DIGEST_LENGTH]
    return f"{_STAGING_TABLE_PREFIX}{digest}"
