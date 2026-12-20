from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from copy import deepcopy
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bi_cli
import coding_agent_manage_user_workspace_password as coding_agent_password_admin
import runtime_dependencies
import settings_registry
import settings_service
from benchmark_large_data import request_get_json, request_json_error, temporary_dashboard_server
from settings_registry import clear_setting_overrides, load_settings_state, save_setting_overrides
from bi_metadata import (
    DEFAULT_USER_PREFERENCES,
    list_metrics,
    load_llm_private_config,
    load_llm_status,
    public_llm_status,
    save_llm_config,
    upsert_metric_formula_definition,
)
from calculated_fields import list_calculated_fields, upsert_expression_calculated_field
from domain_recipe_compiler import bind_entity_roles
import asset_provenance
from asset_provenance import (
    AssetProvenanceError,
    collect_domain_enhancement_impact,
    dump_domain_enhancement_source,
    resolve_domain_enhancement_source,
)
from semantic_vocabulary import semantic_keywords
from web_agent.context import (
    activate_web_agent_context,
    activate_web_agent_context_receipt,
    build_web_agent_context_receipt,
    build_web_agent_prompt_context,
    current_web_agent_context_receipt,
    current_web_agent_domain_pack,
    validate_web_agent_context_receipt,
    web_agent_domain_provenance,
    web_agent_has_capability,
)
from web_agent.domain_packs import (
    BUILTIN_WEB_AGENT_DOMAIN_PACK_PROVIDER,
    DirectoryWebAgentDomainPackProvider,
    WebAgentDomainPackError,
    WebAgentDomainPackScope,
    WebAgentDomainPackUnavailable,
    list_web_agent_domain_pack_catalog,
    require_web_agent_domain_pack,
    resolve_web_agent_domain_pack,
)
from llm_client import chat_completion
from llm_config_registry import (
    build_global_llm_candidate,
    connection_uses_global_llm_config,
    initialize_global_llm_config,
    load_global_llm_private_config,
    save_global_llm_config,
)
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor
from workspace_database import WorkspaceDatabaseConnection, connect_workspace_database
from workspace_paths import credential_database_path, registry_path, workspaces_root
from workspace_recovery import recover_pending_workspace_mutations
from workspace_registry import (
    create_workspace,
    load_workspace_registry,
    resolve_workspace_store,
    workspace_mutation_intent_for_request,
)


def run_cli_command(function: Any, args: argparse.Namespace) -> dict[str, Any]:
    output = io.StringIO()
    with redirect_stdout(output):
        function(args)
    return json.loads(output.getvalue())


def assert_global_llm_seed_respects_concurrent_save(project: Path, explicit_key: str) -> None:
    import llm_config_registry
    from product_hardening import commit_audited_global_llm_config

    environment_key = "SYNTHETIC_ENVIRONMENT_LLM_KEY"
    request_key = "model-save-during-environment-initialization"
    save_receipt = None

    def save_after_empty_registry_read(project_root: Path):
        nonlocal save_receipt
        initial = load_global_llm_private_config(project_root)
        if save_receipt is None:
            assert not initial["apiKey"]
            # The competing save has no inherited environment seed.
            with (
                patch.dict(os.environ, {"DEEPSEEK_API_KEY": "", "DEEPSEEK_V4_API_KEY": ""}),
                patch.object(llm_config_registry, "load_global_llm_private_config", load_global_llm_private_config),
            ):
                candidate = build_global_llm_candidate(project_root, api_key=explicit_key, model_variant="flash")
                save_receipt = commit_audited_global_llm_config(
                    project_root, request_key=request_key, actor="local-owner", role="owner", source="cli",
                    api_key=explicit_key, model_variant="flash", candidate=candidate,
                    bind_tested_values=False, connection_test_passed=False,
                )
            assert save_receipt.value["modelVariant"] == "flash" and not save_receipt.replayed
        return initial

    with (
        patch.dict(os.environ, {"DEEPSEEK_API_KEY": environment_key, "DEEPSEEK_V4_API_KEY": ""}),
        patch.object(llm_config_registry, "load_global_llm_private_config", side_effect=save_after_empty_registry_read),
    ):
        initialized = initialize_global_llm_config(project)

    saved = load_global_llm_private_config(project)
    assert save_receipt is not None
    assert saved["apiKey"] == (explicit_key or environment_key), "Environment seeding overwrote the committed key"
    assert saved["modelVariant"] == "flash", "Environment seeding overwrote the committed model variant"
    assert initialized == {
        "config": saved,
        "source": "global" if explicit_key else "environment:DEEPSEEK_API_KEY",
    }
    with closing(sqlite3.connect(credential_database_path(project))) as connection:
        assert connection.execute('SELECT "请求幂等键", "事件键" FROM "操作审计"').fetchall() == [
            (request_key, save_receipt.event_key),
        ]


def assert_tested_global_llm_config(origin: str, project: Path, control_db: Path) -> None:
    import dashboard_server
    from product_hardening import commit_audited_global_llm_config

    route = "/api/llm-config"
    initial_key = "fixture-model-a"
    replacement_key = "fixture-model-b-longer"
    error_message = "全局模型配置已变化，请重新测试后保存"
    sandbox = create_workspace(project, control_db, "模型配置合成沙盒", mode="blank", request_key="llm-test-sandbox")

    def assert_public_receipt(receipt: dict[str, Any], surface: str) -> None:
        serialized = json.dumps(receipt, ensure_ascii=False)
        assert all(key not in serialized for key in (initial_key, replacement_key)), (
            f"{surface} model configuration receipt exposes a raw API key"
        )

    def http_save(request_key, *, key="", model="flash"):
        status, receipt = request_json_error(origin, route, {"apiKey": key, "modelVariant": model, "requestKey": request_key}, 15)
        assert_public_receipt(receipt, "HTTP")
        return status, receipt

    def cli_save(request_key, *, key="", model="pro", test=False):
        args = [
            "bi_cli.py", "--workspace", sandbox["key"], "--json", "llm-config", "--set",
            "--api-key-env", "ABCD_FIXTURE_LLM_VALUE", "--model-variant", model, "--request-key", request_key,
        ]
        if test:
            args.append("--test")
        output, error = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", args), patch.dict(os.environ, {"ABCD_FIXTURE_LLM_VALUE": key}), redirect_stdout(output), redirect_stderr(error):
            try:
                bi_cli.main()
            except SystemExit as exited:
                return exited.code, error.getvalue().strip()
        receipt = json.loads(output.getvalue())
        assert_public_receipt(receipt, "CLI")
        return 0, receipt

    def stored_is(key, model):
        current = load_global_llm_private_config(project)
        return (current["apiKey"], current["modelVariant"]) == (key, model)

    def check(config, *, timeout=30):
        return {"ok": True, "provider": config["provider"], "model": config["model"]}

    def check_then_cli_save(request_key):
        def test_connection(config, *, timeout=30):
            assert (config["apiKey"], config["modelVariant"]) == (initial_key, "flash")
            code, saved = cli_save(request_key, key=replacement_key)
            assert code == 0 and saved["modelVariant"] == "pro" and "test" not in saved
            return check(config)

        return test_connection

    def check_then_http_save(config):
        assert (config["apiKey"], config["modelVariant"]) == (initial_key, "flash")
        status, saved = http_save("llm-test-http-competitor", key=replacement_key, model="pro")
        assert status == 200 and saved["llmTest"]["ok"]
        return check(config)

    with (
        patch.object(bi_cli, "ROOT", project), patch.object(bi_cli, "DB_PATH", control_db),
        patch.dict(os.environ, {"DEEPSEEK_API_KEY": "", "DEEPSEEK_V4_API_KEY": ""}),
        patch("llm_client.urllib_request.urlopen", side_effect=AssertionError("A model test attempted an external request")),
    ):
        save_global_llm_config(project, api_key=initial_key, model_variant="pro")
        with patch.object(dashboard_server, "test_llm_config_connection", check_then_cli_save("llm-test-competitor-failed")):
            http_status, failed = http_save("llm-test-http-stale")
        http_rejected = http_status == 400 and failed == {"error": error_message}
        http_preserved_replacement = stored_is(replacement_key, "pro")

        save_global_llm_config(project, api_key=initial_key, model_variant="pro")
        with (
            patch.object(dashboard_server, "test_llm_config_connection", check),
            patch.object(bi_cli, "test_llm_config_candidate", check_then_http_save),
        ):
            code, failure = cli_save("llm-test-cli-stale", model="flash", test=True)
        assert http_rejected and (code, failure) == (2, f"错误：{error_message}"), (
            f"Expected rejection of untested configurations, got HTTP {http_status} and CLI exit {code}"
        )
        assert http_preserved_replacement and stored_is(replacement_key, "pro"), "A failed save changed the competing configuration"

        with patch.object(dashboard_server, "test_llm_config_connection", check_then_cli_save("llm-test-competitor-explicit")):
            status, explicit = http_save("llm-test-explicit", key=initial_key)
        assert status == 200 and explicit["llmTest"]["ok"] and stored_is(initial_key, "flash")

        with patch.object(dashboard_server, "test_llm_config_connection", check):
            status, saved = http_save("llm-test-replay")
        assert status == 200 and not saved["audit"]["replayed"] and stored_is(initial_key, "flash")
        with patch.object(dashboard_server, "test_llm_config_connection", check_then_cli_save("llm-test-competitor-replay")):
            status, replay = http_save("llm-test-replay")
        assert status == 200 and replay["audit"] == {**saved["audit"], "replayed": True}
        assert stored_is(replacement_key, "pro"), "Replaying the audit must preserve the newer configuration"

        def replace_after_initialization(project_root: Path):
            initialized = initialize_global_llm_config(project_root)
            save_global_llm_config(project_root, api_key=replacement_key, model_variant="pro")
            return initialized

        for adapter, tester, save, success in (
            (dashboard_server, "test_llm_config_connection", http_save, 200),
            (bi_cli, "test_llm_config_candidate", lambda key: cli_save(key, model="flash", test=True), 0),
        ):
            save_global_llm_config(project, api_key=initial_key, model_variant="pro")
            with (
                patch.object(settings_service, "initialize_global_llm_config", replace_after_initialization),
                patch.object(adapter, tester, wraps=check) as provider_test,
            ):
                status, receipt = save(f"llm-test-prepare-after-initialization-{adapter.__name__}")
            assert provider_test.call_count == 1
            assert provider_test.call_args.args[0]["apiKey"] == replacement_key, (
                "The model test must use credentials saved after initialization"
            )
            assert status == success and not receipt["audit"]["replayed"] and stored_is(replacement_key, "flash")

        native_encode = dashboard_server._encode_response_json

        def fail_payload_refresh(*args, **kwargs):
            raise ValueError("synthetic failure after model commit")

        def fail_full_payload_encoding(payload):
            if "savedLlmStatus" in payload and "tableColumns" in payload:
                fail_payload_refresh()
            return native_encode(payload)

        for projection, model, fault in (
            ("build_payload", "flash", fail_payload_refresh),
            ("write_payload_files", "pro", fail_payload_refresh),
            ("_encode_response_json", "flash", fail_full_payload_encoding),
        ):
            request_key = f"llm-test-projection-{projection}"
            with (
                patch.object(dashboard_server, "test_llm_config_connection", check),
                patch.object(dashboard_server, projection, fault),
            ):
                status, receipt = http_save(request_key, model=model)
            assert status == 200 and receipt["warnings"] and receipt["llmTest"]["ok"], projection
            assert receipt["config"]["llmStatus"]["modelVariant"] == model and stored_is(replacement_key, model)
            assert receipt["savedLlmStatus"]["modelVariant"] == model and not receipt["audit"]["replayed"]
            assert ("tableColumns" in receipt) == (projection == "write_payload_files")
            with patch.object(dashboard_server, "test_llm_config_connection", check):
                status, replay = http_save(request_key, model=model)
            assert status == 200 and replay["audit"] == {**receipt["audit"], "replayed": True}
            assert "tableColumns" in replay and not replay.get("warnings")

        registry = credential_database_path(project)
        with closing(sqlite3.connect(registry)) as connection:
            connection.execute(
                '''CREATE TRIGGER fail_model_audit BEFORE INSERT ON "操作审计"
                   WHEN NEW."请求幂等键" IN ('llm-test-audit-insert-failure', 'llm-test-http-audit-insert-failure')
                   BEGIN SELECT RAISE(ABORT, 'synthetic model audit insert failure'); END'''
            )
            connection.commit()
        before = load_global_llm_private_config(project)
        candidate = build_global_llm_candidate(project, api_key=initial_key, model_variant="pro")
        assert (before["apiKey"], before["modelVariant"]) != (candidate["apiKey"], candidate["modelVariant"])
        try:
            commit_audited_global_llm_config(
                project, request_key="llm-test-audit-insert-failure", actor="local-owner", role="owner", source="cli",
                api_key=initial_key, model_variant="pro", candidate=candidate,
                bind_tested_values=True, connection_test_passed=True,
            )
        except sqlite3.IntegrityError as error:
            assert str(error) == "synthetic model audit insert failure"
        else:
            raise AssertionError("Global model configuration must fail when its audit insert fails")
        assert load_global_llm_private_config(project) == before, "Audit insertion failure committed global model configuration"

        with patch.object(dashboard_server, "test_llm_config_connection", check):
            status, failed = http_save("llm-test-http-audit-insert-failure", key=initial_key, model="pro")
        assert status == 500 and failed == {
            "error": "保存模型配置失败：模型配置与审计均未提交",
            "code": "AUDIT_TRANSACTION_FAILED",
            "committed": False,
        }
        assert load_global_llm_private_config(project) == before

    with closing(sqlite3.connect(registry)) as connection:
        assert not connection.execute(
            'SELECT 1 FROM "操作审计" WHERE "请求幂等键" IN (?, ?, ?, ?)',
            (
                "llm-test-http-stale", "llm-test-cli-stale",
                "llm-test-audit-insert-failure", "llm-test-http-audit-insert-failure",
            ),
        ).fetchall(), "Failed model configuration changes must not write a success audit"


