import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bi_metadata
from bi_metadata import (
    DEFAULT_THEME_PALETTES,
    DEFAULT_USER_PREFERENCES,
    delete_theme_palette,
    ensure_theme_palette_table,
    ensure_user_preferences_table,
    list_theme_palettes,
    save_user_preferences,
    upsert_theme_palette,
)
from export_dashboard_data import load_app_config
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor
from workspace_database import WorkspaceDatabaseConnection, workspace_database


def verify_theme_palette_visibility(connection: WorkspaceDatabaseConnection) -> None:
    preferences = ensure_user_preferences_table(connection)
    ensure_theme_palette_table(connection)

    system_keys = {item["themeKey"] for item in DEFAULT_THEME_PALETTES}
    visible_before = list_theme_palettes(connection)
    visible_before_keys = {item["themeKey"] for item in visible_before}
    if visible_before_keys != system_keys:
        raise AssertionError(f"Visible default themes drifted: {sorted(visible_before_keys)}")

    initial = load_app_config(connection)
    assert initial["preferences"] == preferences
    assert {item["themeKey"] for item in initial["themePalettes"]} == system_keys
    default_theme_key = preferences["themeKey"]
    if default_theme_key != DEFAULT_USER_PREFERENCES["themeKey"]:
        raise AssertionError(f"Loaded preference theme drifted: {default_theme_key}")
    if default_theme_key not in visible_before_keys:
        raise AssertionError(f"Default preference theme is not visible: {default_theme_key}")

    base = next(item for item in DEFAULT_THEME_PALETTES if item["themeKey"] == "D2")
    custom_key = "custom-visibility-test"
    with patch.object(
        bi_metadata, "normalize_theme_tokens", wraps=bi_metadata.normalize_theme_tokens,
    ) as token_reads:
        custom = upsert_theme_palette(
            connection,
            {
                "themeKey": custom_key,
                "name": "Visibility Regression Theme",
                "mode": base["mode"],
                "tokens": base["tokens"],
                "sort": 999,
            },
        )

    assert token_reads.call_count == 2, "saving must normalize just the submitted and saved palettes"
    visible_with_custom_keys = {item["themeKey"] for item in list_theme_palettes(connection)}
    if custom_key not in visible_with_custom_keys:
        raise AssertionError("New custom theme should be visible before deletion.")

    selected = save_user_preferences(connection, {**preferences, "themeKey": custom_key})
    existing = load_app_config(connection)
    assert existing["preferences"] == selected
    assert custom in existing["themePalettes"]
    save_user_preferences(connection, preferences)
    delete_theme_palette(connection, custom_key)
    visible_after_delete = list_theme_palettes(connection)
    visible_after_delete_keys = {item["themeKey"] for item in visible_after_delete}
    if custom_key in visible_after_delete_keys:
        raise AssertionError("Deleted custom theme leaked into visible theme list.")
    if visible_after_delete_keys != system_keys:
        raise AssertionError(f"Visible themes after deletion drifted: {sorted(visible_after_delete_keys)}")

    all_themes = list_theme_palettes(connection, enabled_only=False)
    disabled_custom = [item for item in all_themes if item["themeKey"] == custom_key]
    if len(disabled_custom) != 1:
        raise AssertionError("Deleted custom theme should remain as one disabled metadata row.")
    if disabled_custom[0]["enabled"]:
        raise AssertionError("Deleted custom theme should be disabled.")

    print(json.dumps({
        "ok": True,
        "visibleThemeCount": len(visible_after_delete),
        "visibleThemes": sorted(visible_after_delete_keys),
        "hiddenDeletedTheme": custom_key,
        "defaultThemeKey": default_theme_key,
    }, ensure_ascii=False, indent=2))


def main() -> None:
    temp_root = ROOT / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-theme-palette-visibility-", dir=temp_root) as temporary:
        database = Path(temporary) / "theme-palette-visibility.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        descriptor = WorkspaceStorageDescriptor(
            "duckdb",
            database,
            "regression-user",
            "regression-theme-palette-visibility",
        )
        with workspace_database(
            descriptor,
            purpose="regression-theme-palette-visibility",
            project_root=ROOT,
        ) as connection:
            verify_theme_palette_visibility(connection)


if __name__ == "__main__":
    main()
