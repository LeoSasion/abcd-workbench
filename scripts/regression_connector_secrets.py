import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
TMP_ROOT = ROOT / "tmp"
TMP_ROOT.mkdir(parents=True, exist_ok=True)
USER_WORKSPACE_KEY = "user-main"
WORKSPACE_KEY = "main"
PLACEHOLDER = "__REDACTED_LOCAL_SECRET__"
sys.path.insert(0, str(ROOT))

import dashboard_server
from bi_cli import load_connectors, validate_config
from bi_metadata import ensure_theme_palette_table
from scripts.lib.regression_fixtures import ensure_fixture_catalog_tables
from connector_sync import (
    CONNECTOR_EXECUTOR_PAUSED,
    CONNECTOR_SCHEDULING_PAUSED,
    ConnectorCapabilityError,
    connector_capabilities,
    ensure_connector_table,
    load_connector,
    sync_connector,
    upsert_connector_settings,
)
from export_dashboard_data import load_app_config
from import_dashboard_data import ensure_import_policy_table
from portable_config import CONFIG_TABLES
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor, workspace_store
from system_status_service import validate_system_config
from workspace_database import (
    WorkspaceDatabaseConnection,
    database_table_exists,
    workspace_database,
)
from workspace_schema import NAV_TABLE, TABLE_FIELD_TABLE


def workspace_descriptor(db_path: Path) -> WorkspaceStorageDescriptor:
    return WorkspaceStorageDescriptor(
        "duckdb",
        db_path,
        USER_WORKSPACE_KEY,
        WORKSPACE_KEY,
    )


def open_workspace(db_path: Path, *, purpose: str):
    return workspace_database(
        workspace_descriptor(db_path),
        purpose=purpose,
        project_root=ROOT,
    )


def initialize_fixture_workspace(connection: WorkspaceDatabaseConnection) -> None:
    ensure_fixture_catalog_tables(connection)
    connection.execute('CREATE TABLE "table_35" ("达人ID" TEXT, "金额" DOUBLE)')
    connection.execute('CREATE TABLE "达人映射" ("达人ID" TEXT PRIMARY KEY, "达人昵称" TEXT)')
    connection.execute('INSERT INTO "table_35" VALUES (?, ?)', ("talent-1", 128.0))
    connection.execute('INSERT INTO "达人映射" VALUES (?, ?)', ("talent-1", "回归达人"))
    connection.execute(
        f'''
        INSERT INTO "{NAV_TABLE}"
        ("模块键", "模块名称", "模块类型", "数据表键", "排序", "创建时间", "更新时间")
        VALUES (?, ?, 'table', ?, 10, ?, ?)
        ''',
        ("module_35", "连接器回归业务表", "table_35", "2026-08-31T00:00:00", "2026-08-31T00:00:00"),
    )
    connection.executemany(
        f'''
        INSERT INTO "{TABLE_FIELD_TABLE}"
        ("数据表键", "字段名", "显示名", "字段类型", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ''',
        [
            ("table_35", "达人ID", "达人ID", "text", 10, "2026-08-31T00:00:00", "2026-08-31T00:00:00"),
            ("table_35", "金额", "金额", "number", 20, "2026-08-31T00:00:00", "2026-08-31T00:00:00"),
        ],
    )
    ensure_import_policy_table(connection)
    dashboard_server.ensure_dashboard_tables(connection)
    dashboard_server.ensure_relationship_table(connection)
    dashboard_server.ensure_connector_table(connection)
    dashboard_server.ensure_ai_metadata_tables(connection)
    dashboard_server.ensure_user_preferences_table(connection)
    ensure_theme_palette_table(connection)
    connection.execute(
        f'''
        INSERT INTO "{dashboard_server.RELATION_TABLE}"
        ("关系键", "关系名称", "左数据表键", "右数据表键", "字段映射JSON",
         "关系作用域JSON", "连接类型", "启用", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, '{{}}', 'lookup', 1, 10, ?, ?)
        ''',
        (
            "regression_valid_talent_join",
            "业务表达人映射",
            "table_35",
            "达人映射",
            json.dumps([{"leftField": "达人ID", "rightField": "达人ID"}], ensure_ascii=False),
            "2026-08-31T00:00:00",
            "2026-08-31T00:00:00",
        ),
    )
    connection.commit()