ROOT = Path(__file__).resolve().parents[1]
TEMP_ROOT = ROOT / "tmp"
TEMP_ROOT.mkdir(parents=True, exist_ok=True)
WEB_AGENT_SCOPE = WebAgentDomainPackScope(
    user_workspace_key="regression-user",
    workspace_key="regression-settings",
)
WEB_AGENT_SCOPE_ARGS = {
    "user_workspace_key": WEB_AGENT_SCOPE.user_workspace_key,
    "workspace_key": WEB_AGENT_SCOPE.workspace_key,
}
DOMAIN_PACK_TEMPLATE_ROOT = (
    ROOT / ".agents" / "skills" / "web-agent" / "templates" / "domain-pack"
)


def assert_deepseek_defaults_and_key_precedence() -> None:
    args = bi_cli.build_parser().parse_args(["llm-config"])
    assert args.api_key_env == "DEEPSEEK_API_KEY"
    assert args.base_url == "https://api.deepseek.com"
    assert args.model == "deepseek-v4-pro"
    assert args.match_model == "deepseek-v4-flash"
    assert args.reasoning_effort == "high"
    assert not args.no_thinking
    assert public_llm_status()["matchModel"] == "deepseek-v4-flash"

    mocked_response = io.BytesIO(b'{"choices":[{"message":{"content":"OK"}}],"usage":{}}')
    with patch("llm_client.urllib_request.urlopen", return_value=mocked_response) as open_url:
        result = chat_completion({"apiKey": "synthetic-transport-key"}, [])
    request, = open_url.call_args.args
    assert request.full_url == "https://api.deepseek.com/chat/completions"
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer synthetic-transport-key"
    body = json.loads(request.data)
    assert body["model"] == result["model"] == "deepseek-chat"
    assert body["thinking"] == {"type": "enabled"}
    assert body["reasoning_effort"] == "high"
    assert result["provider"] == "deepseek" and result["content"] == "OK"

    with tempfile.TemporaryDirectory(prefix="abcd-llm-defaults-", dir=TEMP_ROOT) as temporary:
        root = Path(temporary)
        environment = {"DEEPSEEK_API_KEY": " primary ", "DEEPSEEK_V4_API_KEY": "secondary"}
        with patch.dict(os.environ, environment):
            candidate = build_global_llm_candidate(root)
            assert candidate["apiKey"] == "primary"
            assert candidate["model"] == candidate["matchModel"] == "deepseek-v4-pro"

            saved = save_global_llm_config(root, api_key=" stored ", model_variant="flash")
            assert saved["apiKey"] == "stored" and saved["model"] == "deepseek-v4-flash"
            assert build_global_llm_candidate(root) == saved
            assert build_global_llm_candidate(root, api_key=" explicit ")["apiKey"] == "explicit"
            assert save_global_llm_config(root)["apiKey"] == "stored"

        with patch.dict(os.environ, {**environment, "DEEPSEEK_API_KEY": " "}):
            secondary_root = root / "secondary"
            assert build_global_llm_candidate(secondary_root)["apiKey"] == "secondary"
            assert save_global_llm_config(secondary_root)["apiKey"] == "secondary"


def assert_llm_registry_path_detection() -> None:
    with tempfile.TemporaryDirectory(prefix="abcd-llm-registry-paths-", dir=TEMP_ROOT) as temporary:
        root = Path(temporary)
        default_db = root / "financial_reports.sqlite"
        relative_db = root / "legacy.sqlite"
        absolute_db = root / "absolute.sqlite"
        unregistered_db = root / "unregistered.sqlite"

        def uses_global_config(path: Path) -> bool:
            with closing(sqlite3.connect(path)) as connection:
                return connection_uses_global_llm_config(connection, root, default_db)

        registry = registry_path(root)
        assert workspaces_root(root) == root.resolve() / "workspaces"
        assert registry == root.resolve() / "workspaces" / "registry.json"
        assert credential_database_path(root) == root.resolve() / "workspaces" / "workspace_registry.sqlite"
        assert uses_global_config(default_db) and not uses_global_config(relative_db)
        assert not registry.exists()

        registry.parent.mkdir()
        legacy_config = {
            "workspaces": [
                {"databasePath": relative_db.name},
                {"databasePath": str(absolute_db), "status": "archived"},
                {"databasePath": ""},
                "invalid-entry",
            ],
        }
        registry.write_text(json.dumps(legacy_config), encoding="utf-8")
        registry_before_detection = registry.read_bytes()
        assert uses_global_config(relative_db)
        assert uses_global_config(absolute_db)
        assert not uses_global_config(unregistered_db)
        assert registry.read_bytes() == registry_before_detection

        registry.write_text("{invalid", encoding="utf-8")
        assert uses_global_config(default_db)
        assert not uses_global_config(relative_db)
        assert registry.read_text(encoding="utf-8") == "{invalid"
        assert not credential_database_path(root).exists()


def create_duckdb_file(database_path: Path) -> Path:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    load_duckdb(ROOT).connect(str(database_path)).close()
    return database_path


@contextmanager
def duckdb_workspace_connection(
    database_path: Path,
    *,
    user_workspace_key: str = "regression-user",
    workspace_key: str = "regression-settings",
):
    create_duckdb_file(database_path)
    descriptor = WorkspaceStorageDescriptor(
        "duckdb",
        database_path,
        user_workspace_key,
        workspace_key,
    )
    connection = connect_workspace_database(
        descriptor,
        purpose="settings-hierarchy-regression",
        project_root=ROOT,
        close_on_context_exit=True,
    )
    with connection:
        yield connection


def prepare_duckdb_project(root: Path) -> tuple[Path, Path]:
    default_db_path = root / "financial_reports.sqlite"
    workspace_database_path = (
        root / "workspaces" / "user-main" / "main" / "workspace.duckdb"
    )
    create_duckdb_file(workspace_database_path)
    load_workspace_registry(root, default_db_path)
    return default_db_path, workspace_database_path


@contextmanager
def registered_workspace_connection(
    root: Path,
    default_db_path: Path,
    workspace_key: str,
):
    _workspace, store = resolve_workspace_store(
        root,
        default_db_path,
        workspace_key,
        expected_user_workspace_key="user-main",
    )
    connection = connect_workspace_database(
        store.descriptor,
        purpose="settings-hierarchy-regression",
        project_root=ROOT,
        close_on_context_exit=True,
    )
    with connection:
        yield connection


def create_domain_pack_fixture(
    root: Path,
    pack_key: str,
    *,
    capabilities: list[str] | None = None,
) -> Path:
    pack_dir = root / pack_key
    shutil.copytree(DOMAIN_PACK_TEMPLATE_ROOT, pack_dir)
    manifest_path = pack_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update({
        "packKey": pack_key,
        "name": f"{pack_key} 测试包",
        "version": "1.0.0",
        "description": "WebAgent Provider 回归测试包。",
    })
    if capabilities is not None:
        manifest["capabilities"] = capabilities
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return pack_dir


assert DEFAULT_USER_PREFERENCES == {
    "requireDeleteNameConfirmation": False,
    "autoSaveDashboardOnSwitch": True,
    "agentCanManageGeneratedAssets": True,
    "agentCanManageManualAssets": True,
    "talentPluginEnabled": True,
    "domainEnhancementPackKey": "none",
    "themeKey": "L1",
}

catalog = list_web_agent_domain_pack_catalog(scope=WEB_AGENT_SCOPE)
assert catalog["scope"] == WEB_AGENT_SCOPE.public()
assert catalog["diagnostics"] == []
packs = catalog["packs"]
assert any(
    item["packKey"] == "apparel-ecommerce"
    and item["name"] == "服装电商"
    and item["version"] == "1.2.0"
    and item["providerKey"] == "builtin-web-agent-assets"
    and item["sourceType"] == "builtin"
    and str(item.get("resourceDigest") or "").startswith("sha256:")
    for item in packs
)
assert current_web_agent_context_receipt() is None
neutral_receipt_a = build_web_agent_context_receipt("none", **WEB_AGENT_SCOPE_ARGS)
neutral_receipt_b = build_web_agent_context_receipt("none", **WEB_AGENT_SCOPE_ARGS)
different_scope_receipt = build_web_agent_context_receipt(
    "none",
    user_workspace_key=WEB_AGENT_SCOPE.user_workspace_key,
    workspace_key="regression-settings-other",
)
assert neutral_receipt_a == neutral_receipt_b
assert neutral_receipt_a["contextDigest"] != different_scope_receipt["contextDigest"]
assert validate_web_agent_context_receipt(neutral_receipt_a) == neutral_receipt_a
tampered_receipt = deepcopy(neutral_receipt_a)
tampered_receipt["scope"]["workspaceKey"] = "tampered"
try:
    validate_web_agent_context_receipt(tampered_receipt)
