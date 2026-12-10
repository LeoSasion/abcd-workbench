"""Dispatch persisted workspace intents when the service starts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from workspace_registry import WorkspaceMutationReconciler, recover_workspace_mutation_intents
from workspace_snapshot import (
    reconcile_workspace_snapshot_create_intent,
    reconcile_workspace_snapshot_restore_intent,
)


def _resolve_snapshot_reconciler(action: str) -> WorkspaceMutationReconciler | None:
    if action == "workspace.snapshot.create":
        return reconcile_workspace_snapshot_create_intent
    if action == "workspace.snapshot.restore":
        return reconcile_workspace_snapshot_restore_intent
    return None


def recover_pending_workspace_mutations(project_root: Path, default_db_path: Path) -> dict[str, Any]:
    return recover_workspace_mutation_intents(
        project_root, default_db_path, resolve_reconciler=_resolve_snapshot_reconciler,
    )
