from __future__ import annotations

import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from business_knowledge import (  # noqa: E402
    BusinessKnowledgeError,
    build_business_context,
    create_knowledge,
    delete_knowledge,
    ensure_business_knowledge_table,
    get_knowledge,
    list_knowledge,
    update_knowledge,
)
from runtime_dependencies import load_duckdb  # noqa: E402
from storage_engine import WorkspaceStorageDescriptor  # noqa: E402
from workspace_database import connect_workspace_database  # noqa: E402


def open_duckdb(name: str):
    temp_root = ROOT / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.TemporaryDirectory(prefix=f"abcd-{name}-duckdb-", dir=temp_root)
    database = Path(temporary.name) / f"{name}.duckdb"
    load_duckdb(ROOT).connect(str(database)).close()
    connection = connect_workspace_database(
        WorkspaceStorageDescriptor("duckdb", database, "user-a", name),
        purpose="business-knowledge-regression",
        project_root=ROOT,
    )
    return connection, temporary


connection, connection_temporary = open_duckdb("business-knowledge")
ensure_business_knowledge_table(connection)

percent_rule = create_knowledge(connection, {
    "knowledgeKey": "rule_percent",
    "kind": "business-rule",
    "name": "百分比内部值",
    "body": "百分比条件在公式中使用 0-1 内部值，20% 等于 0.2。",
    "structure": {"unit": "ratio", "aliases": ["比例", "百分比"], "formulaHint": "20% -> 0.2"},
    "bindings": {"tables": ["table_31"], "fields": [{"tableKey": "table_31", "field": "退款金额比例"}]},
    "priority": 100,
}, actor="tester", timestamp="2026-07-14T00:00:00")
assert percent_rule["version"] == 1

create_knowledge(connection, {
    "knowledgeKey": "note_refund",
    "kind": "analysis-note",
    "name": "退款分析备注",
    "body": "退款统计只看售后状态包含退款成功的记录。",
    "bindings": {"tables": ["table_31"]},
    "priority": 60,
}, actor="tester")

create_knowledge(connection, {
    "knowledgeKey": "other_table",
    "kind": "business-rule",
    "name": "其他表同名比例",
    "body": "不应进入售后分析。",
    "bindings": {"tables": ["table_99"], "fields": [{"tableKey": "table_99", "field": "退款金额比例"}]},
    "priority": 100,
}, actor="tester")

disabled = create_knowledge(connection, {
    "knowledgeKey": "disabled",
    "kind": "business-rule",
    "name": "禁用规则",
    "body": "不应命中。",
    "enabled": False,
}, actor="tester")
assert disabled["enabled"] is False

for knowledge_key, status, effective_at, expires_at in (
    ("draft_rule", "draft", "", ""),
    ("archived_rule", "archived", "", ""),
    ("future_rule", "active", "2026-07-15T00:00:00", ""),
    ("expired_rule", "active", "", "2026-07-14T06:00:00"),
):
    create_knowledge(connection, {
        "knowledgeKey": knowledge_key,
        "kind": "business-rule",
        "name": knowledge_key,
        "body": "不应进入当前上下文。",
        "status": status,
        "effectiveAt": effective_at,
        "expiresAt": expires_at,
        "bindings": {"tables": ["table_31"]},
    }, actor="tester")

context = build_business_context(
    connection,
    prompt="统计退款金额比例低于20%的记录",
    table_keys=["table_31"],
    fields=[("table_31", "退款金额比例")],
    character_budget=1000,
    timestamp="2026-07-14T12:00:00",
)
keys = context["receipt"]["knowledgeKeys"]
assert "rule_percent" in keys
assert "note_refund" in keys
assert "other_table" not in keys
assert "disabled" not in keys
assert {"draft_rule", "archived_rule", "future_rule", "expired_rule"}.isdisjoint(keys)
assert "20% 等于 0.2" in next(item["text"] for item in context["entries"] if item.get("knowledgeKey") == "rule_percent")
references = {item["knowledgeKey"]: item for item in context["receipt"]["references"] if item["knowledgeKey"]}
assert references["rule_percent"]["name"] == "百分比内部值"
assert references["rule_percent"]["kind"] == "business-rule"
assert references["note_refund"]["name"] == "退款分析备注"

create_knowledge(connection, {
    "knowledgeKey": "budget_high",
    "kind": "business-rule",
    "name": "高优先规则",
    "body": "高优先内容。",
    "bindings": {"tables": ["table_77"]},
    "priority": 100,
}, actor="tester")
create_knowledge(connection, {
    "knowledgeKey": "budget_low",
    "kind": "business-rule",
    "name": "低优先规则",
    "body": "低优先内容。",
    "bindings": {"tables": ["table_77"]},
    "priority": 1,
}, actor="tester")
budget_context = build_business_context(
    connection,
    prompt="预算规则",
    table_keys=["table_77"],
    character_budget=60,
    timestamp="2026-07-14T12:00:00",
)
assert budget_context["receipt"]["knowledgeKeys"] == ["budget_high"]
assert [item["name"] for item in budget_context["receipt"]["references"]] == ["高优先规则"]
assert budget_context["receipt"]["omittedCount"] == 1
assert budget_context["receipt"]["characterUsed"] <= budget_context["receipt"]["characterBudget"]

updated = update_knowledge(connection, "rule_percent", {"priority": 90}, actor="tester", expected_version=1)
assert updated["version"] == 2 and updated["priority"] == 90
try:
    update_knowledge(connection, "rule_percent", {"priority": 80}, expected_version=1)
except BusinessKnowledgeError as error:
    assert error.code == "KNOWLEDGE_VERSION_CONFLICT"
else:
    raise AssertionError("expected version conflict")

deleted = delete_knowledge(connection, "other_table")
assert deleted["knowledgeKey"] == "other_table"
assert {item["knowledgeKey"] for item in list_knowledge(connection, include_archived=True)} == {
    "rule_percent", "note_refund", "disabled", "draft_rule", "archived_rule",
    "future_rule", "expired_rule", "budget_high", "budget_low"
}

# Fresh schema creation and the row mutation must remain inside the caller transaction.
fresh_connection, fresh_temporary = open_duckdb("business-knowledge-fresh")
fresh_connection.execute("BEGIN")
create_knowledge(fresh_connection, {
    "knowledgeKey": "rolled_back_create", "kind": "business-rule",
    "name": "回滚创建", "body": "不会提交",
})
assert fresh_connection.in_transaction
fresh_connection.rollback()
assert get_knowledge(fresh_connection, "rolled_back_create") is None
fresh_connection.close()
fresh_temporary.cleanup()

connection.commit()
connection.execute("BEGIN")
rolled_back_update = update_knowledge(connection, "rule_percent", {"priority": 70}, expected_version=2)
assert rolled_back_update["version"] == 3 and connection.in_transaction
connection.rollback()
assert get_knowledge(connection, "rule_percent")["priority"] == 90
assert get_knowledge(connection, "rule_percent")["version"] == 2

connection.execute("BEGIN")
delete_knowledge(connection, "note_refund")
assert connection.in_transaction and get_knowledge(connection, "note_refund") is None
connection.rollback()
assert get_knowledge(connection, "note_refund") is not None

# Existing callers that use ``with connection`` retain their commit-on-success behavior.
with connection:
    create_knowledge(connection, {
        "knowledgeKey": "caller_context", "kind": "analysis-note",
        "name": "调用方提交", "body": "由连接上下文提交",
    })
assert not connection.in_transaction
assert get_knowledge(connection, "caller_context")["version"] == 1

connection.close()
connection_temporary.cleanup()
print("business knowledge regression: ok")