except ValueError:
    pass
else:
    raise AssertionError("tampered WebAgent context receipt must fail closed")

with activate_web_agent_context("none", **WEB_AGENT_SCOPE_ARGS) as neutral_receipt:
    assert neutral_receipt == neutral_receipt_a
    assert "sku" not in semantic_keywords("identifier")
    assert build_web_agent_prompt_context() == {}
    assert web_agent_domain_provenance("metrics", "refund-amount-ratio") == {}
    assert not web_agent_has_capability("refund-analysis")
    receipt_copy = current_web_agent_context_receipt()
    assert receipt_copy is not None
    receipt_copy["scope"]["workspaceKey"] = "mutated-copy"
    assert current_web_agent_context_receipt()["scope"] == WEB_AGENT_SCOPE.public()
    with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE_ARGS):
        assert current_web_agent_domain_pack()["packKey"] == "apparel-ecommerce"
    assert current_web_agent_domain_pack() is None
assert current_web_agent_context_receipt() is None

with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE_ARGS) as apparel_receipt:
    loaded_pack = current_web_agent_domain_pack()
    assert loaded_pack is not None
    assert apparel_receipt["domainPack"]["packDigest"] == loaded_pack["packDigest"]
    with activate_web_agent_context("apparel-ecommerce", **WEB_AGENT_SCOPE_ARGS):
        assert current_web_agent_domain_pack() == loaded_pack
        nested_copy = current_web_agent_domain_pack()
        nested_copy["name"] = "mutated-copy"
        assert current_web_agent_domain_pack()["name"] == "服装电商"
    assert current_web_agent_domain_pack() == loaded_pack
    assert "sku" in semantic_keywords("identifier")
    prompt_context = build_web_agent_prompt_context()
    assert prompt_context["name"] == "服装电商"
    assert prompt_context["providerKey"] == "builtin-web-agent-assets"
    assert prompt_context["contextDigest"] == apparel_receipt["contextDigest"]
    assert "analysis-recipes" in prompt_context["capabilities"]
    assert any(item["entityKey"] == "product-variant" for item in prompt_context["entities"])
    assert any(item["metricKey"] == "refund-amount-ratio" for item in prompt_context["metrics"])
    provenance = web_agent_domain_provenance("metrics", "refund-amount-ratio", "refund-analysis")
    assert provenance["schemaVersion"] == 1
    assert provenance["packKey"] == "apparel-ecommerce"
    assert provenance["packVersion"] == "1.2.0"
    assert provenance["providerKey"] == "builtin-web-agent-assets"
    assert provenance["sourceType"] == "builtin"
    assert provenance["contextDigest"] == apparel_receipt["contextDigest"]
    assert provenance["resourceType"] == "metrics"
    assert provenance["recipeKey"] == "refund-amount-ratio"
    assert provenance["capability"] == "refund-analysis"
    assert provenance["packDigest"].startswith("sha256:")
    assert provenance["resourceDigest"].startswith("sha256:")
    assert provenance["packDigest"] != provenance["resourceDigest"]
    assert web_agent_has_capability("refund-analysis")
    with patch("web_agent.context.deepcopy", wraps=deepcopy) as context_copies:
        isolated_prompt = build_web_agent_prompt_context()
        assert web_agent_domain_provenance("metrics", "refund-amount-ratio", "refund-analysis") == provenance
        assert web_agent_has_capability("refund-analysis")
    assert isolated_prompt == prompt_context
    assert all(
        "vocabulary" not in call.args[0] and "coreSemantics" not in call.args[0]
        for call in context_copies.call_args_list
    ), "prompt and provenance readers should copy at most the requested projection"
    isolated_prompt["entities"][0]["roles"].clear()
    isolated_prompt["capabilities"].clear()
    assert build_web_agent_prompt_context() == prompt_context
    assert web_agent_has_capability("refund-analysis")

    fixture = json.loads(
        (Path(__file__).resolve().parent / "fixtures" / "apparel_semantic_sample.json").read_text(encoding="utf-8")
    )
    entities = {
        item["entityKey"]: item
        for item in loaded_pack["entities"]["entities"]
    }
    tables = {item["entityKey"]: item for item in fixture["tables"]}
    bindings = {
        entity_key: bind_entity_roles(table["columns"], entities[entity_key])
        for entity_key, table in tables.items()
    }
    assert all(item["matched"] for item in bindings.values())
    assert bindings["product-variant"]["bindings"]["style-number"] == "款号"
    assert bindings["product-variant"]["bindings"]["color"] == "颜色"
    assert bindings["product-variant"]["bindings"]["size"] == "尺码"
    assert bindings["product-variant"]["bindings"]["season"] == "季节"
    assert bindings["product-variant"]["bindings"]["wave"] == "波段"
    assert bindings["inventory-snapshot"]["bindings"]["snapshot-date"] == "快照日期"
    metrics = {item["metricKey"]: item for item in loaded_pack["metrics"]["metrics"]}
    for metric_key, expected in fixture["expectedMetrics"].items():
        metric = metrics[metric_key]
        assert metric["recipeKind"] == "aggregate"
        table = tables[metric["entityKey"]]
        binding = bindings[metric["entityKey"]]["bindings"]
        field = binding[metric["inputs"]["measureRole"]]
        values = [float(row[field]) for row in table["rows"]]
        actual = sum(values) if metric["options"]["aggregation"] == "sum" else sum(values) / len(values)
        assert abs(actual - float(expected)) < 1e-8
    defined_metric_names = {
        text
        for metric in metrics.values()
        for text in [metric["name"], *metric.get("aliases", [])]
    }
    assert not defined_metric_names.intersection(fixture["definitionRequiredMetrics"])
    assert all(name in loaded_pack["guidance"] for name in fixture["definitionRequiredMetrics"])
assert current_web_agent_context_receipt() is None