def insert_secret_connector(connection: WorkspaceDatabaseConnection) -> None:
    endpoint = (
        "https://regression-user:REGRESSION_URLPASS@example.invalid/orders"
        "?region=cn&access_token=REGRESSION_URLTOKEN"
    )
    dsn = "postgresql://regression:REGRESSION_DBPASS@db.invalid/analytics"
    connection_string = (
        "Server=db.invalid;Database=analytics;User Id=regression;"
        "Password=REGRESSION_CONNPASS"
    )
    database_url = "mysql://regression:REGRESSION_DATABASEPASS@db.invalid/analytics"
    webhook_url = "https://hooks.invalid/ready?api_key=REGRESSION_WEBHOOK_KEY"
    private_key = "-----BEGIN PRIVATE KEY----- REGRESSION_PRIVATEKEY -----END PRIVATE KEY-----"
    ssh_private_key = "REGRESSION_SSH_PRIVATEKEY"
    signing_key = "REGRESSION_SIGNING_KEY"
    passphrase = "REGRESSION_PASSPHRASE"
    signed_url = (
        "https://bucket.invalid/object?X-Amz-Credential=REGRESSION_AMZ_CREDENTIAL"
        "&X-Amz-Signature=REGRESSION_AMZ_SIGNATURE"
    )
    azure_signed_url = "https://blob.invalid/object?sp=r&sig=REGRESSION_AZURE_SIGNATURE"
    azure_storage_endpoint = (
        "DefaultEndpointsProtocol=https;AccountName=regression;"
        "AccountKey=REGRESSION_ACCOUNT_KEY;EndpointSuffix=core.windows.net"
    )
    subscription_key = "REGRESSION_SUBSCRIPTION_KEY"
    pfx = "REGRESSION_PFX_CONTAINER"
    pkcs12 = "REGRESSION_PKCS12_CONTAINER"
    key_store = "REGRESSION_KEYSTORE_CONTAINER"
    disguised_private_key = (
        "-----BEGIN PRIVATE KEY----- REGRESSION_DISGUISED_PRIVATEKEY -----END PRIVATE KEY-----"
    )
    auth = "Basic REGRESSION_BASIC_AUTH"
    bearer = "REGRESSION_BEARER_CREDENTIAL"
    session_id = "REGRESSION_SESSION_ID"
    basic_authorization_value = "Basic REGRESSION_EMBEDDED_BASIC_AUTH"
    bearer_authorization_value = "Bearer REGRESSION_EMBEDDED_BEARER_AUTH"
    connection.execute(
        """
        INSERT INTO "数据连接器"
        ("连接器键", "连接器名称", "连接器类型", "提供方", "状态",
         "配置JSON", "调度JSON", "最近同步时间", "排序", "创建时间", "更新时间")
        VALUES (?, ?, ?, ?, ?, ?, ?, '', 999, '2026-06-11T00:00:00', '2026-06-11T00:00:00')
        """,
        (
            "secret_regression_connector",
            "secret regression connector",
            "api",
            "regression",
            "draft",
            json.dumps(
                {
                    "endpoint": endpoint,
                    "apiKey": "REGRESSION_API_KEY",
                    "headers": {
                        "Authorization": "Bearer REGRESSION_TOKEN",
                        "Ocp-Apim-Subscription-Key": subscription_key,
                    },
                    "nested": [{"password": "REGRESSION_PASSWORD"}],
                    "dsn": dsn,
                    "connectionString": connection_string,
                    "databaseUrl": database_url,
                    "privateKey": private_key,
                    "sshPrivateKey": ssh_private_key,
                    "signingKey": signing_key,
                    "passphrase": passphrase,
                    "azureStorageEndpoint": azure_storage_endpoint,
                    "pfx": pfx,
                    "pkcs12": pkcs12,
                    "keyStore": key_store,
                    "certificateMaterial": disguised_private_key,
                    "auth": auth,
                    "bearer": bearer,
                    "sessionId": session_id,
                    "proxySetting": basic_authorization_value,
                    "identityHeader": bearer_authorization_value,
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "refreshToken": "REGRESSION_REFRESH",
                    "webhookUrl": webhook_url,
                    "signedUrl": signed_url,
                    "azureSignedUrl": azure_signed_url,
                    "cron": "daily",
                },
                ensure_ascii=False,
            ),
        ),
    )
    connection.commit()


def fetch_connector_payload(db_path: Path) -> tuple[dict, dict]:
    with open_workspace(db_path, purpose="regression-fetch-connector-secret") as connection:
        row = connection.execute(
            'SELECT "配置JSON", "调度JSON" FROM "数据连接器" WHERE "连接器键" = ?',
            ("secret_regression_connector",),
        ).fetchone()
    if not row:
        raise AssertionError("missing regression connector after apply-config")
    return json.loads(row[0]), json.loads(row[1])


def assert_no_secret_leak(label: str, text: str, minimum_placeholder_count: int) -> None:
    if "REGRESSION_" in text:
        raise AssertionError(f"{label} leaked connector secret")
    if text.count(PLACEHOLDER) < minimum_placeholder_count:
        raise AssertionError(f"{label} did not redact expected connector fields")


