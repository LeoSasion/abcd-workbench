from __future__ import annotations

import re
import tempfile
from email.parser import BytesParser
from email.policy import default
from pathlib import Path
from typing import Any, BinaryIO, Callable


CHUNK_SIZE = 1024 * 1024
MAX_FIELD_BYTES = 1024 * 1024
MAX_HEADER_BYTES = 64 * 1024
MAX_PARTS = 32


class MultipartStreamError(ValueError):
    pass


def _boundary_from_content_type(content_type: str) -> bytes:
    match = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', str(content_type or ""), flags=re.IGNORECASE)
    value = (match.group(1) or match.group(2)).strip() if match else ""
    if not value or len(value) > 200:
        raise MultipartStreamError("上传请求缺少有效的 multipart boundary")
    try:
        return value.encode("ascii")
    except UnicodeEncodeError as error:
        raise MultipartStreamError("multipart boundary 必须使用 ASCII 字符") from error


def _find_sequence(handle: BinaryIO, pattern: bytes, start: int) -> int:
    handle.seek(start)
    overlap = b""
    absolute = start
    while True:
        chunk = handle.read(CHUNK_SIZE)
        if not chunk:
            return -1
        data = overlap + chunk
        index = data.find(pattern)
        if index >= 0:
            return absolute - len(overlap) + index
        overlap = data[-(len(pattern) - 1):] if len(pattern) > 1 else b""
        absolute += len(chunk)


def _copy_range(source: BinaryIO, target: BinaryIO, start: int, size: int) -> None:
    source.seek(start)
    remaining = size
    while remaining:
        chunk = source.read(min(CHUNK_SIZE, remaining))
        if not chunk:
            raise MultipartStreamError("上传文件内容不完整")
        target.write(chunk)
        remaining -= len(chunk)


def cleanup_uploaded_files(files: dict[str, dict[str, Any]]) -> None:
    for item in files.values():
        path = Path(str(item.get("path") or ""))
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass


def parse_multipart_stream(
    stream: BinaryIO,
    content_type: str,
    content_length: int,
    *,
    max_body_bytes: int,
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    if content_length <= 0:
        raise MultipartStreamError("上传请求为空")
    if content_length > max(1, int(max_body_bytes)):
        raise MultipartStreamError(f"上传文件超过限制：最多 {max_body_bytes // 1024 // 1024} MB")

    boundary = _boundary_from_content_type(content_type)
    delimiter = b"--" + boundary
    separator = b"\r\n" + delimiter
    raw_path: Path | None = None
    files: dict[str, dict[str, Any]] = {}
    fields: dict[str, str] = {}
    try:
        with tempfile.NamedTemporaryFile(prefix="abcd-multipart-", suffix=".bin", delete=False) as raw:
            raw_path = Path(raw.name)
            remaining = content_length
            received = 0
            while remaining:
                chunk = stream.read(min(CHUNK_SIZE, remaining))
                if not chunk:
                    raise MultipartStreamError("上传连接提前结束")
                raw.write(chunk)
                received += len(chunk)
                remaining -= len(chunk)
                if on_progress:
                    on_progress(received, content_length)

        with raw_path.open("rb") as raw:
            if raw.readline().rstrip(b"\r\n") != delimiter:
                raise MultipartStreamError("multipart 请求起始边界无效")
            completed = False
            part_count = 0
            while not completed:
                part_count += 1
                if part_count > MAX_PARTS:
                    raise MultipartStreamError(f"multipart 项目过多，最多支持 {MAX_PARTS} 项")
                header_lines: list[bytes] = []
                header_size = 0
                while True:
                    line = raw.readline()
                    if not line:
                        raise MultipartStreamError("multipart 请求头不完整")
                    if line in {b"\r\n", b"\n"}:
                        break
                    header_size += len(line)
                    if header_size > MAX_HEADER_BYTES:
                        raise MultipartStreamError("multipart 单项请求头过大")
                    header_lines.append(line)
                message = BytesParser(policy=default).parsebytes(b"".join(header_lines) + b"\r\n")
                name = str(message.get_param("name", header="content-disposition") or "").strip()
                if not name:
                    raise MultipartStreamError("multipart 单项缺少 name")

                body_start = raw.tell()
                body_end = _find_sequence(raw, separator, body_start)
                if body_end < 0:
                    raise MultipartStreamError("multipart 请求缺少结束边界")
                size = body_end - body_start
                raw.seek(body_end + len(separator))
                marker = raw.read(2)
                if marker == b"--":
                    completed = True
                elif marker != b"\r\n":
                    raise MultipartStreamError("multipart 分隔边界无效")
                next_position = raw.tell()

                filename = message.get_filename()
                if filename:
                    safe_name = Path(str(filename)).name
                    suffix = Path(safe_name).suffix[:16]
                    with tempfile.NamedTemporaryFile(prefix="abcd-upload-", suffix=suffix, delete=False) as target:
                        target_path = Path(target.name)
                        _copy_range(raw, target, body_start, size)
                    files[name] = {"filename": safe_name, "path": str(target_path), "size": size}
                else:
                    if size > MAX_FIELD_BYTES:
                        raise MultipartStreamError(f"上传字段 {name} 过大")
                    raw.seek(body_start)
                    payload = raw.read(size)
                    charset = message.get_content_charset() or "utf-8"
                    fields[name] = payload.decode(charset, errors="replace")
                raw.seek(next_position)
        return fields, files
    except Exception:
        cleanup_uploaded_files(files)
        raise
    finally:
        if raw_path and raw_path.is_file():
            try:
                raw_path.unlink()
            except OSError:
                pass
