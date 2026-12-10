import json
import re
import sys
import tempfile
import zipfile
from unittest.mock import patch
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from import_dashboard_data import (
    execute_staged_import,
    open_fastexcel_table,
    open_xlsx_table,
    read_uploaded_table,
    stage_uploaded_table,
    validate_upload_suffix,
)
from runtime_dependencies import load_duckdb
from storage_engine import WorkspaceStorageDescriptor, workspace_store
from tabular_file_utils import TabularRowShapeError, clean_cell, detect_csv_encoding, iter_csv_rows, make_unique_headers, read_csv_header
from workspace_database import workspace_database


def write_sample_xlsx(path: Path) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["订单id", "订单来源", "订单来源"])
    sheet.append(["A-1", "视频", "抖音"])
    sheet.append(["A-2", "直播", "店铺"])
    workbook.save(path)
    workbook.close()


def copy_xlsx_with_dimension(source_path: Path, target_path: Path, dimension: bytes | None) -> None:
    replacement = b"" if dimension is None else br"\g<1>" + dimension + br"\g<2>"
    with zipfile.ZipFile(source_path) as source, zipfile.ZipFile(target_path, "w") as target:
        for item in source.infolist():
            content = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                content, replacements = re.subn(
                    br'(<dimension[^>]*\bref=")[^"]+("[^>]*/>)',
                    replacement,
                    content,
                    count=1,
                )
                assert replacements == 1
            target.writestr(item, content)