def assert_dashboard_data_connector_is_redacted(connection: WorkspaceDatabaseConnection) -> None:
    dashboard_config = load_app_config(connection)
    dashboard_text = json.dumps({"config": dashboard_config}, ensure_ascii=False)
    assert_no_secret_leak("dashboard-data", dashboard_text, 26)
    connector = next(
        item for item in dashboard_config["connectors"]
        if item.get("connectorKey") == "secret_regression_connector"
    )
    runtime_connector = load_connector(connection, connector["connectorKey"])
    cli_connector = next(item for item in load_connectors(connection) if item["connectorKey"] == connector["connectorKey"])
    assert runtime_connector == cli_connector
    assert list(runtime_connector) == list(cli_connector) == list(connector)
    public_metadata = {key: value for key, value in connector.items() if key not in {"config", "schedule"}}
    assert public_metadata == {key: runtime_connector[key] for key in public_metadata}
    assert runtime_connector["type"] == "api" and runtime_connector["status"] == "draft"
    assert runtime_connector["capabilities"] == {
        "configurable": False, "executable": False, "scheduling": False,
        "code": CONNECTOR_EXECUTOR_PAUSED, "reason": "执行器暂停，仅保留历史配置",
    }
    assert runtime_connector["config"]["apiKey"] == "REGRESSION_API_KEY"
    assert runtime_connector["schedule"]["refreshToken"] == "REGRESSION_REFRESH"

    redacted_config = connector["config"]
    redacted_schedule = connector["schedule"]
    expected_redacted_fields = {
        "endpoint": redacted_config.get("endpoint"),
        "apiKey": redacted_config.get("apiKey"),
        "Authorization": redacted_config.get("headers", {}).get("Authorization"),
        "Ocp-Apim-Subscription-Key": redacted_config.get("headers", {}).get("Ocp-Apim-Subscription-Key"),
        "nested password": redacted_config.get("nested", [{}])[0].get("password"),
        "dsn": redacted_config.get("dsn"),
        "connectionString": redacted_config.get("connectionString"),
        "databaseUrl": redacted_config.get("databaseUrl"),
        "privateKey": redacted_config.get("privateKey"),
        "sshPrivateKey": redacted_config.get("sshPrivateKey"),
        "signingKey": redacted_config.get("signingKey"),
        "passphrase": redacted_config.get("passphrase"),
        "azureStorageEndpoint": redacted_config.get("azureStorageEndpoint"),
        "pfx": redacted_config.get("pfx"),
        "pkcs12": redacted_config.get("pkcs12"),
        "keyStore": redacted_config.get("keyStore"),
        "certificateMaterial": redacted_config.get("certificateMaterial"),
        "auth": redacted_config.get("auth"),
        "bearer": redacted_config.get("bearer"),
        "sessionId": redacted_config.get("sessionId"),
        "embedded Basic authorization": redacted_config.get("proxySetting"),
        "embedded Bearer authorization": redacted_config.get("identityHeader"),
        "refreshToken": redacted_schedule.get("refreshToken"),
        "webhookUrl": redacted_schedule.get("webhookUrl"),
        "signedUrl": redacted_schedule.get("signedUrl"),
        "azureSignedUrl": redacted_schedule.get("azureSignedUrl"),
    }
    failed = [
        name for name, value in expected_redacted_fields.items()
        if value != PLACEHOLDER
    ]
    if failed:
        raise AssertionError("dashboard-data did not redact: " + ", ".join(failed))


def assert_connector_catalog_order(db_path: Path) -> None:
    load_duckdb(ROOT).connect(str(db_path)).close()
    with open_workspace(db_path, purpose="regression-connector-catalog-order") as connection:
        assert load_app_config(connection)["connectors"] == []
        assert not database_table_exists(connection, "数据连接器")
        assert load_connectors(connection) == []
        assert database_table_exists(connection, "数据连接器")
        connection.executemany(
            'INSERT INTO "数据连接器" ("连接器键", "连接器名称", "连接器类型", "排序", "创建时间", "更新时间") '
            "VALUES (?, ?, 'file', ?, '', '')",
            [("earlier-id", "shared-name", 20), ("tie-id", "同排序", 10), ("shared-name", "精确键", 10)],
        )
        expected = ["tie-id", "shared-name", "earlier-id"]
        assert [item["connectorKey"] for item in load_connectors(connection)] == expected
        assert [item["connectorKey"] for item in load_app_config(connection)["connectors"]] == expected
        assert load_connector(connection, "shared-name")["connectorKey"] == "earlier-id"


