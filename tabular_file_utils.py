import csv
import codecs
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from runtime_dependencies import load_fastexcel, load_pyarrow


_ENCODING_SAMPLE_BYTE_LIMIT = 256 * 1024
EXCEL_WORKBOOK_SUFFIXES = frozenset({".xls", ".xlsx", ".xlsm", ".xlsb"})
OPENPYXL_WORKBOOK_SUFFIXES = frozenset({".xlsx", ".xlsm"})
TABULAR_IMPORT_SUFFIXES = frozenset({".csv", *EXCEL_WORKBOOK_SUFFIXES})
_COMMON_CHINESE_CHARACTERS = frozenset(
    "的一是在不了有和人这這中大为為上个個国國我以要他时時来來用们們生到作地于於出就分对對成会會可主发發年"
    "动動同工也能下过過子说說产產种種面而方后後多定行学學法所民得经經十三之进進着著等部度家电電力里"
    "如水化高自二理起小物加量都两兩体體制机機当當使点點从從业業本去把性好应應开開它合还還因由其些然"
    "前外天政四日那社事平形相全表间間样樣与與关關各重新线線内数數正心反你明看原又利比或但气氣第向道"
    "命此变變条條只没沒结結解问問意建月公无無系很情者最立代想已通提直题題程展果料象员員位入常文总總"
    "次品式活设設及管特件长長求基资資边邊流路级級少图圖山接知较較将將组組见見计計手角期根论論运運指"
    "区區强放决決西被做必先回任取据據处處队隊南给給色光门門即保治北造百规規领領海口东東导導器志世金"
    "增思术術极極交受联聯认認共权權收证證改清美再转轉更单單风風切打白教速花带帶安场場身车車例真务務"
    "具万萬每目至达達走示声聲完名号號称稱订单簡體中文訂單名稱繁體"
)


class TabularRowShapeError(ValueError):
    def __init__(self, source_row: int, expected_columns: int, actual_columns: int):
        self.details = {
            "sourceRow": int(source_row),
            "expectedColumns": int(expected_columns),
            "actualColumns": int(actual_columns),
            "rejectedRows": 0,
        }
        super().__init__(
            f"CSV 第 {source_row} 行字段数不一致："
            f"预期 {expected_columns} 列，实际 {actual_columns} 列"
        )