def main() -> None:
    assert clean_cell(None) == ""
    assert clean_cell("\ufeff\t ' value ") == "value"
    assert clean_cell(" \t ") == ""
    assert clean_cell("  '00123456789012345678901234567890  ") == "00123456789012345678901234567890"
    assert make_unique_headers(["字段", "字段", "字段_2", "字段"]) == ["字段", "字段_3", "字段_2", "字段_4"]
    project_root = Path(__file__).resolve().parents[1]
    tmp_root = project_root / "tmp"
    tmp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tabular-file-utils-", dir=tmp_root) as tmp_dir:
        csv_path = Path(tmp_dir) / "sample.csv"
        csv_path.write_text("\ufeffSKU,订单来源,订单来源\nA-1,视频,抖音\n", encoding="utf-8-sig")
        assert detect_csv_encoding(csv_path) == "utf-8-sig"
        assert read_csv_header(csv_path) == ["SKU", "订单来源", "订单来源_2"]
        assert list(iter_csv_rows(csv_path)) == [
            (2, {"SKU": "A-1", "订单来源": "视频", "订单来源_2": "抖音"}),
        ]

        gb18030_path = Path(tmp_dir) / "gb18030.csv"
        gb18030_path.write_bytes("订单号,名称\n A-1 ,'简体中文\n".encode("gb18030"))
        assert detect_csv_encoding(gb18030_path) == "gb18030"
        assert list(iter_csv_rows(gb18030_path)) == [
            (2, {"订单号": "A-1", "名称": "简体中文"}),
        ]

        big5_path = Path(tmp_dir) / "big5.csv"
        big5_path.write_bytes("訂單號,名稱\n A-2 ,'繁體中文\n".encode("big5"))
        assert detect_csv_encoding(big5_path) == "big5"
        assert list(iter_csv_rows(big5_path)) == [
            (2, {"訂單號": "A-2", "名稱": "繁體中文"}),
        ]

        invalid_path = Path(tmp_dir) / "invalid-after-sample.csv"
        invalid_path.write_bytes(b"field\n" + (b"A" * 300_000) + b"\xff")
        # Encoding selection is prefix-bounded; the one row parser owns full
        # strict validation so large CSV files are not scanned twice.
        assert detect_csv_encoding(invalid_path) == "utf-8-sig"
        assert read_csv_header(invalid_path) == ["field"]
        try:
            list(iter_csv_rows(invalid_path, encoding="utf-8-sig"))
        except UnicodeError:
            pass
        else:
            raise AssertionError("唯一 CSV 解析遍必须严格拒绝损坏字节")

        for filename, content, actual_columns in (
            ("extra.csv", "a,b\n1,2,3\n", 3),
            ("missing.csv", "a,b\n1\n", 1),
        ):
            malformed = Path(tmp_dir) / filename
            malformed.write_text(content, encoding="utf-8")
            try:
                list(iter_csv_rows(malformed, encoding="utf-8"))
            except TabularRowShapeError as error:
                assert error.details == {
                    "sourceRow": 2,
                    "expectedColumns": 2,
                    "actualColumns": actual_columns,
                    "rejectedRows": 0,
                }
            else:
                raise AssertionError("畸形 CSV 必须整批失败")

        import_db = Path(tmp_dir) / "staged-import.duckdb"
        load_duckdb(project_root).connect(str(import_db)).close()
        descriptor = WorkspaceStorageDescriptor(
            "duckdb",
            import_db,
            "regression-user",
            "preview-workspace",
        )
        import_engine = workspace_store(descriptor, project_root=project_root).import_engine()
        with workspace_database(
            descriptor,
            purpose="regression-staged-import",
            project_root=project_root,
        ) as connection:
            connection.execute('CREATE SEQUENCE "preview_nav_id_seq" START 2')
            connection.execute(
                '''CREATE TABLE "应用导航" (
                    "id" BIGINT PRIMARY KEY DEFAULT nextval('preview_nav_id_seq'),
                    "模块键" TEXT NOT NULL,
                    "模块名称" TEXT NOT NULL,
                    "数据表键" TEXT NOT NULL,
                    "模块类型" TEXT NOT NULL,
                    "排序" INTEGER NOT NULL,
                    "创建时间" TEXT,
                    "更新时间" TEXT
                )'''
            )
            connection.commit()

            table_key = ""
            staging_table = "__abcd_import_stage_aaaaaaaaaaaaaaaaaaaaaaaa"
            for action, row, before_rows in (("create", "A-1,10", 0), ("append", "A-2,20", 1)):
                upload_path = Path(tmp_dir) / f"duckdb-only-{action}.csv"
                upload_path.write_text(f"record_key,amount\n{row}\n", encoding="utf-8")
                stage_uploaded_table(connection, staging_table, upload_path.name, upload_path, import_engine=import_engine)
                result = execute_staged_import(
                    connection,
                    staging_table=staging_table,
                    filename=upload_path.name,
                    action=action,
                    table_key=table_key,
                    source="regression",
                )
                assert result["beforeRows"] == before_rows and result["afterRows"] == before_rows + 1
                table_key = result["tableKey"]
            connection.rollback()

        valid_xlsx_path = Path(tmp_dir) / "valid-dimension.xlsx"
        write_sample_xlsx(valid_xlsx_path)
        xlsx_path = Path(tmp_dir) / "incorrect-dimension.xlsx"
        copy_xlsx_with_dimension(valid_xlsx_path, xlsx_path, b"A1")
        expected_header = ["订单id", "订单来源", "订单来源_2"]
        expected_rows = [
            {"订单id": "A-1", "订单来源": "视频", "订单来源_2": "抖音"},
            {"订单id": "A-2", "订单来源": "直播", "订单来源_2": "店铺"},
        ]
        with open_fastexcel_table(valid_xlsx_path) as (_, rows):
            assert next(rows)[0] == 2
        assert next(rows, None) is None, "Closing the preview must stop the buffered row iterator"
        valid_header, valid_rows = read_uploaded_table(valid_xlsx_path.name, valid_xlsx_path)
        assert valid_header == expected_header
        assert valid_rows == expected_rows
        with open_xlsx_table(xlsx_path) as (header, rows):
            assert header == expected_header
            assert list(rows) == list(enumerate(expected_rows, start=2))
        with patch.object(openpyxl, "load_workbook", wraps=openpyxl.load_workbook) as open_workbook:
            uploaded_header, uploaded_rows = read_uploaded_table(xlsx_path.name, xlsx_path)
            assert open_workbook.call_count == 1
        assert uploaded_header == expected_header
        assert uploaded_rows == expected_rows

        formatted_path = Path(tmp_dir) / "formatting-only-cells.xlsx"
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet["A1"].font = openpyxl.styles.Font(size=36)
        sheet["B3"] = "订单id"
        sheet["D3"] = "金额"
        sheet["B4"] = "A-2"
        sheet["D4"] = 12.5
        sheet["Z100"].font = openpyxl.styles.Font(size=72)
        workbook.save(formatted_path)
        workbook.close()
        with open_xlsx_table(formatted_path) as (header, rows):
            assert header == ["订单id", "金额"]
            assert list(rows) == [(4, {"订单id": "A-2", "金额": "12.5"})]
        formatted_header, formatted_rows = read_uploaded_table(formatted_path.name, formatted_path)
        assert formatted_header == ["订单id", "金额"]
        assert formatted_rows == [{"订单id": "A-2", "金额": "12.5"}]

        unsized_path = Path(tmp_dir) / "missing-dimension.xlsx"
        copy_xlsx_with_dimension(valid_xlsx_path, unsized_path, None)
        with open_xlsx_table(unsized_path) as (header, rows):
            assert header == expected_header
            assert list(rows) == list(enumerate(expected_rows, start=2))
        unsized_header, unsized_rows = read_uploaded_table(unsized_path.name, unsized_path)
        assert unsized_header == expected_header
        assert unsized_rows == expected_rows

        for filename in ("orders.xls", "orders.xlsx", "orders.xlsm", "orders.xlsb"):
            assert validate_upload_suffix(filename) == Path(filename).suffix
    print(json.dumps({
        "ok": True,
        "encoding": "utf-8-sig",
        "csvRows": 1,
        "xlsxRows": len(expected_rows),
        "unsizedXlsxRows": len(unsized_rows),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