def assert_invalid_connector_export_is_fail_closed(db_path: Path, temp_path: Path) -> None:
    cases = [
        ("malformed", 'REGRESSION_MALFORMED_SECRET:{"apiKey":"unterminated"', "REGRESSION_MALFORMED_SECRET"),
        ("scalar", json.dumps("REGRESSION_SCALAR_SECRET"), "REGRESSION_SCALAR_SECRET"),
        ("list", json.dumps(["REGRESSION_LIST_SECRET"]), "REGRESSION_LIST_SECRET"),
    ]
    for case_name, raw_value, secret_marker in cases:
        with open_workspace(db_path, purpose=f"regression-invalid-connector-{case_name}") as connection:
            connection.execute(
                'UPDATE "数据连接器" SET "配置JSON" = ?, "调度JSON" = ? WHERE "连接器键" = ?',
                (raw_value, raw_value, "secret_regression_connector"),
            )
            connection.commit()
            web_payload = dashboard_server.export_metadata_config(connection)
        web_text = json.dumps(web_payload, ensure_ascii=False)
        if secret_marker in web_text:
            raise AssertionError(f"web export leaked {case_name} connector JSON")
        web_row = next(
            row for row in web_payload["tables"]["数据连接器"]
            if row.get("连接器键") == "secret_regression_connector"
        )
        if json.loads(web_row["配置JSON"]) != PLACEHOLDER or json.loads(web_row["调度JSON"]) != PLACEHOLDER:
            raise AssertionError(f"web export did not fail closed for {case_name} connector JSON: {web_row}")

        cli_out = temp_path / f"{case_name}_config_export.json"
        subprocess.run(
            [sys.executable, str(ROOT / "bi_cli.py"), "--db", str(db_path), "--json", "export-config", str(cli_out)],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        cli_text = cli_out.read_text(encoding="utf-8")
        if secret_marker in cli_text:
            raise AssertionError(f"CLI export leaked {case_name} connector JSON")
        cli_payload = json.loads(cli_text)
        cli_row = next(
            row for row in cli_payload["tables"]["数据连接器"]
            if row.get("连接器键") == "secret_regression_connector"
        )
        if json.loads(cli_row["配置JSON"]) != PLACEHOLDER or json.loads(cli_row["调度JSON"]) != PLACEHOLDER:
            raise AssertionError(f"CLI export did not fail closed for {case_name} connector JSON: {cli_row}")


def assert_connector_metadata_validation(db_path: Path) -> None:
    connector_key = "secret_regression_connector"
    with open_workspace(db_path, purpose="regression-connector-validation") as connection:
        connection.execute(
            'UPDATE "数据连接器" SET "连接器名称" = ?, "连接器类型" = ?, "状态" = ?, "配置JSON" = ?, "调度JSON" = ? '
            'WHERE "连接器键" = ?',
            ("  ", "unknown-type", "unknown-status", "[]", "null", connector_key),
        )
        status_errors, _ = validate_system_config(connection, load_app_config(connection))
        cli_errors, _ = validate_config(connection, initialize_schema=False)
        connection.rollback()

    expected = [
        f"连接器名称为空：{connector_key}",
        f"连接器类型无效：{connector_key} -> unknown-type",
        f"连接器状态无效：{connector_key} -> unknown-status",
    ]
    assert [error for error in status_errors if connector_key in error] == expected
    assert [error for error in cli_errors if connector_key in error] == [
        *expected,
        f"连接器配置 JSON 无效：{connector_key}",
        f"连接器调度 JSON 无效：{connector_key}",
    ]


def snapshot_config_tables(db_path: Path) -> dict[str, list[dict]]:
    with open_workspace(db_path, purpose="regression-config-snapshot") as connection:
        return {
            table_name: [
                {column: row[column] for column in row.keys()}
                for row in connection.execute(f'SELECT * FROM "{table_name}" ORDER BY ALL')
            ]
            for table_name in CONFIG_TABLES
            if database_table_exists(connection, table_name)
        }


def ready_workspace_snapshot_stub(request_key: str, reason: str) -> dict:
    return {
        "snapshotKey": f"snapshot-{request_key}",
        "status": "ready",
        "label": "应用配置前 · 连接器回归",
        "reason": reason,
        "requestKey": request_key,
        "manifestSha256": "a" * 64,
        "database": {"sha256": "b" * 64, "sizeBytes": 4096},
        "scope": {
            "userWorkspaceKey": "user-main",
            "workspaceKey": "main",
            "workspaceName": "连接器回归沙盒",
        },
        "createdBy": {"actor": "regression", "role": "owner", "source": "frontend"},
        "createdAt": "2026-08-12T00:00:00",
    }


def assert_duckdb_connector_connection_contract(temp_path: Path) -> None:
    duckdb_path = temp_path / "connector-sync-contract.duckdb"
    load_duckdb(ROOT).connect(str(duckdb_path)).close()
    descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        duckdb_path,
        "connector-regression-user",
        "connector-regression-workspace",
    )
    with workspace_database(
        descriptor,
        purpose="regression-connector-sync-contract",
        project_root=ROOT,
    ) as connection:
        ensure_connector_table(connection)
        connection.execute(
            f'''INSERT INTO "{dashboard_server.CONNECTOR_TABLE}" (
                "连接器键", "连接器名称", "连接器类型", "提供方", "状态",
                "配置JSON", "调度JSON", "最近同步时间", "排序", "创建时间", "更新时间"
            ) VALUES (?, ?, ?, ?, ?, ?, ?, '', 1, ?, ?)''',
            (
                "secret_regression_connector",
                "paused api connector",
                "api",
                "regression",
                "active",
                "{}",
                "{}",
                "2026-08-31T00:00:00",
                "2026-08-31T00:00:00",
            ),
        )
        connection.commit()
        try:
            sync_connector(
                "secret_regression_connector",
                connection=connection,
                request_key="connector-paused-executor-regression",
                user_workspace_key="connector-regression-user",
                workspace_key="connector-regression-workspace",
            )
        except ConnectorCapabilityError as error:
            if error.code != CONNECTOR_EXECUTOR_PAUSED:
                raise AssertionError(f"non-file sync returned the wrong code: {error.code}") from error
        else:
            raise AssertionError("non-file connector sync unexpectedly succeeded")
        try:
            sync_connector(
                "secret_regression_connector",
                connection=connection,
                request_key="connector-scope-mismatch-regression",
                user_workspace_key="other-user",
                workspace_key="connector-regression-workspace",
            )
        except ValueError as error:
            if "作用域不一致" not in str(error):
                raise
        else:
            raise AssertionError("connector sync must reject a mismatched dual workspace scope")

        connector_settings = {
            "connector_type": "file",
            "provider": "regression",
            "status": "active",
            "config": {"note": "回归配置"},
            "schedule": {"mode": "manual"},
        }
        upsert_connector_settings(
            connection,
            "settings-regression",
            name="原连接器设置",
            sort=6,
            created_at="2026-07-01T00:00:00",
            updated_at="2026-07-01T00:00:00",
            **connector_settings,
        )
        connection.execute(
            f'UPDATE "{dashboard_server.CONNECTOR_TABLE}" SET "最近同步时间" = ? WHERE "连接器键" = ?',
            ("2026-08-01T00:00:00", "settings-regression"),
        )
        connection.commit()
        original = load_connector(connection, "settings-regression")

        upsert_connector_settings(
            connection,
            "settings-regression",
            name="更新连接器设置",
            sort=0,
            created_at="2026-06-01T00:00:00",
            updated_at="2026-09-01T00:00:00",
            **connector_settings,
        )
        updated = load_connector(connection, "settings-regression")
        assert updated == {
            **original,
            "name": "更新连接器设置",
            "sort": 0,
            "updatedAt": "2026-09-01T00:00:00",
        }
        connection.rollback()
        assert load_connector(connection, "settings-regression") == original