def clean_cell(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    text = text.lstrip("\ufeff").lstrip("\t").strip()
    if text.startswith("'"):
        text = text[1:].strip()
    return text


def make_unique_headers(values) -> list[str]:
    normalized = [clean_cell(value) for value in values]
    reserved = {value for value in normalized if value}
    used: set[str] = set()
    result: list[str] = []
    for value in normalized:
        if not value or value not in used:
            result.append(value)
            if value:
                used.add(value)
            continue
        suffix = 2
        candidate = f"{value}_{suffix}"
        while candidate in reserved or candidate in used:
            suffix += 1
            candidate = f"{value}_{suffix}"
        result.append(candidate)
        used.add(candidate)
    return result


def excel_header_projection(values) -> tuple[list[str], list[int]]:
    """Keep only named Excel columns; formatting-only cells have no value."""

    materialized = list(values)
    indexes = [index for index, value in enumerate(materialized) if clean_cell(value)]
    return make_unique_headers(materialized[index] for index in indexes), indexes


def _fastexcel_named_column_indexes(reader, sheet: int | str) -> list[int]:
    """Resolve named worksheet columns before loading data batches.

    fastexcel 0.20 does not expose ``column_name_from`` while invoking a
    ``use_columns`` callback.  A metadata-only sheet view does expose it, so
    resolve the absolute indexes once and reuse them for every batch.  This
    keeps generated ``__UNNAMED__`` columns out without guessing from names.
    """

    metadata = reader.load_sheet(
        sheet,
        dtypes="string",
        n_rows=1,
        skip_whitespace_tail_rows=True,
        whitespace_as_null=True,
    )
    return [
        int(column.absolute_index)
        for column in metadata.available_columns()
        if str(getattr(column, "column_name_from", "looked_up")) != "generated"
    ]


class FastexcelSheet:
    """Read a worksheet with one controlled reader and one named-column projection."""

    def __init__(self, path: Path, sheet: int | str = 0):
        project_root = Path(__file__).resolve().parent
        fastexcel = load_fastexcel(project_root)
        load_pyarrow(project_root)
        self._reader = fastexcel.read_excel(path)
        self._sheet = sheet
        self._column_indexes = _fastexcel_named_column_indexes(self._reader, sheet)

    def close(self) -> None:
        # The fastexcel reader has no close method of its own.
        self._reader = None

    def _read_batch(self, offset: int, row_count: int):
        return self._reader.load_sheet(
            self._sheet,
            dtypes="string",
            skip_rows=offset or None,
            n_rows=row_count,
            use_columns=self._column_indexes,
            skip_whitespace_tail_rows=True,
            whitespace_as_null=True,
        ).to_arrow()

    def read_header(self) -> list[str] | None:
        if not self._column_indexes:
            return None
        batch = self._read_batch(0, 1)
        return make_unique_headers(str(field.name) for field in batch.schema)

    def iter_batches(self):
        if not self._column_indexes:
            return
        rows_per_batch = 65_536
        offset = 0
        while True:
            batch = self._read_batch(offset, rows_per_batch)
            yield offset, batch
            batch_count = int(getattr(batch, "num_rows", 0))
            if batch_count < rows_per_batch:
                return
            offset += batch_count


def _bounded_decode_sample(path: Path, encoding: str) -> str | None:
    """Decode only a bounded prefix for encoding selection.

    Full-file strictness belongs to the one parser/transcode pass that stages
    the upload.  Keeping detection bounded avoids scanning a large CSV twice.
    ``final=False`` deliberately permits a prefix ending inside a multibyte
    character; the staging parser still rejects any malformed complete file.
    """

    try:
        with Path(path).open("rb") as handle:
            sample = handle.read(_ENCODING_SAMPLE_BYTE_LIMIT)
        decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
        return decoder.decode(sample, final=False)
    except (LookupError, UnicodeError):
        return None


def _decoded_text_score(text: str) -> int:
    """Break the GB18030/Big5 overlap using bounded text plausibility.

    Every valid Big5 byte pair is also structurally valid GB18030, so strict
    decoding alone cannot distinguish them.  The score only resolves that
    overlap; ties deliberately retain the long-standing GB18030 preference.
    """

    score = 0
    for character in text:
        category = unicodedata.category(character)
        codepoint = ord(character)
        if category in {"Cn", "Co", "Cs"} or (category == "Cc" and character not in "\r\n\t"):
            score -= 50
        elif 0x3040 <= codepoint <= 0x30FF or 0xAC00 <= codepoint <= 0xD7AF:
            score -= 8
        elif character in _COMMON_CHINESE_CHARACTERS:
            score += 4
        elif character.isprintable() and not (0x3400 <= codepoint <= 0x9FFF):
            score += 1
    return score


def detect_csv_encoding(path: Path) -> str:
    source = Path(path)
    with source.open("rb") as handle:
        prefix = handle.read(4)
    if prefix.startswith(b"\xef\xbb\xbf"):
        if _bounded_decode_sample(source, "utf-8-sig") is not None:
            return "utf-8-sig"
        raise UnicodeError("CSV 的 UTF-8 BOM 与文件前缀编码不一致")
    if prefix.startswith((b"\xff\xfe", b"\xfe\xff")):
        if _bounded_decode_sample(source, "utf-16") is not None:
            return "utf-16"
        raise UnicodeError("CSV 的 UTF-16 BOM 与文件前缀编码不一致")

    if _bounded_decode_sample(source, "utf-8-sig") is not None:
        return "utf-8-sig"

    candidates = {
        encoding: sample
        for encoding in ("gb18030", "big5")
        if (sample := _bounded_decode_sample(source, encoding)) is not None
    }
    if not candidates:
        raise UnicodeError("CSV 不是受支持的 UTF-8、UTF-16、GB18030 或 Big5 严格编码")
    if len(candidates) == 1:
        return next(iter(candidates))
    return max(candidates, key=lambda encoding: (_decoded_text_score(candidates[encoding]), encoding == "gb18030"))


def read_csv_header(path: Path, encoding: str | None = None) -> list[str]:
    encoding = encoding or detect_csv_encoding(path)
    with path.open("r", encoding=encoding, newline="") as handle:
        reader = csv.reader(handle)
        return make_unique_headers(next(reader))


@contextmanager
def open_csv_table(path: Path, encoding: str | None = None):
    """Open one strict CSV parser and expose its normalized header and rows."""

    selected_encoding = encoding or detect_csv_encoding(path)
    with Path(path).open("r", encoding=selected_encoding, errors="strict", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        try:
            raw_header = next(reader)
        except StopIteration as error:
            raise ValueError("CSV 文件缺少表头") from error
        header = make_unique_headers(raw_header)
        expected = len(header)

        def rows():
            for values in reader:
                source_row = int(reader.line_num)
                if not values:
                    continue
                if len(values) != expected:
                    raise TabularRowShapeError(source_row, expected, len(values))
                yield source_row, {
                    column: clean_cell(values[index])
                    for index, column in enumerate(header)
                }

        yield header, rows()


def iter_csv_rows(path: Path, encoding: str | None = None):
    with open_csv_table(path, encoding=encoding) as (_, rows):
        yield from rows
