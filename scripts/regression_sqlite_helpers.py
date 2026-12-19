import json
import sys
import tempfile
from contextlib import closing
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sqlite_helpers import (
    next_sort, quote_identifier, row_to_dict, table_columns, table_count, table_data_columns, table_exists,
)
from export_dashboard_data import select_rows
from runtime_dependencies import load_duckdb
from storage_engine import (
    StorageEngineError,
    WorkspaceStorageDescriptor,
    quote_identifier as quote_required_identifier,
    quote_sql_identifier,
)
from workspace_database import (
    WorkspaceRow,
    connect_workspace_database,
    database_table_columns,
    database_table_exists,
)


def exercise_row_conversion() -> None:
    class CountedRow(WorkspaceRow):
        reads = 0

        def __getitem__(self, key):
            self.reads += 1
            return super().__getitem__(key)

    row = CountedRow(["null", "zero", "false", "empty", "Name", "name", "Name"],
                     [None, 0, False, "", "first", "second", "third"])
    assert row_to_dict(row) == {
        "null": "", "zero": 0, "false": False, "empty": "", "Name": "first", "name": "first",
    }
    assert row.reads == len(row), "each named column must only be read once"
    assert row_to_dict(WorkspaceRow([], [])) == {}
    unicode_row = WorkspaceRow(["Ä", "ä", "Straße", "STRASSE", "销售Amount"], [1, 2, 3, 4, 5])
    assert row_to_dict(unicode_row) == {"Ä": 1, "ä": 2, "Straße": 3, "STRASSE": 4, "销售Amount": 5}
    assert unicode_row["销售AMOUNT"] == 5 and unicode_row["straße"] == 3 and unicode_row["strasse"] == 4
    ordinary = WorkspaceRow(["中文", "null", "zero", "false"], ["  原样保留  ", None, 0, False])
    with patch.object(WorkspaceRow, "__getitem__", side_effect=AssertionError("unique columns need no named lookup")):
        assert row_to_dict(ordinary) == {"中文": "  原样保留  ", "null": "", "zero": 0, "false": False}
    for columns, values in [
        (["Name", "name", "Name"], [None, 2, 3]),
        (["Straße", "STRASSE"], [1, 2]),
        (["Σ", "σ", "ς"], ["first", "second", "third"]),
        (["", ""], [0, 1]),
    ]:
        collision = WorkspaceRow(columns, values)
        expected = {key: "" if collision[key] is None else collision[key] for key in collision.keys()}
        assert row_to_dict(collision) == expected
        assert list(collision.items()) == [(key, collision[key]) for key in columns]
    subclass = CountedRow(["a", "b"], [None, 2])
    assert row_to_dict(subclass) == {"a": "", "b": 2} and subclass.reads == 2
    assert row_to_dict({"a": None, "b": False}) == {"a": "", "b": False}


def exercise() -> None:
    temp_root = ROOT / "tmp"
    temp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abcd-database-helpers-", dir=temp_root) as temporary:
        database = Path(temporary) / "helpers.duckdb"
        load_duckdb(ROOT).connect(str(database)).close()
        connection = connect_workspace_database(
            WorkspaceStorageDescriptor("duckdb", database, "user-main", "main"),
            purpose="database-helpers-regression",
            project_root=ROOT,
        )
        try:
            table_name = 'sales"2026'
            separate = connection.execute('SELECT 10 AS "Ä", 99 AS "ä", 2 AS "ß", 3 AS "ss", 4 AS "销售Amount"').fetchone()
            assert row_to_dict(separate) == {"Ä": 10, "ä": 99, "ß": 2, "ss": 3, "销售Amount": 4}
            assert separate["销售amount"] == 4 and separate["SS"] == 3
            assert quote_identifier(table_name) == '"sales""2026"'
            assert not table_exists(connection, table_name)
            assert table_columns(connection, table_name) == table_data_columns(connection, table_name) == []
            assert table_count(connection, table_name) == 0
            connection.execute(
                f"CREATE TABLE {quote_identifier(table_name)} (id BIGINT, amount REAL)"
            )
            connection.executemany(
                f"INSERT INTO {quote_identifier(table_name)} (id, amount) VALUES (?, ?)",
                [(1, 12.5), (2, 7.25)],
            )
            assert table_exists(connection, table_name)
            assert table_columns(connection, table_name) == ["id", "amount"]
            assert table_data_columns(connection, table_name) == ["amount"]
            assert table_count(connection, table_name) == 2
            assert next_sort(connection, table_name) == 10
            connection.execute(f"ALTER TABLE {quote_identifier(table_name)} ADD COLUMN rank INTEGER DEFAULT 0")
            connection.execute(f"UPDATE {quote_identifier(table_name)} SET rank = 30 WHERE id = 1")
            assert next_sort(connection, table_name, "rank") == 40
            assert table_data_columns(connection, table_name) == ["amount", "rank"]
            connection.execute('CREATE TABLE legacy_fields ("first" TEXT, "ID" BIGINT, "last" TEXT)')
            assert table_data_columns(connection, "legacy_fields") == ["first", "ID", "last"]
            connection.execute('CREATE TABLE samples (label TEXT, amount INTEGER, enabled BOOLEAN)')
            connection.execute("INSERT INTO samples VALUES (NULL, 0, FALSE), ('', NULL, TRUE)")
            expected = [{"label": "", "amount": 0, "enabled": False},
                        {"label": "", "amount": "", "enabled": True}]
            assert select_rows(connection, "samples") == expected
            assert select_rows(connection, "samples", []) == expected
            assert select_rows(connection, "samples", limit=0) == expected[:1]
            projected = select_rows(connection, "samples", ["enabled", "missing", "amount", "enabled"])
            assert projected == [{"enabled": False, "amount": 0}, {"enabled": True, "amount": ""}]
            assert list(projected[0]) == ["enabled", "amount"]
            assert select_rows(connection, "samples", ["LABEL", "missing"]) == []
            assert select_rows(connection, "missing") == []
            assert select_rows(connection, table_name, ["amount"], limit=1) == [{"amount": 12.5}]
            detached = connection.execute('SELECT NULL AS "Name", 42 AS "name", 0 AS "zero"').fetchone()
            assert row_to_dict(detached) == {"Name": "", "name": "", "zero": 0}
            ordinary = connection.execute('SELECT 1 AS value, NULL AS missing').fetchone()
        finally:
            connection.close()
        assert row_to_dict(ordinary) == {"value": 1, "missing": ""}, "detached rows remain usable after close"
        import sqlite3
        with closing(sqlite3.connect(Path(temporary) / "control-fixture.sqlite")) as control:
            control.row_factory = sqlite3.Row
            assert row_to_dict(control.execute('SELECT NULL AS missing, 0 AS zero').fetchone()) == {"missing": "", "zero": 0}


def main() -> None:
    assert table_exists is database_table_exists and table_columns is database_table_columns
    assert quote_identifier is quote_sql_identifier
    for name in ("业务表", 'sales"2026', 'schema字面.字段'):
        assert quote_identifier(name) == quote_required_identifier(name)
    assert quote_identifier("") == '""'
    for name in ("", "bad\x00name"):
        try:
            quote_required_identifier(name)
        except StorageEngineError:
            pass
        else:
            raise AssertionError("strict storage identifier validation must be preserved")
    exercise_row_conversion()
    exercise()
    print(json.dumps({"ok": True, "engine": "duckdb"}))


if __name__ == "__main__":
    main()