with tempfile.TemporaryDirectory(prefix="abcd-domain-packs-", dir=TEMP_ROOT) as temporary:
    fixture_root = Path(temporary)
    provider_a_root = fixture_root / "provider-a"
    provider_b_root = fixture_root / "provider-b"
    invalid_provider_root = fixture_root / "invalid-provider"
    legacy_vocabulary_root = fixture_root / "legacy-vocabulary-provider"
    provider_a_root.mkdir()
    provider_b_root.mkdir()
    invalid_provider_root.mkdir()
    legacy_vocabulary_root.mkdir()
    pack_dir = create_domain_pack_fixture(provider_a_root, "generic-demo")
    create_domain_pack_fixture(provider_b_root, "generic-demo")
    invalid_pack_dir = create_domain_pack_fixture(invalid_provider_root, "broken-demo")
    (invalid_pack_dir / "guidance.md").unlink()
    legacy_vocabulary_pack_dir = create_domain_pack_fixture(
        legacy_vocabulary_root,
        "legacy-vocabulary-demo",
    )
    legacy_vocabulary_path = legacy_vocabulary_pack_dir / "vocabulary.json"
    legacy_vocabulary_payload = json.loads(
        legacy_vocabulary_path.read_text(encoding="utf-8")
    )
    legacy_vocabulary_payload["calculatedFieldRecommendations"] = [
        {
            "key": "legacy-calculated-field",
            "name": "旧附加字段",
            "requiredFields": ["字段A"],
            "formulaText": "[字段A]",
        }
    ]
    legacy_vocabulary_path.write_text(
        json.dumps(legacy_vocabulary_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    provider_a = DirectoryWebAgentDomainPackProvider(
        root=provider_a_root,
        provider_key="test-provider-a",
        source_type="test",
        read_only=False,
        priority=10,
    )
    provider_b = DirectoryWebAgentDomainPackProvider(
        root=provider_b_root,
        provider_key="test-provider-b",
        source_type="test",
        read_only=True,
        priority=20,
    )
    invalid_provider = DirectoryWebAgentDomainPackProvider(
        root=invalid_provider_root,
        provider_key="test-provider-invalid",
        source_type="test",
        read_only=True,
        priority=30,
    )
    legacy_vocabulary_provider = DirectoryWebAgentDomainPackProvider(
        root=legacy_vocabulary_root,
        provider_key="test-provider-legacy-vocabulary",
        source_type="test",
        read_only=True,
        priority=40,
    )

    class RecordingProvider:
        def __init__(self, delegate: DirectoryWebAgentDomainPackProvider) -> None:
            self.delegate = delegate
            self.provider_key = delegate.provider_key
            self.source_type = delegate.source_type
            self.read_only = delegate.read_only
            self.priority = delegate.priority
            self.calls: list[tuple[str, dict[str, str]]] = []

        def list_snapshots(
            self,
            scope: WebAgentDomainPackScope,
        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            self.calls.append(("list", scope.public()))
            return self.delegate.list_snapshots(scope)

        def resolve_snapshot(
            self,
            pack_key: str,
            scope: WebAgentDomainPackScope,
        ) -> dict[str, Any] | None:
            self.calls.append(("resolve", scope.public()))
            return self.delegate.resolve_snapshot(pack_key, scope)

    recording_provider = RecordingProvider(provider_a)
    try:
        WebAgentDomainPackScope("", "main")
    except WebAgentDomainPackError as error:
        assert error.code == "DOMAIN_PACK_SCOPE_INVALID"
    else:
        raise AssertionError("domain pack scope must require both workspace keys")

    provider_catalog = list_web_agent_domain_pack_catalog(
        scope=WEB_AGENT_SCOPE,
        providers=[recording_provider],
    )
    assert [item["packKey"] for item in provider_catalog["packs"]] == ["generic-demo"]
    assert provider_catalog["packs"][0]["providerKey"] == "test-provider-a"
    assert provider_catalog["packs"][0]["readOnly"] is False

    class InvalidEquivalenceProvider(RecordingProvider):
        def list_snapshots(self, scope):
            snapshots, diagnostics = super().list_snapshots(scope)
            snapshots[0]["vocabulary"]["fieldEquivalences"] = [{"kind": "未定义"}]
            return snapshots, diagnostics

    bad_rules = list_web_agent_domain_pack_catalog(
        scope=WEB_AGENT_SCOPE, providers=[InvalidEquivalenceProvider(provider_a)],
    )
    assert bad_rules["packs"] == []
    assert bad_rules["diagnostics"][0]["code"] == "DOMAIN_PACK_INVALID"
    assert bad_rules["diagnostics"][0]["path"] == "generic-demo"

    resolution = resolve_web_agent_domain_pack(
        "generic-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[recording_provider],
    )
    assert resolution.status == "active"
    assert resolution.snapshot is not None
    assert resolution.snapshot["providerKey"] == "test-provider-a"
    assert all(scope == WEB_AGENT_SCOPE.public() for _, scope in recording_provider.calls)

    initial_snapshot = require_web_agent_domain_pack(
        "generic-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[recording_provider],
    )
    assert initial_snapshot is not None
    initial_receipt = build_web_agent_context_receipt(
        "generic-demo",
        providers=[recording_provider],
        **WEB_AGENT_SCOPE_ARGS,
    )
    with activate_web_agent_context_receipt(
        initial_receipt,
        providers=[recording_provider],
    ):
        assert current_web_agent_context_receipt() == initial_receipt
        assert current_web_agent_domain_pack()["providerKey"] == "test-provider-a"
    assert current_web_agent_context_receipt() is None

    manifest_path = pack_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["description"] = "修改 manifest 后必须生成新的 packDigest。"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    manifest_changed_snapshot = require_web_agent_domain_pack(
        "generic-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[recording_provider],
    )
    assert manifest_changed_snapshot is not None
    assert manifest_changed_snapshot["manifestDigest"] != initial_snapshot["manifestDigest"]
    assert manifest_changed_snapshot["packDigest"] != initial_snapshot["packDigest"]
    assert manifest_changed_snapshot["resourceDigest"] == initial_snapshot["resourceDigest"]
    try:
        with activate_web_agent_context_receipt(
            initial_receipt,
            providers=[recording_provider],
        ):
            pass
    except ValueError as error:
        assert "上下文已变化" in str(error)
    else:
        raise AssertionError("changed domain pack must invalidate the submitted context receipt")

    manifest["capabilities"] = [*manifest["capabilities"], "refund-analysis"]
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    capability_changed_snapshot = require_web_agent_domain_pack(
        "generic-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[recording_provider],
    )
    assert capability_changed_snapshot is not None
    assert "refund-analysis" in capability_changed_snapshot["capabilities"]
    assert (
        capability_changed_snapshot["manifestDigest"]
        != manifest_changed_snapshot["manifestDigest"]
    )
    assert capability_changed_snapshot["packDigest"] != manifest_changed_snapshot["packDigest"]
    assert capability_changed_snapshot["resourceDigest"] == manifest_changed_snapshot["resourceDigest"]

    conflict = resolve_web_agent_domain_pack(
        "generic-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[provider_a, provider_b],
    )
    assert conflict.status == "conflict"
    assert conflict.snapshot is None
    assert any(
        item["code"] == "DOMAIN_PACK_KEY_CONFLICT"
        for item in conflict.diagnostics
    )
    conflict_catalog = list_web_agent_domain_pack_catalog(
        scope=WEB_AGENT_SCOPE,
        providers=[provider_a, provider_b],
    )
    assert conflict_catalog["packs"] == []
    try:
        require_web_agent_domain_pack(
            "generic-demo",
            scope=WEB_AGENT_SCOPE,
            providers=[provider_a, provider_b],
        )
    except WebAgentDomainPackUnavailable as error:
        assert error.code == "DOMAIN_PACK_CONFLICT"
    else:
        raise AssertionError("conflicting providers must fail closed")

    missing = resolve_web_agent_domain_pack(
        "missing-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[provider_a],
    )
    assert missing.status == "missing"
    try:
        require_web_agent_domain_pack(
            "missing-demo",
            scope=WEB_AGENT_SCOPE,
            providers=[provider_a],
        )
    except WebAgentDomainPackUnavailable as error:
        assert error.code == "DOMAIN_PACK_MISSING"
    else:
        raise AssertionError("missing selected domain pack must fail closed")

    invalid = resolve_web_agent_domain_pack(
        "broken-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[invalid_provider],
    )
    assert invalid.status == "invalid"
    assert invalid.snapshot is None
    invalid_catalog = list_web_agent_domain_pack_catalog(
        scope=WEB_AGENT_SCOPE,
        providers=[invalid_provider],
    )
    assert invalid_catalog["packs"] == []
    assert invalid_catalog["diagnostics"]
    try:
        require_web_agent_domain_pack(
            "broken-demo",
            scope=WEB_AGENT_SCOPE,
            providers=[invalid_provider],
        )
    except WebAgentDomainPackUnavailable as error:
        assert error.code == "DOMAIN_PACK_INVALID"
    else:
        raise AssertionError("invalid selected domain pack must fail closed")

    legacy_vocabulary = resolve_web_agent_domain_pack(
        "legacy-vocabulary-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[legacy_vocabulary_provider],
    )
    assert legacy_vocabulary.status == "invalid"
    assert legacy_vocabulary.snapshot is None
    assert any(
        "未知字段" in item["error"]
        and "calculatedFieldRecommendations" in item["error"]
        for item in legacy_vocabulary.diagnostics
    )

    invalid_key = resolve_web_agent_domain_pack(
        "../escape",
        scope=WEB_AGENT_SCOPE,
        providers=[provider_a],
    )
    assert invalid_key.status == "invalid"

    class ScopeMismatchProvider(RecordingProvider):
        def list_snapshots(
            self,
            scope: WebAgentDomainPackScope,
        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            del scope
            return self.delegate.list_snapshots(
                WebAgentDomainPackScope("other-user", "other-workspace")
            )

        def resolve_snapshot(
            self,
            pack_key: str,
            scope: WebAgentDomainPackScope,
        ) -> dict[str, Any] | None:
            del scope
            return self.delegate.resolve_snapshot(
                pack_key,
                WebAgentDomainPackScope("other-user", "other-workspace"),
            )

    scope_mismatch_provider = ScopeMismatchProvider(provider_a)
    scope_mismatch = resolve_web_agent_domain_pack(
        "generic-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[scope_mismatch_provider],
    )
    assert scope_mismatch.status == "invalid"
    assert any(
        item["code"] == "DOMAIN_PACK_PROVIDER_SCOPE_MISMATCH"
        for item in scope_mismatch.diagnostics
    )
    assert list_web_agent_domain_pack_catalog(
        scope=WEB_AGENT_SCOPE,
        providers=[scope_mismatch_provider],
    )["packs"] == []

    class BrokenProvider:
        provider_key = "broken-provider"
        source_type = "workspace"
        read_only = False
        priority = 5

        def list_snapshots(
            self,
            scope: WebAgentDomainPackScope,
        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            del scope
            raise RuntimeError("workspace provider unavailable")

        def resolve_snapshot(
            self,
            pack_key: str,
            scope: WebAgentDomainPackScope,
        ) -> dict[str, Any] | None:
            del pack_key, scope
            raise RuntimeError("workspace provider unavailable")

    broken_catalog = list_web_agent_domain_pack_catalog(
        scope=WEB_AGENT_SCOPE,
        providers=[BrokenProvider()],
    )
    assert broken_catalog["packs"] == []
    assert broken_catalog["diagnostics"][0]["code"] == "DOMAIN_PACK_PROVIDER_FAILED"
    broken_resolution = resolve_web_agent_domain_pack(
        "generic-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[BrokenProvider()],
    )
    assert broken_resolution.status == "invalid"
    assert broken_resolution.diagnostics[0]["code"] == "DOMAIN_PACK_PROVIDER_FAILED"

    manifest["version"] = "1.0.0+build.1"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    assert require_web_agent_domain_pack(
        "generic-demo",
        scope=WEB_AGENT_SCOPE,
        providers=[provider_a],
    )["version"] == "1.0.0+build.1"
    for invalid_version in ("01.2.3", "1.0.0-alpha..1"):
        manifest["version"] = invalid_version
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        assert resolve_web_agent_domain_pack(
            "generic-demo",
            scope=WEB_AGENT_SCOPE,
            providers=[provider_a],
        ).status == "invalid"

    try:
        list_web_agent_domain_pack_catalog(
            scope=WEB_AGENT_SCOPE,
            providers=[provider_a, provider_a],
        )
    except WebAgentDomainPackError as error:
        assert error.code == "DOMAIN_PACK_PROVIDER_CONFLICT"
    else:
        raise AssertionError("duplicate provider keys must fail closed")


with tempfile.TemporaryDirectory(prefix="abcd-domain-impact-", dir=TEMP_ROOT) as temporary:
    impact_db = Path(temporary) / "impact.duckdb"
    with duckdb_workspace_connection(impact_db) as connection:
        for statement in (
            'CREATE TABLE "数据源关系" ("关系键" VARCHAR, "关系名称" VARCHAR, "左数据表键" VARCHAR, "领域增强来源JSON" VARCHAR DEFAULT \'{}\')',
            'CREATE TABLE "计算字段" ("字段键" VARCHAR, "显示名" VARCHAR, "数据表键" VARCHAR, "领域增强来源JSON" VARCHAR DEFAULT \'{}\')',
            'CREATE TABLE "指标定义" ("指标键" VARCHAR, "指标名称" VARCHAR, "数据表键" VARCHAR, "领域增强来源JSON" VARCHAR DEFAULT \'{}\')',
            'CREATE TABLE "表格视图" ("视图键" VARCHAR, "视图名称" VARCHAR, "数据表键" VARCHAR, "领域增强来源JSON" VARCHAR DEFAULT \'{}\')',
            'CREATE TABLE "仪表盘配置" ("配置键" VARCHAR, "领域增强来源JSON" VARCHAR DEFAULT \'{}\')',
            'CREATE TABLE "仪表盘模块" ("模块键" VARCHAR, "标题" VARCHAR, "数据源键" VARCHAR, "领域增强来源JSON" VARCHAR DEFAULT \'{}\')',
        ):
            connection.execute(statement)
        current_source = {
            **provenance,
            "state": "active",
            "appliedAt": "2026-07-16T10:00:00",
        }
        modified_source = resolve_domain_enhancement_source(
            None,
            current_source,
            actor="manual",
            timestamp="2026-07-16T11:00:00",
        )
        agent_resaved_source = resolve_domain_enhancement_source(
            current_source,
            modified_source,
            actor="agent",
            timestamp="2026-07-16T12:00:00",
        )
        assert agent_resaved_source["state"] == "modified"
        assert agent_resaved_source["modifiedAt"] == "2026-07-16T11:00:00"
        assert agent_resaved_source["lastModifiedBy"] == "manual"
        manually_resaved_source = resolve_domain_enhancement_source(
            current_source,
            current_source,
            actor="manual",
            timestamp="2026-07-16T12:30:00",
        )
        assert manually_resaved_source["state"] == "modified"
        assert manually_resaved_source["modifiedAt"] == "2026-07-16T12:30:00"
        inserts = [
            ("数据源关系", "关系键", "关系名称", "左数据表键", "rel_pack", "订单售后关系", "orders", current_source),
            ("计算字段", "字段键", "显示名", "数据表键", "calc_pack", "退款比例", "refunds", modified_source),
            ("指标定义", "指标键", "指标名称", "数据表键", "metric_pack", "退款额", "refunds", current_source),
            ("表格视图", "视图键", "视图名称", "数据表键", "view_pack", "退款视图", "refunds", current_source),
            ("仪表盘模块", "模块键", "标题", "数据源键", "widget_pack", "退款排名", "orders", current_source),
        ]
        for table_name, key_column, name_column, table_column, key, name, table_key, source in inserts:
            connection.execute(
                f'INSERT INTO "{table_name}" ("{key_column}", "{name_column}", "{table_column}", "领域增强来源JSON") VALUES (?, ?, ?, ?)',
                (key, name, table_key, dump_domain_enhancement_source(source)),
            )
        connection.execute(
            'INSERT INTO "仪表盘配置" ("配置键", "领域增强来源JSON") VALUES (?, ?)',
            ("dashboard_pack", dump_domain_enhancement_source(current_source)),
        )
        connection.executemany(
            'INSERT INTO "仪表盘配置" ("配置键", "领域增强来源JSON") VALUES (?, ?)',
            [("empty-source", ""), ("manual", "{}"), ("legacy-null", None), ("legacy-invalid", "{")],
        )
        with (
            patch.object(asset_provenance, "table_exists", wraps=asset_provenance.table_exists) as catalog,
            patch.object(
                asset_provenance, "parse_domain_enhancement_source",
                wraps=asset_provenance.parse_domain_enhancement_source,
            ) as parsed_sources,
        ):
            impact = collect_domain_enhancement_impact(
                connection,
                "apparel-ecommerce",
                target_pack_key="apparel-ecommerce",
                installed_pack=loaded_pack,
            )
        assert catalog.call_count <= len(asset_provenance.ASSET_SPECS), "impact must reuse the catalog checks from asset preparation"
        assert all(call.args[0] not in (None, "", "{}") for call in parsed_sources.call_args_list), "impact skips canonical empty sources"
        assert impact["summary"]["total"] == 6
        assert impact["summary"]["modified"] == 1
        assert impact["summary"]["byStatus"] == {"current": 6}
        disabled_impact = collect_domain_enhancement_impact(
            connection,
            "apparel-ecommerce",
            target_pack_key="none",
            installed_pack=loaded_pack,
        )
        assert disabled_impact["transition"] == "disable"
        assert disabled_impact["summary"]["byStatus"] == {"inactive": 6}
        missing_impact = collect_domain_enhancement_impact(
            connection,
            "apparel-ecommerce",
            target_pack_key="apparel-ecommerce",
            installed_pack=None,
        )
        assert missing_impact["transition"] == "missing"
        assert missing_impact["summary"]["byStatus"] == {"missing": 6}
        try:
            resolve_domain_enhancement_source({"schemaVersion": 2, "packKey": "apparel-ecommerce"})
        except AssetProvenanceError:
            pass
        else:
            raise AssertionError("unsupported provenance schema must fail closed")


with tempfile.TemporaryDirectory(prefix="abcd-settings-assets-", dir=TEMP_ROOT) as temporary:
    asset_db = Path(temporary) / "assets.duckdb"
    with duckdb_workspace_connection(asset_db) as connection:
        connection.execute('CREATE TABLE "sample_sales" ("金额" DOUBLE, "数量" DOUBLE)')
        connection.execute('CREATE TABLE "应用导航" ("数据表键" VARCHAR, "模块名称" VARCHAR)')
        connection.execute('INSERT INTO "sample_sales" VALUES (10, 2)')
        saved_field = upsert_expression_calculated_field(
            connection,
            "sample_sales",
            name="单价",
            formula_text="SAFE_DIVIDE([金额],[数量])",
            source="agent",
            agent_managed=True,
            domain_enhancement_source=provenance,
        )
        saved_metric = upsert_metric_formula_definition(
            connection,
            name="金额合计",
            table_key="sample_sales",
            formula_text="SUM([金额])",
            source="agent",
            agent_managed=True,
            domain_enhancement_source=provenance,
        )
        assert saved_field["domainEnhancementSource"]["state"] == "active"
        assert saved_metric["domainEnhancementSource"]["state"] == "active"
        updated_field = upsert_expression_calculated_field(
            connection,
            "sample_sales",
            field_key=saved_field["fieldKey"],
            name="单价",
            formula_text="SAFE_DIVIDE([金额],[数量])",
            source="manual",
        )
        assert updated_field["domainEnhancementSource"]["state"] == "modified"
        assert list_calculated_fields(connection, "sample_sales", enabled_only=False)[0]["domainEnhancementSource"]["state"] == "modified"
        assert list_metrics(connection, "sample_sales", enabled_only=False)[0]["domainEnhancementSource"]["packKey"] == "apparel-ecommerce"


# These temporary roots isolate registry/data state; they are not independent
# application deployments. Keep their dependency resolver bound to this repo.
repository_dependency_loader = runtime_dependencies.load_runtime_dependency


def load_repository_runtime_dependency(name: str, project_root: Path | None = None):
    del project_root
    return repository_dependency_loader(name, ROOT)


runtime_dependencies.load_runtime_dependency = load_repository_runtime_dependency

assert_deepseek_defaults_and_key_precedence()
assert_llm_registry_path_detection()


with tempfile.TemporaryDirectory(prefix="abcd-settings-", dir=TEMP_ROOT) as temporary:
    root = Path(temporary)
    main_db, main_workspace_db = prepare_duckdb_project(root)

    # A retired business SQLite file may still exist after the one-time upgrade,
    # but settings and credentials must never be imported from it at runtime.
    legacy_preferences = {
        "requireDeleteNameConfirmation": True,
        "autoSaveDashboardOnSwitch": False,
        "agentCanManageGeneratedAssets": True,
        "agentCanManageManualAssets": True,
        "themeKey": "D2",
    }
    with closing(sqlite3.connect(main_db)) as connection:
        connection.executescript(
            """
            CREATE TABLE "用户偏好" (
                "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                "偏好键" TEXT NOT NULL UNIQUE,
                "偏好JSON" TEXT NOT NULL,
                "创建时间" TEXT NOT NULL,
                "更新时间" TEXT NOT NULL
            );
            CREATE TABLE "本地凭据" (
                "id" INTEGER PRIMARY KEY AUTOINCREMENT,
                "凭据键" TEXT NOT NULL UNIQUE,
                "凭据JSON" TEXT NOT NULL,
                "创建时间" TEXT NOT NULL,
                "更新时间" TEXT NOT NULL
            );
            """
        )
        connection.execute(
            'INSERT INTO "用户偏好" ("偏好键", "偏好JSON", "创建时间", "更新时间") VALUES (?, ?, ?, ?)',
            ("default", json.dumps(legacy_preferences, ensure_ascii=False), "2026-01-01", "2026-01-01"),
        )
        connection.execute(
            'INSERT INTO "本地凭据" ("凭据键", "凭据JSON", "创建时间", "更新时间") VALUES (?, ?, ?, ?)',
            (
                "llm_deepseek",
                json.dumps({
                    "provider": "deepseek",
                    "baseUrl": "https://api.deepseek.com",
                    "model": "deepseek-v4-pro",
                    "matchModel": "deepseek-v4-flash",
                    "apiKey": "LEGACY_TEST_LLM_KEY",
                    "thinking": True,
                    "reasoningEffort": "high",
                }),
                "2026-01-01",
                "2026-01-01",
            ),
        )
        connection.commit()

    previous_environment_keys = {
        name: os.environ.pop(name, None)
        for name in ("DEEPSEEK_API_KEY", "DEEPSEEK_V4_API_KEY")
    }
    try:
        llm_initialization = initialize_global_llm_config(root)
    finally:
        for name, value in previous_environment_keys.items():
            if value is not None:
                os.environ[name] = value
    assert llm_initialization["source"] == "none"
    assert llm_initialization["config"]["apiKey"] == ""
    assert "apiKey" not in public_llm_status(llm_initialization["config"])
    assert public_llm_status(llm_initialization["config"])["configured"] is False
    assert main_workspace_db.suffix == ".duckdb" and main_workspace_db.is_file()

    saved_global_llm = save_global_llm_config(
        root,
        api_key="GLOBAL_TEST_LLM_KEY",
        model_variant="pro",
    )
    assert saved_global_llm["apiKey"] == "GLOBAL_TEST_LLM_KEY"

    blank_workspace = create_workspace(
        root,
        main_db,
        "全局模型空白沙盒",
        mode="blank",
        user_workspace_key="user-main",
    )
    blank_settings = load_settings_state(root, main_db, "user-main", blank_workspace["key"])
    assert blank_settings["effective"]["domainEnhancementPackKey"] == "none"
    assert blank_settings["sources"]["domainEnhancementPackKey"] == "workspace"
    blank_descriptor, blank_store = resolve_workspace_store(
        root,
        main_db,
        blank_workspace["key"],
        expected_user_workspace_key="user-main",
    )
    assert blank_descriptor["storageEngine"] == "duckdb"
    assert blank_store.database_path.suffix == ".duckdb"
    with registered_workspace_connection(root, main_db, "main") as main_connection, registered_workspace_connection(
        root,
        main_db,
        blank_workspace["key"],
    ) as blank_connection:
        main_llm = load_llm_private_config(main_connection, project_root=root, default_db_path=main_db)
        blank_llm = load_llm_private_config(blank_connection, project_root=root, default_db_path=main_db)
        assert main_llm["apiKey"] == blank_llm["apiKey"] == "GLOBAL_TEST_LLM_KEY"
        save_llm_config(
            blank_connection,
            model="deepseek-v4-flash",
            project_root=root,
            default_db_path=main_db,
        )
        blank_status = load_llm_status(blank_connection, project_root=root, default_db_path=main_db)
        assert blank_status["configured"] is True
        assert blank_status["modelVariant"] == "flash"
        assert blank_status["model"] == "deepseek-v4-flash"
        assert "apiKey" not in blank_status
    assert load_global_llm_private_config(root)["modelVariant"] == "flash"
    assert load_global_llm_private_config(root)["apiKey"] == "GLOBAL_TEST_LLM_KEY"

    environment_root = root / "environment-case"
    previous_environment_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "ENVIRONMENT_TEST_LLM_KEY"
    try:
        environment_seed = initialize_global_llm_config(environment_root)
    finally:
        if previous_environment_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = previous_environment_key
    assert environment_seed["source"] == "environment:DEEPSEEK_API_KEY"
    assert environment_seed["config"]["apiKey"] == "ENVIRONMENT_TEST_LLM_KEY"

    assert_global_llm_seed_respects_concurrent_save(root / "environment-concurrent-key", "SYNTHETIC_SAVED_LLM_KEY")
    assert_global_llm_seed_respects_concurrent_save(root / "environment-concurrent-variant", "")

    initial_settings = load_settings_state(root, main_db, "user-main", "main")
    assert initial_settings["overrides"] == {
        "global": {},
        "user": {},
        "workspace": {},
    }
    assert initial_settings["effective"]["themeKey"] == "L1"
    assert initial_settings["sources"]["themeKey"] == "default"
    with closing(sqlite3.connect(credential_database_path(root))) as control_connection:
        assert control_connection.execute(
            "SELECT COUNT(*) FROM global_llm_config WHERE api_key = ?",
            ("LEGACY_TEST_LLM_KEY",),
        ).fetchone()[0] == 0
        assert control_connection.execute(
            "SELECT COUNT(*) FROM setting_overrides WHERE settings_json LIKE ?",
            ('%"themeKey":"D2"%',),
        ).fetchone()[0] == 0

    cleared = clear_setting_overrides(root, main_db, "user-main", "main", "workspace")
    assert cleared["overrides"]["workspace"] == {}
    assert cleared["effective"]["themeKey"] == "L1"
    assert cleared["sources"]["themeKey"] == "default"
    assert cleared["effective"]["requireDeleteNameConfirmation"] is False
    assert cleared["effective"]["autoSaveDashboardOnSwitch"] is True
    assert cleared["effective"]["agentCanManageGeneratedAssets"] is True
    assert cleared["effective"]["agentCanManageManualAssets"] is True
    assert cleared["effective"]["talentPluginEnabled"] is True
    assert cleared["effective"]["domainEnhancementPackKey"] == "none"
    assert cleared["sources"]["domainEnhancementPackKey"] == "default"

    explicit_d1_state = save_setting_overrides(
        root,
        main_db,
        "user-main",
        "main",
        "global",
        {"themeKey": "D1"},
    )
    assert explicit_d1_state["effective"]["themeKey"] == "D1"
    assert explicit_d1_state["sources"]["themeKey"] == "global"
    clear_setting_overrides(root, main_db, "user-main", "main", "global")

    global_state = save_setting_overrides(
        root,
        main_db,
        "user-main",
        "main",
        "global",
        {
            "themeKey": "L1",
            "autoSaveDashboardOnSwitch": True,
            "talentPluginEnabled": False,
            "domainEnhancementPackKey": "none",
        },
    )
    assert global_state["effective"]["themeKey"] == "L1"
    assert global_state["effective"]["autoSaveDashboardOnSwitch"] is True
    assert global_state["sources"]["themeKey"] == "global"
    assert global_state["effective"]["talentPluginEnabled"] is False
    assert global_state["sources"]["talentPluginEnabled"] == "global"
    assert global_state["effective"]["domainEnhancementPackKey"] == "none"
    assert global_state["sources"]["domainEnhancementPackKey"] == "global"

    user_state = save_setting_overrides(
        root,
        main_db,
        "user-main",
        "main",
        "user",
        {
            "agentCanManageManualAssets": True,
            "talentPluginEnabled": True,
            "domainEnhancementPackKey": "apparel-ecommerce",
        },
    )
    assert user_state["effective"]["agentCanManageManualAssets"] is True
    assert user_state["sources"]["agentCanManageManualAssets"] == "user"
    assert "talentPluginEnabled" not in user_state["overrides"]["user"]
    assert user_state["effective"]["talentPluginEnabled"] is False
    assert user_state["effective"]["domainEnhancementPackKey"] == "apparel-ecommerce"
    assert user_state["sources"]["domainEnhancementPackKey"] == "user"

    clone_workspace = create_workspace(
        root,
        main_db,
        "领域设置复制沙盒",
        mode="clone",
        source_workspace_key="main",
        user_workspace_key="user-main",
    )
    clone_state = load_settings_state(root, main_db, "user-main", clone_workspace["key"])
    assert clone_state["effective"]["domainEnhancementPackKey"] == "apparel-ecommerce"
    assert clone_state["sources"]["domainEnhancementPackKey"] == "workspace"

    workspace_state = save_setting_overrides(
        root,
        main_db,
        "user-main",
        "main",
        "workspace",
        {"autoSaveDashboardOnSwitch": False, "themeKey": ""},
    )
    assert workspace_state["overrides"]["workspace"] == {"autoSaveDashboardOnSwitch": False}
    assert workspace_state["effective"]["autoSaveDashboardOnSwitch"] is False
    assert workspace_state["effective"]["themeKey"] == "L1"
    assert workspace_state["sources"]["themeKey"] == "global"
    assert workspace_state["effective"]["domainEnhancementPackKey"] == "apparel-ecommerce"
    assert workspace_state["sources"]["domainEnhancementPackKey"] == "user"

    inherited = clear_setting_overrides(root, main_db, "user-main", "main", "workspace")
    assert inherited["effective"]["autoSaveDashboardOnSwitch"] is True
    assert inherited["sources"]["autoSaveDashboardOnSwitch"] == "global"


with tempfile.TemporaryDirectory(prefix="abcd-settings-domain-default-install-", dir=TEMP_ROOT) as temporary:
    root = Path(temporary)
    main_db, _main_workspace_db = prepare_duckdb_project(root)
    settings_db = credential_database_path(root)
    ensure_schema = settings_registry._ensure_schema

    def check_unpublished_schema(connection: sqlite3.Connection) -> None:
        ensure_schema(connection)
        with closing(sqlite3.connect(settings_db, timeout=1)) as observer:
            assert observer.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name IN ('setting_overrides', 'settings_migrations')"
            ).fetchone()[0] == 0

    with patch.object(settings_registry, "_ensure_schema", side_effect=check_unpublished_schema):
        installed = load_settings_state(root, main_db, "user-main", "main")
    assert installed["effective"]["domainEnhancementPackKey"] == "none"
    assert installed["overrides"]["global"] == {}
    with closing(sqlite3.connect(settings_db)) as observer:
        assert observer.execute("SELECT COUNT(*) FROM settings_migrations").fetchone()[0] == 1


with tempfile.TemporaryDirectory(prefix="abcd-settings-cold-create-recovery-", dir=TEMP_ROOT) as temporary:
    root = Path(temporary)
    main_db, _main_workspace_db = prepare_duckdb_project(root)
    request_key = "settings-cold-create-recovery"
    try:
        with patch("workspace_registry._create_workspace_once", side_effect=SystemExit("fixture interruption")):
            create_workspace(
                root, main_db, "Interrupted creation", mode="blank",
                source_workspace_key="main", user_workspace_key="user-main",
                actor="local-owner", role="owner", source="cli", request_key=request_key,
            )
    except SystemExit as error:
        assert str(error) == "fixture interruption"
    pending = workspace_mutation_intent_for_request(root, request_key)
    assert pending["status"] == "pending_repair" and pending["sideEffectsStarted"]
    report = recover_pending_workspace_mutations(root, main_db)
    assert report["pending"] == report["recovered"] == 1 and report["failures"] == []
    assert workspace_mutation_intent_for_request(root, request_key)["status"] == "success"
    state = load_settings_state(root, main_db, "user-main", "main")
    assert state["effective"]["domainEnhancementPackKey"] == "none"
    assert state["overrides"]["global"] == {}


with tempfile.TemporaryDirectory(prefix="abcd-settings-cleanup-legacy-", dir=TEMP_ROOT) as temporary:
    root = Path(temporary)
    settings_db = credential_database_path(root)
    settings_db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(settings_db)) as connection:
        connection.execute(
            "CREATE TABLE SETTING_OVERRIDES (scope_type TEXT, scope_key TEXT, settings_json TEXT)"
        )
        remaining = ("workspace", "other", '{"themeKey":"D1"}')
        connection.executemany(
            "INSERT INTO SETTING_OVERRIDES VALUES (?, ?, ?)",
            [("user", "user-main", "{}"), ("workspace", "main", "{}"), remaining],
        )
        connection.commit()
    settings_registry.clear_created_context_settings(root, user_workspace_key="user-main", workspace_key="main")
    with closing(sqlite3.connect(settings_db)) as connection:
        assert connection.execute("SELECT * FROM setting_overrides").fetchall() == [remaining]
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name = 'settings_migrations'"
        ).fetchone()[0] == 0


with tempfile.TemporaryDirectory(prefix="abcd-settings-domain-default-upgrade-", dir=TEMP_ROOT) as temporary:
    root = Path(temporary)
    main_db, _main_workspace_db = prepare_duckdb_project(root)
    settings_db = credential_database_path(root)
    settings_db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(settings_db)) as connection:
        connection.executescript(
            """
            CREATE TABLE setting_overrides (
                scope_type TEXT NOT NULL,
                scope_key TEXT NOT NULL,
                settings_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (scope_type, scope_key)
            );
            CREATE TABLE settings_migrations (migration_key TEXT PRIMARY KEY, applied_at TEXT NOT NULL);
            INSERT INTO settings_migrations VALUES ('legacy-user-preferences-v1', '2026-07-16T00:00:00');
            """
        )
        connection.commit()
    upgraded = load_settings_state(root, main_db, "user-main", "main")
    assert upgraded["effective"]["domainEnhancementPackKey"] == "apparel-ecommerce"
    assert upgraded["sources"]["domainEnhancementPackKey"] == "global"
    assert upgraded["overrides"]["global"] == {"domainEnhancementPackKey": "apparel-ecommerce"}
    repeated = load_settings_state(root, main_db, "user-main", "main")
    assert repeated["overrides"]["global"] == upgraded["overrides"]["global"]
    with closing(sqlite3.connect(settings_db)) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM settings_migrations WHERE migration_key = 'domain-enhancement-default-none-v1'"
        ).fetchone()[0] == 1


