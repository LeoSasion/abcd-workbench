"""Relationship definitions and writes. Transactions and audit ownership stay with the caller."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

from asset_provenance import DOMAIN_ENHANCEMENT_SOURCE_COLUMN, resolve_domain_enhancement_source
from dashboard_widget_catalog import (
    build_relationship_widget_migration_plan,
    find_relationship_widget_usage,
    migrate_relationship_widgets,
)
from product_hardening import (
    AuditEventSpec,
    AuditedMutationResult,
    record_dashboard_version,
    record_relationship_validation,
    record_system_event,
    relationship_validation_receipt_for_audit,
)
from relationship_effect import validate_relationship_edit
from relationship_tools import (
    VALID_RELATION_JOIN_TYPES,
    VALID_RELATION_VALIDATION_STATUSES,
    build_relationship_preview,
    delete_relationship,
    ensure_relationship_table,
    load_relationship,
    normalize_pre_aggregation,
    normalize_relation_filters,
    normalize_relationship_mappings,
    normalize_relationship_talent_sync,
    persist_relationship,
    project_relationship_mutation_row,
    read_relationship_mutation_row,
    relationship_endpoints_error,
    relationship_key_exists,
    relationship_reference_contract_error,
    relationship_validation_issues,
    require_pre_aggregation_field_types,
    scoped_relationship_signature,
)
from sqlite_helpers import next_sort, table_columns, table_exists
from workspace_database import WorkspaceDatabaseConnection
from workspace_schema import RELATION_TABLE


def normalize_relationship_payload(connection: WorkspaceDatabaseConnection, payload: dict, relation_key: str = "") -> dict:
    if not connection.read_only:
        ensure_relationship_table(connection)
    requested_key = relation_key or str(payload.get("relationKey", "")).strip()
    saved_payload: dict[str, Any] = {}
    if requested_key and table_exists(connection, RELATION_TABLE):
        saved = read_relationship_mutation_row(connection, requested_key)
        if saved:
            saved_payload = project_relationship_mutation_row(saved, preserve_mapping_shape=True)
            saved_payload.pop("relationKey")
    effective = {**saved_payload, **payload}
    left_table_key = str(effective.get("leftTableKey", "")).strip()
    right_table_key = str(effective.get("rightTableKey", "")).strip()
    endpoints_error = relationship_endpoints_error(connection, left_table_key, right_table_key)
    if endpoints_error:
        raise ValueError(endpoints_error)
    left_columns = set(table_columns(connection, left_table_key))
    right_columns = set(table_columns(connection, right_table_key))
    raw_mappings = effective.get("fieldMappings", [])
    if not isinstance(raw_mappings, list):
        raise ValueError("至少需要一组关联字段")
    mappings = normalize_relationship_mappings(raw_mappings, list(left_columns), list(right_columns))
    reference_mapping_error = relationship_reference_contract_error(
        connection,
        left_table_key,
        right_table_key,
        mappings,
    )
    if reference_mapping_error:
        raise ValueError(reference_mapping_error)
    talent_sync = normalize_relationship_talent_sync(
        left_table_key, right_table_key, mappings, effective.get("talentSync"), left_columns, right_columns,
    )

    join_type = str(effective.get("joinType", "left")).strip() or "left"
    if join_type not in VALID_RELATION_JOIN_TYPES:
        raise ValueError(f"不支持的关系类型：{join_type}")

    raw_relation_filters = effective.get("relationFilters", [])
    if not isinstance(raw_relation_filters, list):
        raise ValueError("关系限定条件格式错误")
    relation_filters = normalize_relation_filters(raw_relation_filters, list(left_columns), list(right_columns))
    if any(item["side"] != "right" for item in relation_filters):
        raise ValueError("关系级限定条件当前只支持右表")
    pre_aggregation = normalize_pre_aggregation(effective.get("preAggregation"), mappings, list(right_columns))
    require_pre_aggregation_field_types(connection, right_table_key, pre_aggregation)
    validation = effective.get("validation")
    if validation is not None:
        if not isinstance(validation, dict) or validation.get("status") not in VALID_RELATION_VALIDATION_STATUSES:
            raise ValueError("关系验证状态格式错误")
        if validation.get("status") == "validated" and (
            not str(validation.get("validatedAt", "")).strip()
            or not isinstance(validation.get("metrics"), dict)
        ):
            raise ValueError("已验证关系必须包含验证时间和预览指标")
    key = requested_key or f"rel_{uuid.uuid4().hex[:10]}"
    name = str(effective.get("name", "")).strip() or f"{left_table_key} -> {right_table_key}"
    return {
        "relationKey": key,
        "name": name,
        "leftTableKey": left_table_key,
        "rightTableKey": right_table_key,
        "fieldMappings": mappings,
        "relationFilters": relation_filters,
        "preAggregation": pre_aggregation,
        "validation": validation,
        "talentSync": talent_sync,
        "joinType": join_type,
        "enabled": bool(effective.get("enabled", True)),
    }


class RelationshipConflict(ValueError):
    def __init__(self, message: str, **details: Any):
        super().__init__(message)
        self.details = details


def _validate_for_reuse(connection: WorkspaceDatabaseConnection, relation: dict, timestamp: str) -> None:
    if (relation.get("validation") or {}).get("status") != "validated":
        return
    preview = build_relationship_preview(
        connection,
        relation["leftTableKey"],
        relation["rightTableKey"],
        relation["fieldMappings"],
        join_type=relation["joinType"],
        sample_limit=1,
        relation_filters=relation["relationFilters"],
        pre_aggregation=relation["preAggregation"],
    )
    metrics = preview["metrics"]
    issues = relationship_validation_issues(metrics)
    if issues:
        raise ValueError("关系预览未通过复用验证：" + "；".join(issues))
    relation["validation"] = {"status": "validated", "validatedAt": timestamp, "metrics": metrics}


def _migration_plan(
    connection: WorkspaceDatabaseConnection, current: dict, relation: dict, payload: dict,
) -> list[dict]:
    usage = find_relationship_widget_usage(connection, current, include_scope=True)
    if not usage:
        return []
    plan = build_relationship_widget_migration_plan(connection, current, relation)
    incompatible = [item for item in plan if not item["compatible"]]
    if not payload.get("force") or not payload.get("migrateWidgets"):
        raise RelationshipConflict(
            f"关系正在被 {len(usage)} 个看板组件使用。请选择另存为新关系，或确认迁移全部兼容组件。",
            affectedWidgets=usage, migrationPlan=plan,
            alternatives=["saveAsNew", "migrateCompatibleWidgets"], requiresForce=True, requiresMigration=True,
        )
    if incompatible:
        raise RelationshipConflict(
            f"有 {len(incompatible)} 个组件与新关系不兼容，未修改关系或组件。",
            affectedWidgets=usage, migrationPlan=plan, alternatives=["saveAsNew"], requiresMigration=True,
        )
    return plan


@dataclass(frozen=True)
class RelationshipSave:
    relation: dict
    payload: dict
    timestamp: str
    sort: int
    created_at: str
    provenance: dict
    check_usage: bool
    check_views: bool
    migration_plan: list[dict]

    def apply(self, target: WorkspaceDatabaseConnection, audit: AuditEventSpec, started_at: float) -> dict:
        """Recheck the reviewed revisions under the same transaction as the write and its history."""
        relation = self.relation
        key = relation["relationKey"]
        validate_relationship_edit(
            target, self.payload, key, find_relationship_widget_usage if self.check_usage else None,
            check_views=self.check_views,
        )
        persist_relationship(
            target, relation, sort=self.sort, created_at=self.created_at,
            timestamp=self.timestamp, provenance=self.provenance,
        )
        migrated = self._migrate_widgets(target, audit)
        trigger = self.payload.get("validationTrigger") or "manual"
        receipt = record_relationship_validation(
            target,
            key,
            relation.get("validation") or {"status": "draft"},
            trigger=str(trigger),
            source_job_key=str(self.payload.get("sourceJobKey") or ""),
            source_audit_event_key=audit.event_key,
        )
        record_system_event(
            target,
            "relationship-validation",
            "success" if receipt["status"] == "validated" else "draft",
            duration_ms=(time.perf_counter() - started_at) * 1000,
            object_type="relationship",
            object_key=key,
            details={"status": receipt["status"], "trigger": trigger, "migratedWidgets": len(migrated)},
        )
        return {"validationReceipt": receipt, "migratedWidgets": migrated}

    def _migrate_widgets(self, target: WorkspaceDatabaseConnection, audit: AuditEventSpec) -> list[dict]:
        if not self.migration_plan:
            return []
        dashboards = sorted({item["dashboardKey"] for item in self.migration_plan})

        def snapshot(summary: str) -> None:
            for dashboard in dashboards:
                record_dashboard_version(
                    target, dashboard, actor=audit.actor, action_log_key=audit.request_key, summary=summary,
                )

        snapshot("关联组件迁移前快照")
        migrated = migrate_relationship_widgets(target, self.migration_plan, self.relation, self.timestamp)
        snapshot(f"迁移关联组件 · {self.relation['name']}")
        return migrated

    def receipt(self, connection: WorkspaceDatabaseConnection, outcome: AuditedMutationResult[dict]) -> dict | None:
        key = self.relation["relationKey"]
        if outcome.value is None:
            validation = relationship_validation_receipt_for_audit(connection, key, outcome.event_key)
            if validation is None:
                return None
            migrated = []
        else:
            validation = outcome.value["validationReceipt"]
            migrated = outcome.value["migratedWidgets"]
        fields = {
            "savedRelationship": key,
            "relationshipValidationReceipt": validation,
            "committed": True,
            "audit": outcome.receipt(),
        }
        if migrated:
            fields["relationshipMigrationReceipt"] = {
                "affectedCount": len(self.migration_plan), "migratedCount": len(migrated), "widgets": migrated,
            }
        return fields


def prepare_relationship_save(
    connection: WorkspaceDatabaseConnection, payload: dict, timestamp: str,
) -> RelationshipSave:
    relation = normalize_relationship_payload(connection, payload)
    _validate_for_reuse(connection, relation, timestamp)
    existing = read_relationship_mutation_row(connection, relation["relationKey"], with_save_metadata=True)
    plan = []
    check_usage = False
    if existing:
        current = project_relationship_mutation_row(existing)
        check_usage = scoped_relationship_signature(current) != scoped_relationship_signature(relation)
        if check_usage:
            plan = _migration_plan(connection, current, relation, payload)
    sort = existing["排序"] if existing else next_sort(connection, RELATION_TABLE)
    created_at = existing["创建时间"] if existing else timestamp
    incoming = payload.get("domainEnhancementSource")
    provenance = resolve_domain_enhancement_source(
        incoming,
        existing[DOMAIN_ENHANCEMENT_SOURCE_COLUMN] if existing else None,
        actor=payload.get("createdBy") or payload.get("changeSource") or ("agent" if incoming else "manual"),
        timestamp=timestamp,
    )
    return RelationshipSave(
        relation=relation, payload=payload, timestamp=timestamp, sort=sort, created_at=created_at,
        provenance=provenance, check_usage=check_usage,
        check_views=check_usage or bool(existing and bool(existing["启用"]) != relation["enabled"]),
        migration_plan=plan,
    )


def create_relationship(
    target: WorkspaceDatabaseConnection, relation: dict, *, sort: int, timestamp: str,
) -> dict:
    """Insert only. Replays skip this check as part of the caller's audited mutation."""
    key = relation["relationKey"]
    if relationship_key_exists(target, key):
        raise RelationshipConflict(f"关系键已存在：{key}")
    persist_relationship(target, relation, sort=sort, created_at=timestamp, timestamp=timestamp)
    return {"relationKey": key}


def relationship_delete_impact(
    connection: WorkspaceDatabaseConnection, key: str, *, include_scope: bool, force: bool,
) -> tuple[dict | None, list[dict]]:
    if include_scope:
        row = read_relationship_mutation_row(connection, key)
        relation = project_relationship_mutation_row(row) if row is not None else None
    else:
        # CLI references also match historical keys via exact text comparison.
        relation = load_relationship(connection, key)
    if relation is None:
        return None, []
    usage = find_relationship_widget_usage(connection, relation, include_scope=include_scope)
    if usage and not force:
        raise RelationshipConflict(
            f"关系正在被 {len(usage)} 个看板组件使用。确认只删除关系元数据并保留组件独立配置后再继续。",
            affectedWidgets=usage, requiresForce=True,
        )
    return relation, usage


def delete_reviewed_relationship(target: WorkspaceDatabaseConnection, key: str, payload: dict) -> int:
    validate_relationship_edit(target, payload, key, find_relationship_widget_usage, check_views=True)
    return delete_relationship(target, key)
