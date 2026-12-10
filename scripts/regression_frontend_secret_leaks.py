import json
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TMP_ROOT = ROOT / "tmp"
TMP_ROOT.mkdir(parents=True, exist_ok=True)
USER_WORKSPACE_KEY = "regression-user"
WORKSPACE_KEY = "regression-main"
sys.path.insert(0, str(ROOT))

import dashboard_server
from bi_metadata import ensure_local_secret_table
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor
from system_status_service import build_system_status
from export_dashboard_data import build_payload
from workspace_database import WorkspaceDatabaseConnection, workspace_database
from workspace_schema import LOCAL_SECRET_TABLE


SECRET_MARKERS = [
    "FRONTEND_REGRESSION_LLM_KEY",
    "FRONTEND_REGRESSION_DOUYIN_COOKIE",
    "FRONTEND_REGRESSION_CONNECTOR_KEY",
    "FRONTEND_REGRESSION_CONNECTOR_TOKEN",
]


def insert_local_secrets(connection: WorkspaceDatabaseConnection) -> None:
    connection.execute(
        f"""
        INSERT INTO "{LOCAL_SECRET_TABLE}"
        ("凭据键", "凭据JSON", "创建时间", "更新时间")
        VALUES (?, ?, '2026-06-11T00:00:00', '2026-06-11T00:00:00')
        """,
        (
            "llm_deepseek",
            json.dumps(
                {
                    "provider": "deepseek",
                    "baseUrl": "https://api.deepseek.com",
                    "model": "deepseek-v4-pro",
                    "apiKey": "FRONTEND_REGRESSION_LLM_KEY",
                    "thinking": True,
                    "reasoningEffort": "high",
                },
                ensure_ascii=False,
            ),
        ),
    )
    connection.execute(
        f"""
        INSERT INTO "{LOCAL_SECRET_TABLE}"
        ("凭据键", "凭据JSON", "创建时间", "更新时间")
        VALUES (?, ?, '2026-06-11T00:00:00', '2026-06-11T00:00:00')
        """,
        (
            "douyin_auth",
            json.dumps({"cookie": "sessionid=FRONTEND_REGRESSION_DOUYIN_COOKIE;"}, ensure_ascii=False),
        ),
    )


def insert_connector_secret(connection: WorkspaceDatabaseConnection) -> None:
    connection.execute(
        """
        INSERT INTO "数据连接器"
        ("连接器键", "连接器名称", "连接器类型", "提供方", "状态",
         "配置JSON", "调度JSON", "最近同步时间", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, ?, '', 998, '2026-06-11T00:00:00', '2026-06-11T00:00:00')
        """,
        (
            "frontend_secret_regression_connector",
            "frontend secret regression connector",
            "api",
            "regression",
            "draft",
            json.dumps(
                {
                    "endpoint": "https://example.invalid",
                    "apiKey": "FRONTEND_REGRESSION_CONNECTOR_KEY",
                    "headers": {"Authorization": "Bearer FRONTEND_REGRESSION_CONNECTOR_TOKEN"},
                },
                ensure_ascii=False,
            ),
            json.dumps({"cookie": "FRONTEND_REGRESSION_CONNECTOR_TOKEN"}, ensure_ascii=False),
        ),
    )


def assert_no_marker(label: str, payload: object) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    leaked = [marker for marker in SECRET_MARKERS if marker in text]
    if leaked:
        raise AssertionError(f"{label} leaked secret markers: {', '.join(leaked)}")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="abcd-frontend-secret-leaks-", dir=TMP_ROOT) as temp_dir:
        temp_path = Path(temp_dir)
        db_path = temp_path / "frontend_secret_leak_regression.duckdb"
        load_duckdb(ROOT).connect(str(db_path)).close()
        descriptor = WorkspaceStorageDescriptor(
            "duckdb",
            db_path,
            USER_WORKSPACE_KEY,
            WORKSPACE_KEY,
        )
        with workspace_database(
            descriptor,
            purpose="regression-frontend-secret-leaks",
            project_root=ROOT,
        ) as connection:
            ensure_local_secret_table(connection)
            dashboard_server.ensure_connector_table(connection)
            insert_local_secrets(connection)
            insert_connector_secret(connection)
            connection.commit()

            system_status = build_system_status(
                connection,
                db_path,
                user_workspace_key=USER_WORKSPACE_KEY,
                workspace_key=WORKSPACE_KEY,
                project_root=temp_path,
            )
            dashboard_payload = build_payload(connection)
            config_export = dashboard_server.export_metadata_config(connection)

            assert_no_marker("dashboard payload", dashboard_payload)
            assert_no_marker("system status", system_status)
            assert_no_marker("config export", config_export)

            llm_status = dashboard_payload.get("config", {}).get("llmStatus", {})
            if llm_status.get("apiKeyLength") != len("FRONTEND_REGRESSION_LLM_KEY"):
                raise AssertionError("dashboard payload should expose only LLM key length")
            connectors = dashboard_payload.get("config", {}).get("connectors", [])
            target = next(
                (item for item in connectors if item.get("connectorKey") == "frontend_secret_regression_connector"),
                None,
            )
            if not target:
                raise AssertionError("regression connector missing from dashboard payload")
            if target.get("config", {}).get("apiKey") != "__REDACTED_LOCAL_SECRET__":
                raise AssertionError("dashboard payload connector apiKey was not redacted")


if __name__ == "__main__":
    main()