with tempfile.TemporaryDirectory(prefix="abcd-settings-read-snapshot-", dir=TEMP_ROOT) as temporary:
    with closing(sqlite3.connect(Path(temporary) / "settings.sqlite")) as connection:
        connection.execute(
            "CREATE TABLE setting_overrides (scope_type TEXT COLLATE NOCASE, scope_key TEXT COLLATE NOCASE, "
            "settings_json TEXT, PRIMARY KEY (scope_type, scope_key))"
        )
        connection.executemany(
            "INSERT INTO setting_overrides VALUES (?, ?, ?)",
            [
                ("GLOBAL", "GLOBAL", '{"themeKey":"D1","talentPluginEnabled":false}'),
                ("USER", "USER-MAIN", '{"autoSaveDashboardOnSwitch":false,"talentPluginEnabled":true}'),
                ("workspace", "main", "{invalid"),
                ("workspace", "other", '{"themeKey":"D2"}'),
            ],
        )
        connection.commit()
        statements = []
        connection.set_trace_callback(statements.append)
        snapshot = settings_registry._settings_state_from_connection(connection, "user-main", "main")
        assert len(statements) == 1 and not connection.in_transaction
        assert list(snapshot["overrides"]) == ["global", "user", "workspace"]
        assert snapshot["overrides"]["workspace"] == {}
        assert snapshot["overrides"]["user"] == {"autoSaveDashboardOnSwitch": False}
        assert snapshot["effective"]["themeKey"] == "D1"
        assert snapshot["effective"]["talentPluginEnabled"] is False
        assert snapshot["sources"]["autoSaveDashboardOnSwitch"] == "user"


