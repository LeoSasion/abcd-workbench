import json
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bi_metadata import DEFAULT_THEME_PALETTES, ensure_theme_palette_table
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor
from workspace_database import WorkspaceDatabaseConnection, workspace_database


def verify_default_theme_migration(connection: WorkspaceDatabaseConnection) -> None:
    ensure_theme_palette_table(connection)

    default_by_key = {item["themeKey"]: item for item in DEFAULT_THEME_PALETTES}
    expected_d1 = default_by_key["D1"]["tokens"]
    stale_d1 = dict(expected_d1)
    stale_d1["primary"] = "#0F7F8A"
    stale_d1["primaryHover"] = "#0B6C76"

    connection.execute(
        """
        UPDATE "主题配色"
        SET "TokenJSON" = ?, "更新时间" = '2000-01-01T00:00:00'
        WHERE "主题键" = 'D1'
        """,
        (json.dumps(stale_d1, ensure_ascii=False, separators=(",", ":")),),
    )

    ensure_theme_palette_table(connection)

    row = connection.execute(
        'SELECT "TokenJSON", "创建来源" FROM "主题配色" WHERE "主题键" = ?',
        ("D1",),
    ).fetchone()
    if not row:
        raise AssertionError("D1 theme was not created.")
    tokens = json.loads(row["TokenJSON"])
    if tokens != expected_d1:
        raise AssertionError(f"D1 system theme did not migrate to default tokens: {tokens}")
    if row["创建来源"] != "system":
        raise AssertionError("D1 system theme source was not preserved as system.")

    disabled_count = connection.execute(
        'SELECT COUNT(*) AS count FROM "主题配色" WHERE "启用" = 0 AND "创建来源" = \'system\''
    ).fetchone()["count"]
    if disabled_count:
        raise AssertionError("System themes should remain enabled after migration.")


def main() -> None:
    temp_root = ROOT / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-theme-palettes-", dir=temp_root) as temporary:
        database = Path(temporary) / "theme-palettes.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor(
            "duckdb",
            database,
            "regression-user",
            "regression-theme-palettes",
        )
        with workspace_database(
            descriptor,
            purpose="regression-theme-palettes",
            project_root=ROOT,
        ) as connection:
            verify_default_theme_migration(connection)

    print("theme palette defaults regression passed")


if __name__ == "__main__":
    main()