def assert_connector_capability_contract(db_path: Path) -> None:
    active_file = connector_capabilities("file", "active")
    paused_api = connector_capabilities("api", "active")
    if not active_file["configurable"] or not active_file["executable"] or active_file["scheduling"]:
        raise AssertionError(f"active file capabilities are invalid: {active_file}")
    if paused_api["configurable"] or paused_api["executable"] or paused_api["code"] != CONNECTOR_EXECUTOR_PAUSED:
        raise AssertionError(f"paused API capabilities are invalid: {paused_api}")

    before = snapshot_config_tables(db_path)

    class FakeHandler:
        headers: dict[str, str] = {}
        request_actor = dashboard_server.DashboardHandler.request_actor
        request_role = dashboard_server.DashboardHandler.request_role
        audit_request_key = dashboard_server.DashboardHandler.audit_request_key
        audit_event_spec = dashboard_server.DashboardHandler.audit_event_spec

        def __init__(self, payload: dict) -> None:
            self.payload = payload
            self.response: dict | None = None
            self.status: int | None = None

        def read_json_body(self) -> dict:
            return self.payload

        def send_json(self, payload: dict, status: int = 200) -> None:
            self.response = payload
            self.status = status

    original_db_path = dashboard_server.DB_PATH
    original_write_payload_files = dashboard_server.write_payload_files
    try:
        dashboard_server.DB_PATH = db_path
        dashboard_server.write_payload_files = lambda _payload: None
        paused = FakeHandler({"name": "paused api", "type": "api", "status": "active", "config": {}, "schedule": {"mode": "manual"}})
        dashboard_server.DashboardHandler.save_connector(paused)
        if paused.status != 409 or paused.response.get("code") != CONNECTOR_EXECUTOR_PAUSED:
            raise AssertionError(f"HTTP API save was not rejected consistently: {paused.status} {paused.response}")
        scheduled = FakeHandler({"name": "scheduled file", "type": "file", "status": "active", "config": {}, "schedule": {"mode": "daily"}})
        dashboard_server.DashboardHandler.save_connector(scheduled)
        if scheduled.status != 409 or scheduled.response.get("code") != CONNECTOR_SCHEDULING_PAUSED:
            raise AssertionError(f"HTTP scheduled file save was not rejected consistently: {scheduled.status} {scheduled.response}")
        conversion = FakeHandler({
            "requestKey": "connector-history-conversion-http",
            "connectorKey": "secret_regression_connector",
            "name": "converted historical connector",
            "type": "file",
            "status": "active",
            "config": {"endpoint": "fixtures/converted.csv"},
            "schedule": {"mode": "manual"},
        })
        dashboard_server.DashboardHandler.save_connector(conversion)
        if conversion.status != 409 or conversion.response.get("code") != CONNECTOR_EXECUTOR_PAUSED:
            raise AssertionError(f"HTTP historical connector conversion was not rejected: {conversion.status} {conversion.response}")
        missing_delete = FakeHandler({"action": "delete", "requestKey": "connector-missing-delete-http"})
        dashboard_server.DashboardHandler.update_connector(missing_delete, "missing_regression_connector")
        if missing_delete.status != 404:
            raise AssertionError(f"HTTP missing connector delete returned the wrong status: {missing_delete.status} {missing_delete.response}")
        historical_sync = FakeHandler({"requestKey": "connector-history-sync-http"})
        store = workspace_store(workspace_descriptor(db_path), project_root=ROOT)
        with patch.object(dashboard_server, "resolve_workspace_store", return_value=({}, store)):
            dashboard_server.DashboardHandler.sync_connector(historical_sync, "secret_regression_connector")
        if historical_sync.status != 409 or historical_sync.response.get("code") != CONNECTOR_EXECUTOR_PAUSED:
            raise AssertionError(f"HTTP historical connector sync was not rejected: {historical_sync.status} {historical_sync.response}")
    finally:
        dashboard_server.DB_PATH = original_db_path
        dashboard_server.write_payload_files = original_write_payload_files

    if snapshot_config_tables(db_path) != before:
        raise AssertionError("rejected connector saves changed configuration tables")

    assert_duckdb_connector_connection_contract(db_path.parent)

    cli = subprocess.run(
        [
            sys.executable,
            str(ROOT / "bi_cli.py"),
            "--db",
            str(db_path),
            "--json",
            "save-connector",
            "--name",
            "rejected cli api",
            "--type",
            "api",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    cli_payload = json.loads(cli.stdout or "{}")
    if cli.returncode != 2 or cli_payload.get("code") != CONNECTOR_EXECUTOR_PAUSED:
        raise AssertionError(f"CLI API save was not rejected consistently: {cli.returncode} {cli.stdout} {cli.stderr}")
    if snapshot_config_tables(db_path) != before:
        raise AssertionError("rejected CLI connector save changed configuration tables")

    conversion_cli = subprocess.run(
        [
            sys.executable,
            str(ROOT / "bi_cli.py"),
            "--db",
            str(db_path),
            "--json",
            "save-connector",
            "--id",
            "secret_regression_connector",
            "--name",
            "converted historical connector",
            "--type",
            "file",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    conversion_payload = json.loads(conversion_cli.stdout or "{}")
    if conversion_cli.returncode != 2 or conversion_payload.get("code") != CONNECTOR_EXECUTOR_PAUSED:
        raise AssertionError(
            f"CLI historical connector conversion was not rejected: {conversion_cli.returncode} "
            f"{conversion_cli.stdout} {conversion_cli.stderr}"
        )
    if snapshot_config_tables(db_path) != before:
        raise AssertionError("rejected CLI historical connector conversion changed configuration tables")

    with open_workspace(db_path, purpose="regression-connector-capability-payload") as connection:
        exported = load_app_config(connection)
    legacy = next(item for item in exported["connectors"] if item["connectorKey"] == "secret_regression_connector")
    if legacy["capabilities"]["code"] != CONNECTOR_EXECUTOR_PAUSED:
        raise AssertionError(f"payload omitted historical connector capabilities: {legacy}")


def assert_http_apply_rejects_invalid_relationship(db_path: Path, exported: dict) -> None:
    poison = json.loads(json.dumps(exported, ensure_ascii=False))
    relationships = poison["tables"]["数据源关系"]
    if not relationships:
        raise AssertionError("relationship fixture is empty")
    invalid = dict(relationships[0])
    invalid.update({
        "id": max(int(row.get("id") or 0) for row in relationships) + 1,
        "关系键": "regression_invalid_talent_join",
        "关系名称": "invalid talent nickname join",
        "左数据表键": "table_35",
        "右数据表键": "达人映射",
        "字段映射JSON": json.dumps([{"leftField": "达人ID", "rightField": "达人昵称"}], ensure_ascii=False),
        "关系作用域JSON": "{}",
        "连接类型": "lookup",
        "启用": 1,
    })
    relationships.append(invalid)
    before = snapshot_config_tables(db_path)

    class FakeHandler:
        headers: dict[str, str] = {}

        request_actor = dashboard_server.DashboardHandler.request_actor
        request_role = dashboard_server.DashboardHandler.request_role
        audit_request_key = dashboard_server.DashboardHandler.audit_request_key
        audit_event_spec = dashboard_server.DashboardHandler.audit_event_spec

        def __init__(self) -> None:
            self.response: dict | None = None
            self.status: int | None = None
            self.snapshot_requests: list[dict[str, object]] = []

        def read_json_body(self) -> dict:
            return {
                "confirm": True,
                "requestKey": "connector-invalid-relationship-http",
                "config": poison,
            }

        def automatic_workspace_snapshot(self, **kwargs: object) -> dict:
            self.snapshot_requests.append(dict(kwargs))
            return ready_workspace_snapshot_stub(
                str(kwargs["request_key"]),
                str(kwargs["reason"]),
            )

        def send_json(self, payload: dict, status: int = 200) -> None:
            self.response = payload
            self.status = status

    handler = FakeHandler()
    original_db_path = dashboard_server.DB_PATH
    original_write_payload_files = dashboard_server.write_payload_files
    original_invalidate_cache = dashboard_server.invalidate_table_query_cache
    try:
        dashboard_server.DB_PATH = db_path
        dashboard_server.write_payload_files = lambda _payload: None
        dashboard_server.invalidate_table_query_cache = lambda: None
        dashboard_server.DashboardHandler.apply_config_export(handler)
    finally:
        dashboard_server.DB_PATH = original_db_path
        dashboard_server.write_payload_files = original_write_payload_files
        dashboard_server.invalidate_table_query_cache = original_invalidate_cache
    if handler.status != 400 or "达人映射" not in str(handler.response):
        raise AssertionError(f"HTTP apply-config did not reject invalid talent relationship: {handler.status} {handler.response}")
    if handler.snapshot_requests != [{
        "reason": "before-config-apply",
        "request_key": "connector-invalid-relationship-http",
    }]:
        raise AssertionError(f"HTTP apply-config recovery point contract drifted: {handler.snapshot_requests}")
    after = snapshot_config_tables(db_path)
    if after != before:
        changed = [table_name for table_name in before if before[table_name] != after[table_name]]
        raise AssertionError("HTTP apply-config did not roll back configuration tables: " + ", ".join(changed))


def assert_historical_connector_restore_is_immutable(db_path: Path, exported: dict, temp_path: Path) -> None:
    poison = json.loads(json.dumps(exported, ensure_ascii=False))
    connector = next(
        row for row in poison["tables"]["数据连接器"]
        if row.get("连接器键") == "secret_regression_connector"
    )
    connector["连接器名称"] = "mutated through config restore"
    before = snapshot_config_tables(db_path)

    class FakeHandler:
        headers: dict[str, str] = {}
        request_actor = dashboard_server.DashboardHandler.request_actor
        request_role = dashboard_server.DashboardHandler.request_role
        audit_request_key = dashboard_server.DashboardHandler.audit_request_key
        audit_event_spec = dashboard_server.DashboardHandler.audit_event_spec

        def __init__(self) -> None:
            self.response: dict | None = None
            self.status: int | None = None
            self.snapshot_requests: list[dict[str, object]] = []

        def read_json_body(self) -> dict:
            return {"confirm": True, "requestKey": "connector-history-restore-http", "config": poison}

        def automatic_workspace_snapshot(self, **kwargs: object) -> dict:
            self.snapshot_requests.append(dict(kwargs))
            return ready_workspace_snapshot_stub(
                str(kwargs["request_key"]),
                str(kwargs["reason"]),
            )

        def send_json(self, payload: dict, status: int = 200) -> None:
            self.response = payload
            self.status = status

    handler = FakeHandler()
    original_db_path = dashboard_server.DB_PATH
    original_write_payload_files = dashboard_server.write_payload_files
    original_invalidate_cache = dashboard_server.invalidate_table_query_cache
    try:
        dashboard_server.DB_PATH = db_path
        dashboard_server.write_payload_files = lambda _payload: None
        dashboard_server.invalidate_table_query_cache = lambda: None
        dashboard_server.DashboardHandler.apply_config_export(handler)
    finally:
        dashboard_server.DB_PATH = original_db_path
        dashboard_server.write_payload_files = original_write_payload_files
        dashboard_server.invalidate_table_query_cache = original_invalidate_cache
    if handler.status != 409 or handler.response.get("code") != CONNECTOR_EXECUTOR_PAUSED:
        raise AssertionError(f"HTTP config restore modified a historical connector: {handler.status} {handler.response}")
    if handler.snapshot_requests != [{
        "reason": "before-config-apply",
        "request_key": "connector-history-restore-http",
    }]:
        raise AssertionError(f"HTTP historical restore recovery point contract drifted: {handler.snapshot_requests}")
    if snapshot_config_tables(db_path) != before:
        raise AssertionError("rejected HTTP historical connector restore changed configuration tables")

    poison_path = temp_path / "historical_connector_poison.json"
    poison_path.write_text(json.dumps(poison, ensure_ascii=False), encoding="utf-8")
    cli = subprocess.run(
        [
            sys.executable,
            str(ROOT / "bi_cli.py"),
            "--db",
            str(db_path),
            "--json",
            "apply-config",
            str(poison_path),
            "--yes",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    cli_payload = json.loads(cli.stdout or "{}")
    if cli.returncode != 2 or cli_payload.get("code") != CONNECTOR_EXECUTOR_PAUSED:
        raise AssertionError(f"CLI config restore modified a historical connector: {cli.returncode} {cli.stdout} {cli.stderr}")
    if snapshot_config_tables(db_path) != before:
        raise AssertionError("rejected CLI historical connector restore changed configuration tables")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="abcd-connector-secrets-", dir=TMP_ROOT) as temp_dir:
        temp_path = Path(temp_dir)
        assert_connector_catalog_order(temp_path / "connector_catalog_order.duckdb")
        db_path = temp_path / "connector_secret_regression.duckdb"
        cli_out = temp_path / "cli_config.json"
        load_duckdb(ROOT).connect(str(db_path)).close()
        descriptor = workspace_descriptor(db_path)
        storage_token = dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.set(descriptor)
        user_token = dashboard_server.ACTIVE_USER_WORKSPACE_KEY.set(USER_WORKSPACE_KEY)
        workspace_token = dashboard_server.ACTIVE_WORKSPACE_KEY.set(WORKSPACE_KEY)
        path_token = dashboard_server.ACTIVE_WORKSPACE_DB_PATH.set(db_path)
        try:
            with open_workspace(db_path, purpose="regression-connector-secrets-fixture") as connection:
                initialize_fixture_workspace(connection)
                insert_secret_connector(connection)
                web_payload = dashboard_server.export_metadata_config(connection)
                web_text = json.dumps(web_payload, ensure_ascii=False)
                assert_no_secret_leak("web export", web_text, 26)
                assert_dashboard_data_connector_is_redacted(connection)

            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "bi_cli.py"),
                    "--db",
                    str(db_path),
                    "--json",
                    "export-config",
                    str(cli_out),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            cli_text = cli_out.read_text(encoding="utf-8")
            assert_no_secret_leak("CLI export", cli_text, 26)

            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "bi_cli.py"),
                    "--db",
                    str(db_path),
                    "--json",
                    "apply-config",
                    str(cli_out),
                    "--yes",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            config, schedule = fetch_connector_payload(db_path)
            checks = {
                "endpoint URL credentials": config.get("endpoint")
                == (
                    "https://regression-user:REGRESSION_URLPASS@example.invalid/orders"
                    "?region=cn&access_token=REGRESSION_URLTOKEN"
                ),
                "apiKey": config.get("apiKey") == "REGRESSION_API_KEY",
                "Authorization": config.get("headers", {}).get("Authorization") == "Bearer REGRESSION_TOKEN",
                "Ocp-Apim-Subscription-Key": config.get("headers", {}).get("Ocp-Apim-Subscription-Key")
                == "REGRESSION_SUBSCRIPTION_KEY",
                "nested password": config.get("nested", [{}])[0].get("password") == "REGRESSION_PASSWORD",
                "dsn": config.get("dsn")
                == "postgresql://regression:REGRESSION_DBPASS@db.invalid/analytics",
                "connectionString": config.get("connectionString")
                == (
                    "Server=db.invalid;Database=analytics;User Id=regression;"
                    "Password=REGRESSION_CONNPASS"
                ),
                "databaseUrl": config.get("databaseUrl")
                == "mysql://regression:REGRESSION_DATABASEPASS@db.invalid/analytics",
                "privateKey": config.get("privateKey")
                == "-----BEGIN PRIVATE KEY----- REGRESSION_PRIVATEKEY -----END PRIVATE KEY-----",
                "sshPrivateKey": config.get("sshPrivateKey") == "REGRESSION_SSH_PRIVATEKEY",
                "signingKey": config.get("signingKey") == "REGRESSION_SIGNING_KEY",
                "passphrase": config.get("passphrase") == "REGRESSION_PASSPHRASE",
                "azureStorageEndpoint": config.get("azureStorageEndpoint")
                == (
                    "DefaultEndpointsProtocol=https;AccountName=regression;"
                    "AccountKey=REGRESSION_ACCOUNT_KEY;EndpointSuffix=core.windows.net"
                ),
                "pfx": config.get("pfx") == "REGRESSION_PFX_CONTAINER",
                "pkcs12": config.get("pkcs12") == "REGRESSION_PKCS12_CONTAINER",
                "keyStore": config.get("keyStore") == "REGRESSION_KEYSTORE_CONTAINER",
                "certificateMaterial": config.get("certificateMaterial")
                == (
                    "-----BEGIN PRIVATE KEY----- REGRESSION_DISGUISED_PRIVATEKEY "
                    "-----END PRIVATE KEY-----"
                ),
                "auth": config.get("auth") == "Basic REGRESSION_BASIC_AUTH",
                "bearer": config.get("bearer") == "REGRESSION_BEARER_CREDENTIAL",
                "sessionId": config.get("sessionId") == "REGRESSION_SESSION_ID",
                "embedded Basic authorization": config.get("proxySetting")
                == "Basic REGRESSION_EMBEDDED_BASIC_AUTH",
                "embedded Bearer authorization": config.get("identityHeader")
                == "Bearer REGRESSION_EMBEDDED_BEARER_AUTH",
                "refreshToken": schedule.get("refreshToken") == "REGRESSION_REFRESH",
                "webhook URL query": schedule.get("webhookUrl")
                == "https://hooks.invalid/ready?api_key=REGRESSION_WEBHOOK_KEY",
                "AWS signed URL": schedule.get("signedUrl")
                == (
                    "https://bucket.invalid/object?X-Amz-Credential=REGRESSION_AMZ_CREDENTIAL"
                    "&X-Amz-Signature=REGRESSION_AMZ_SIGNATURE"
                ),
                "Azure signed URL": schedule.get("azureSignedUrl")
                == "https://blob.invalid/object?sp=r&sig=REGRESSION_AZURE_SIGNATURE",
            }
            failed = [name for name, passed in checks.items() if not passed]
            if failed:
                raise AssertionError("apply-config did not preserve: " + ", ".join(failed))
            assert_historical_connector_restore_is_immutable(db_path, web_payload, temp_path)
            assert_http_apply_rejects_invalid_relationship(db_path, web_payload)
            assert_connector_capability_contract(db_path)
            assert_connector_metadata_validation(db_path)
            assert_invalid_connector_export_is_fail_closed(db_path, temp_path)
        finally:
            dashboard_server.ACTIVE_WORKSPACE_DB_PATH.reset(path_token)
            dashboard_server.ACTIVE_WORKSPACE_KEY.reset(workspace_token)
            dashboard_server.ACTIVE_USER_WORKSPACE_KEY.reset(user_token)
            dashboard_server.ACTIVE_WORKSPACE_STORAGE_DESCRIPTOR.reset(storage_token)


if __name__ == "__main__":
    main()