with tempfile.TemporaryDirectory(prefix="abcd-settings-transaction-ownership-", dir=TEMP_ROOT) as temporary:
    root = Path(temporary)
    main_db, main_workspace_db = prepare_duckdb_project(root)
    settings_db = credential_database_path(root)

    baseline = load_settings_state(root, main_db, "user-main", "main")
    with closing(sqlite3.connect(settings_db)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        staged = save_setting_overrides(
            root,
            main_db,
            "user-main",
            "main",
            "workspace",
            {"themeKey": "D2"},
            connection=connection,
        )
        assert staged["effective"]["themeKey"] == "D2"
        assert connection.in_transaction is True
        connection.rollback()
    assert load_settings_state(root, main_db, "user-main", "main") == baseline

    committed = save_setting_overrides(
        root,
        main_db,
        "user-main",
        "main",
        "workspace",
        {"themeKey": "D3"},
    )
    assert committed["effective"]["themeKey"] == "D3"
    with closing(sqlite3.connect(settings_db)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        staged_clear = clear_setting_overrides(
            root,
            main_db,
            "user-main",
            "main",
            "workspace",
            connection=connection,
        )
        assert staged_clear["effective"]["themeKey"] == "L1"
        assert connection.in_transaction is True
        connection.rollback()
    assert load_settings_state(root, main_db, "user-main", "main")["effective"]["themeKey"] == "D3"

    llm_baseline = save_global_llm_config(
        root,
        api_key="COMMITTED_LLM_KEY",
        model_variant="flash",
    )
    with closing(sqlite3.connect(settings_db)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        staged_llm = save_global_llm_config(
            root,
            api_key="ROLLED_BACK_LLM_KEY",
            model_variant="pro",
            connection=connection,
        )
        assert staged_llm["apiKey"] == "ROLLED_BACK_LLM_KEY"
        assert staged_llm["modelVariant"] == "pro"
        assert connection.in_transaction is True
        connection.rollback()
    assert load_global_llm_private_config(root) == llm_baseline

    previous_root = bi_cli.ROOT
    previous_db_path = bi_cli.DB_PATH
    previous_refresh = bi_cli.refresh_payload_files
    previous_build_system_status = bi_cli.build_system_status
    previous_read_cli_password = bi_cli._read_cli_password
    previous_web_service_probe = bi_cli.probe_abcd_web_service
    bi_cli.ROOT = root
    bi_cli.DB_PATH = main_db
    bi_cli.refresh_payload_files = lambda *_args, **_kwargs: False
    bi_cli.probe_abcd_web_service = lambda **_kwargs: (
        bi_cli.ABCD_WEB_SERVICE_CONNECTION_REFUSED,
        "regression isolated workspace lifecycle",
    )
    workspace_info = {"key": "main", "userWorkspaceKey": "user-main"}
    try:
        preference_args = argparse.Namespace(
            db=main_workspace_db, workspace_info=workspace_info, json=True, yes=True,
            require_delete_name=True, auto_save_on_switch=None,
            agent_manage_ai_assets=None, agent_manage_manual_assets=None,
            theme="", request_key="cli-preferences-transaction",
        )
        preview_args = argparse.Namespace(**{**vars(preference_args), "theme": "D2", "yes": False})
        preview = run_cli_command(bi_cli.command_preferences, preview_args)
        assert preview["dryRun"] and preview["confirmationRequired"] and "audit" not in preview
        assert preview["preferences"]["themeKey"] == "D3" and preview["preview"]["themeKey"] == "D2"
        assert load_settings_state(root, main_db, "user-main", "main") == committed
        run_preferences_audit = settings_service.run_control_plane_audited_mutation

        def audit_without_catalog(connection, spec, mutation, **kwargs):
            with patch("workspace_registry.workspace_registry_lifecycle", side_effect=AssertionError(
                "Settings audit must resolve the workspace catalog before opening its transaction"
            )):
                return run_preferences_audit(connection, spec, mutation, **kwargs)

        with patch.object(settings_service, "run_control_plane_audited_mutation", side_effect=audit_without_catalog):
            preference_result = run_cli_command(bi_cli.command_preferences, preference_args)
            replayed_preference = run_cli_command(bi_cli.command_preferences, preference_args)
        assert preference_result["savedPreferences"]["requireDeleteNameConfirmation"] is True
        assert preference_result["preferenceSettings"]["overrides"]["workspace"]["themeKey"] == "D3"
        assert preference_result["savedPreferenceScope"] == "workspace"
        assert preference_result["audit"]["requestKey"] == "cli-preferences-transaction"
        assert preference_result["preferenceSettings"]["context"] == {
            "userWorkspaceKey": "user-main",
            "userWorkspaceName": "本地用户工作区",
            "workspaceKey": "main",
            "workspaceName": "工作区 1",
        }
        assert replayed_preference["preferenceSettings"] == preference_result["preferenceSettings"]
        assert replayed_preference["audit"]["replayed"] is True
        different_value = argparse.Namespace(**{**vars(preference_args), "require_delete_name": False})
        try:
            run_cli_command(bi_cli.command_preferences, different_value)
        except bi_cli.CliError as error:
            assert str(error) == "requestKey 已用于不同的审计意图"
        else:
            raise AssertionError("an audited preference replay must match the original requested value")
        assert load_settings_state(root, main_db, "user-main", "main")["effective"]["requireDeleteNameConfirmation"] is True
        with closing(sqlite3.connect(settings_db)) as connection:
            audit = connection.execute(
                'SELECT "用户工作区键", "沙盒工作区键", "来源", "对象类型", "动作" '
                'FROM "操作审计" WHERE "请求幂等键" = ?',
                ("cli-preferences-transaction",),
            ).fetchall()
            assert audit == [("user-main", "main", "cli", "settings", "save-workspace")]
            connection.execute(
                'CREATE TRIGGER fail_cli_preferences_audit BEFORE INSERT ON "操作审计" '
                "BEGIN SELECT RAISE(ABORT, 'blocked audit'); END"
            )
            connection.commit()
        failed_preference_args = argparse.Namespace(**{
            **vars(preference_args),
            "request_key": "cli-preferences-audit-failure",
            "require_delete_name": None,
            "auto_save_on_switch": False,
        })
        try:
            run_cli_command(bi_cli.command_preferences, failed_preference_args)
        except sqlite3.Error:
            pass
        else:
            raise AssertionError("CLI preferences must fail when its audit insert fails")
        with closing(sqlite3.connect(settings_db)) as connection:
            connection.execute("DROP TRIGGER fail_cli_preferences_audit")
            connection.commit()
        assert load_settings_state(root, main_db, "user-main", "main")["effective"]["autoSaveDashboardOnSwitch"] is True

        global_llm_args = argparse.Namespace(
            db=main_workspace_db, workspace_info=workspace_info, json=True, set=True, test=False,
            api_key="CLI_GLOBAL_KEY", api_key_env="", base_url="https://api.deepseek.com",
            model="deepseek-v4-pro", match_model="deepseek-v4-flash", model_variant="pro",
            reasoning_effort="high", no_thinking=False, request_key="cli-llm-global",
        )
        global_llm_result = run_cli_command(bi_cli.command_llm_config, global_llm_args)
        assert global_llm_result["configScope"] == "global-registry"
        assert global_llm_result["modelVariant"] == "pro"
        assert global_llm_result["audit"]["requestKey"] == "cli-llm-global"
        assert "CLI_GLOBAL_KEY" not in json.dumps(global_llm_result, ensure_ascii=False)
        assert run_cli_command(bi_cli.command_llm_config, global_llm_args)["audit"]["replayed"] is True
        with closing(sqlite3.connect(settings_db)) as connection:
            assert connection.execute(
                'SELECT COUNT(*) FROM "操作审计" WHERE "请求幂等键" = ? AND "来源" = ? '
                'AND "用户工作区键" = ? AND "沙盒工作区键" = ?',
                ("cli-llm-global", "cli", "global", "registry"),
            ).fetchone()[0] == 1

        custom_db = root / "retired-custom.sqlite"
        custom_db.touch()
        local_llm_args = argparse.Namespace(
            db=custom_db, json=True, set=True, test=False,
            api_key="CLI_LOCAL_KEY", api_key_env="", base_url="https://api.deepseek.com",
            model="deepseek-v4-flash", match_model="deepseek-v4-flash", model_variant="flash",
            reasoning_effort="high", no_thinking=False, request_key="cli-llm-local",
        )
        try:
            run_cli_command(bi_cli.command_llm_config, local_llm_args)
        except bi_cli.CliError:
            pass
        else:
            raise AssertionError("retired SQLite --db must not accept local LLM credentials")
        assert custom_db.stat().st_size == 0
        local_llm_args.db = create_duckdb_file(root / "local-model.duckdb")
        local_llm_args.test = True
        with patch.object(bi_cli, "test_llm_config_candidate", return_value={"ok": True}) as check:
            local_save = run_cli_command(bi_cli.command_llm_config, local_llm_args)
            local_replay = run_cli_command(bi_cli.command_llm_config, local_llm_args)
        assert check.call_args.args[0]["apiKey"] == "CLI_LOCAL_KEY"
        assert local_save["configScope"] == "local-database" and local_save["test"] == {"ok": True}
        assert local_save["status"]["modelVariant"] == "flash" and not local_save["audit"]["replayed"]
        assert local_replay["audit"] == {**local_save["audit"], "replayed": True}
        local_llm_args.set = local_llm_args.test = False
        local_status = run_cli_command(bi_cli.command_llm_config, local_llm_args)
        assert local_status == {
            **local_save["status"], "database": str(local_llm_args.db.resolve()), "configScope": "local-database",
        }
        assert "CLI_LOCAL_KEY" not in json.dumps([local_save, local_replay, local_status])
        assert load_global_llm_private_config(root)["apiKey"] == "CLI_GLOBAL_KEY"

        member_args = argparse.Namespace(
            user_workspace="user-main",
            member="cli-editor",
            name="CLI 编辑成员",
            role="editor",
            disabled=False,
            password_stdin=False,
            yes=True,
            request_key="cli-workspace-member",
            json=True,
        )
        member_result = run_cli_command(bi_cli.command_set_workspace_member, member_args)
        assert member_result["member"]["memberKey"] == "cli-editor"
        assert member_result["audit"]["requestKey"] == "cli-workspace-member"
        assert run_cli_command(bi_cli.command_set_workspace_member, member_args)["audit"]["replayed"] is True

        password_result = coding_agent_password_admin.manage_user_workspace_password(
            root,
            main_db,
            "user-main",
            "CODING_AGENT_OWNER_SECRET",
            request_key="coding-agent-user-password",
            service_probe=lambda: (
                coding_agent_password_admin.ABCD_WEB_SERVICE_CONNECTION_REFUSED,
                "regression maintenance window",
            ),
        )
        assert password_result["authority"] == "coding-agent"
        assert password_result["audit"]["requestKey"] == "coding-agent-user-password"
        assert "CODING_AGENT_OWNER_SECRET" not in json.dumps(password_result, ensure_ascii=False)
        with closing(sqlite3.connect(settings_db)) as connection:
            credential_audits = connection.execute(
                'SELECT "请求幂等键", "来源", "对象类型", "动作", "详情JSON" '
                'FROM "操作审计" WHERE "请求幂等键" IN (?, ?) ORDER BY "请求幂等键"',
                ("coding-agent-user-password", "cli-workspace-member"),
            ).fetchall()
        assert credential_audits == [
            (
                "cli-workspace-member",
                "cli",
                "workspace-member",
                "upsert",
                '{"enabled":true,"role":"editor"}',
            ),
            (
                "coding-agent-user-password",
                "coding-agent",
                "user-workspace",
                "update-password",
                '{"authority":"coding-agent","passwordChanged":"***"}',
            ),
        ]

        created_workspace_result = run_cli_command(
            bi_cli.command_create_workspace,
            argparse.Namespace(
                name="CLI 耐久审计沙盒",
                mode="blank",
                source_workspace="",
                user_workspace="user-main",
                yes=True,
                request_key="cli-workspace-create",
                json=True,
            ),
        )
        created_workspace_key = created_workspace_result["workspace"]["key"]
        lifecycle_args = argparse.Namespace(
            command="archive-workspace",
            workspace=created_workspace_key,
            yes=True,
            request_key="cli-workspace-archive",
            json=True,
        )
        archive_result = run_cli_command(bi_cli.command_workspace_lifecycle, lifecycle_args)
        assert archive_result["workspace"]["status"] == "archived"
        with closing(sqlite3.connect(settings_db)) as connection:
            intents = connection.execute(
                "SELECT request_key, action_key, actor, role, source FROM workspace_mutation_intents "
                "WHERE request_key IN (?, ?) ORDER BY request_key",
                ("cli-workspace-archive", "cli-workspace-create"),
            ).fetchall()
        assert intents == [
            ("cli-workspace-archive", "workspace.archive", "local-owner", "owner", "cli"),
            ("cli-workspace-create", "workspace.create", "local-owner", "owner", "cli"),
        ]

        audit_result = run_cli_command(
            bi_cli.command_audit_events,
            argparse.Namespace(
                db=main_workspace_db,
                workspace_info=workspace_info,
                json=True,
                limit=100,
            ),
        )
        assert any(
            event["requestKey"] == "cli-preferences-transaction"
            and event["userWorkspaceKey"] == "user-main"
            and event["workspaceKey"] == "main"
            for event in audit_result["events"]
        )
        assert not any(
            event["requestKey"] == "cli-llm-global"
            for event in audit_result["events"]
        )
        assert all(
            event["objectType"] == "user-workspace"
            or (
                event["userWorkspaceKey"] == "user-main"
                and event["workspaceKey"] == "main"
            )
            for event in audit_result["events"]
        )

        from product_hardening import AuditEventSpec, record_audit_event, run_control_plane_audited_mutation

        def assert_audit_limit_prefix(connection, record, prefix, tied_at):
            with closing(connection):
                for suffix in ("a", "Z"):
                    key = f"{prefix}-{suffix}"
                    record(connection, AuditEventSpec(
                        user_workspace_key="user-main", workspace_key="main", actor="local-owner", role="owner",
                        source="cli", object_type="fixture", object_key=prefix, action="write",
                        event_key=key, request_key=key, created_at=tied_at,
                    ))
                connection.commit()
            arguments = {"db": main_workspace_db, "workspace_info": workspace_info, "json": True}
            limited = run_cli_command(bi_cli.command_audit_events, argparse.Namespace(**arguments, limit=1))
            full = run_cli_command(bi_cli.command_audit_events, argparse.Namespace(**arguments, limit=2))
            assert [event["eventKey"] for event in full["events"]] == [f"{prefix}-a", f"{prefix}-Z"]
            assert limited["events"] == full["events"][:1], f"Audit limit changed the sorted prefix for {prefix}"

        assert_audit_limit_prefix(
            bi_cli.open_connection(main_workspace_db),
            lambda connection, spec: record_audit_event(connection, spec=spec),
            "workspace-audit-order", "2099-01-01T00:00:00",
        )
        registry_connection = sqlite3.connect(settings_db)
        registry_connection.row_factory = sqlite3.Row
        assert_audit_limit_prefix(
            registry_connection,
            lambda connection, spec: run_control_plane_audited_mutation(connection, spec, lambda _: None),
            "registry-audit-order", "2099-01-01T00:00:01",
        )

        captured_status_scope: dict[str, str] = {}

        def build_status_probe(_connection: WorkspaceDatabaseConnection, _database: Path, **scope: str) -> dict[str, Any]:
            captured_status_scope.update(scope)
            return {"health": {"ok": True}}

        bi_cli.build_system_status = build_status_probe
        run_cli_command(
            bi_cli.command_status,
            argparse.Namespace(db=main_workspace_db, workspace_info=workspace_info, json=True),
        )
        assert captured_status_scope == {
            "user_workspace_key": "user-main",
            "workspace_key": "main",
            "project_root": root,
        }

        custom_preference_args = argparse.Namespace(**{
            **vars(preference_args), "db": custom_db, "request_key": "cli-custom-preferences",
        })
        del custom_preference_args.workspace_info
        try:
            bi_cli.command_preferences(custom_preference_args)
        except bi_cli.CliError as error:
            assert "--workspace" in str(error)
        else:
            raise AssertionError("custom --db preferences must not write legacy sandbox settings")
    finally:
        bi_cli.ROOT = previous_root
        bi_cli.DB_PATH = previous_db_path
        bi_cli.refresh_payload_files = previous_refresh
        bi_cli.build_system_status = previous_build_system_status
        bi_cli._read_cli_password = previous_read_cli_password
        bi_cli.probe_abcd_web_service = previous_web_service_probe

runtime_dependencies.load_runtime_dependency = repository_dependency_loader

with tempfile.TemporaryDirectory(prefix="abcd-settings-http-replay-", dir=TEMP_ROOT) as temporary:
    project = Path(temporary)
    control_db = project / "control.sqlite"
    with patch("bi_metadata.LLM_PROJECT_ROOT", project), temporary_dashboard_server(project, control_db) as origin:
        assert_tested_global_llm_config(origin, project, control_db)
        field = "autoSaveDashboardOnSwitch"
        payload = {"scope": "workspace", "requestKey": "settings-http-replay"}
        status, saved = request_json_error(origin, "/api/preferences", {**payload, "preferences": {field: None}}, 10)
        assert status == 200 and saved["audit"]["replayed"] is False and saved["savedPreferences"][field] is True
        status, replayed = request_json_error(origin, "/api/preferences", {**payload, "preferences": {field: "ignored"}}, 10)
        assert status == 200 and replayed["audit"] == {**saved["audit"], "replayed": True}
        status, conflict = request_json_error(origin, "/api/preferences", {**payload, "preferences": {field: True}}, 10)
        assert status == 409 and conflict == {
            "error": "requestKey 已用于不同的审计意图", "code": "AUDIT_REQUEST_CONFLICT", "committed": False,
        }
        stored = load_settings_state(project, control_db, "user-main", "main")["overrides"]["workspace"]
        assert field not in stored, stored

        provider = RecordingProvider(BUILTIN_WEB_AGENT_DOMAIN_PACK_PROVIDER)
        save_setting_overrides(project, control_db, "user-main", "main", "workspace", {
            "domainEnhancementPackKey": "apparel-ecommerce",
        })
        with patch("web_agent.domain_packs.configured_web_agent_domain_pack_providers", return_value=(provider,)):
            preferences = request_get_json(origin, "/api/preferences", 10)
        assert preferences["preferences"]["domainEnhancementPackKey"] == "apparel-ecommerce"
        assert [scope for kind, scope in provider.calls if kind == "resolve"] == [
            {"userWorkspaceKey": "user-main", "workspaceKey": "main"},
            {"userWorkspaceKey": "user-main", "workspaceKey": "main"},
        ], "each HTTP context must resolve its configured pack once on the authenticated scope"


        import dashboard_server
        from bi_metadata import DEFAULT_THEME_PALETTES, read_theme_palette
        from product_hardening import list_audit_events

        scope = {"user_workspace_key": "user-main", "workspace_key": "main"}
        _, theme_store = resolve_workspace_store(project, control_db, "main", expected_user_workspace_key="user-main")
        descriptor = theme_store.descriptor
        with closing(connect_workspace_database(descriptor, project_root=ROOT)) as connection:
            connection.execute("CREATE TABLE theme_commit_probe (id INTEGER PRIMARY KEY)")
        native_mutation = settings_service.run_audited_mutation

        def fail_theme_commit(connection, spec, mutation):
            outcome = native_mutation(connection, spec, mutation)
            connection.execute("INSERT INTO theme_commit_probe VALUES (1), (2)")
            with closing(connect_workspace_database(descriptor, project_root=ROOT)) as competitor:
                competitor.execute("INSERT INTO theme_commit_probe VALUES (1)")
                competitor.commit()
            return outcome

        theme_key = "synthetic-theme-commit"
        base = next(item for item in DEFAULT_THEME_PALETTES if item["themeKey"] == "D2")
        for action in ("save", "delete"):
            request_key = f"synthetic-theme-commit-{action}"
            theme_payload = {"action": action, "requestKey": request_key, "themeKey": theme_key,
                             "theme": {"themeKey": theme_key, "name": "Fixture theme",
                                       "mode": base["mode"], "tokens": base["tokens"]}}
            with patch.object(settings_service, "run_audited_mutation", fail_theme_commit):
                status, receipt = request_json_error(origin, "/api/theme-palettes", theme_payload, 10)
            assert status == 500 and "Failed to commit" in receipt["error"] and "audit" not in receipt, receipt
            with closing(connect_workspace_database(descriptor, project_root=ROOT)) as connection:
                palette = read_theme_palette(connection, theme_key)
                assert (palette is None if action == "save" else palette["enabled"]), palette
                assert not any(event["requestKey"] == request_key for event in list_audit_events(connection, **scope))
                assert [row[0] for row in connection.execute("SELECT id FROM theme_commit_probe")] == [1]
                connection.execute("DELETE FROM theme_commit_probe")
                connection.commit()
            status, retried = request_json_error(origin, "/api/theme-palettes", theme_payload, 10)
            assert status == 200 and not retried["audit"]["replayed"], retried
            status, replayed = request_json_error(origin, "/api/theme-palettes", theme_payload, 10)
            assert status == 200 and replayed["audit"] == {**retried["audit"], "replayed": True}, replayed
            if action == "save":
                assert replayed["savedThemePalette"] == retried["savedThemePalette"]
                for level in ("global", "user"):
                    status, rejected = request_json_error(origin, "/api/preferences", {
                        "scope": level, "preferences": {"themeKey": theme_key},
                    }, 10)
                    assert status == 400 and rejected == {"error": "全局和用户设置只能选择内置主题；自定义主题属于当前沙盒"}
            else:
                assert replayed["deletedThemePalette"] == {"themeKey": theme_key, "replayed": True}

        native_encode = dashboard_server._encode_response_json

        def fail_preferences_projection(*args, **kwargs):
            raise ValueError("synthetic preference projection failure")

        def fail_full_preferences_encoding(payload):
            if "savedPreferenceScope" in payload and "tableColumns" in payload:
                fail_preferences_projection()
            return native_encode(payload)

        for settings_scope, stage, field, failure in (
            ("global", "build_payload", "requireDeleteNameConfirmation", fail_preferences_projection),
            ("user", "write_payload_files", "autoSaveDashboardOnSwitch", fail_preferences_projection),
            ("workspace", "_encode_response_json", "agentCanManageManualAssets", fail_full_preferences_encoding),
        ):
            previous = load_settings_state(project, control_db, "user-main", "main")
            expected = not previous["effective"][field]
            payload = {
                "scope": settings_scope, "preferences": {field: expected},
                "requestKey": f"settings-postcommit-{stage}",
            }
            with patch.object(dashboard_server, stage, failure):
                status, receipt = request_json_error(origin, "/api/preferences", payload, 10)
            assert status == 200 and receipt["warnings"] and not receipt["audit"]["replayed"], receipt
            assert ("tableColumns" in receipt) == (stage == "write_payload_files")
            settings = receipt["config"]["preferenceSettings"]
            assert settings["overrides"][settings_scope][field] is expected
            assert (settings["context"]["userWorkspaceKey"], settings["context"]["workspaceKey"]) == ("user-main", "main")
            stored = load_settings_state(project, control_db, "user-main", "main")
            assert stored["overrides"][settings_scope][field] is expected
            status, replay = request_json_error(origin, "/api/preferences", payload, 10)
            assert status == 200 and replay["audit"] == {**receipt["audit"], "replayed": True}

        clear_request = {"scope": "workspace", "action": "clear", "requestKey": "clear-settings-postcommit"}
        with patch.object(dashboard_server, "build_payload", fail_preferences_projection):
            status, receipt = request_json_error(origin, "/api/preferences", clear_request, 10)
        assert status == 200 and receipt["warnings"] and not receipt["audit"]["replayed"], receipt
        assert receipt["config"]["preferenceSettings"]["overrides"]["workspace"] == {}
        assert "tableColumns" not in receipt
        status, replay = request_json_error(origin, "/api/preferences", clear_request, 10)
        assert status == 200 and replay["audit"] == {**receipt["audit"], "replayed": True}


print("settings hierarchy regression passed")
