"""本机 HTTP 传输、来源校验与请求体解析。业务路由和工作区响应头由子类提供。"""

import argparse
import json
import os
import socket
import threading
import time
from abc import ABC, abstractmethod
from contextlib import suppress
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse


def bounded_environment_seconds(name: str, default: float) -> float:
    try:
        return max(1.0, float(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return max(1.0, float(default))


def bounded_environment_bytes(name: str, default: int) -> int:
    try:
        return max(1024 * 1024, int(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return max(1024 * 1024, int(default))


HTTP_REQUEST_TIMEOUT_SECONDS = bounded_environment_seconds("BI_HTTP_REQUEST_TIMEOUT_SECONDS", 30)
HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS = bounded_environment_seconds(
    "BI_HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS",
    HTTP_REQUEST_TIMEOUT_SECONDS,
)
MAX_JSON_BODY_BYTES = bounded_environment_bytes("BI_MAX_JSON_BODY_BYTES", 8 * 1024 * 1024)
MAX_UPLOAD_BODY_BYTES = bounded_environment_bytes("BI_MAX_UPLOAD_BODY_BYTES", 512 * 1024 * 1024)
_JSON_BODY_UNSET = object()


class RequestBodyError(ValueError):
    def __init__(self, message: str, code: str, *, status: int):
        super().__init__(message)
        self.code = code
        self.status = status


class DashboardHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = True
    max_request_threads = 128
    max_overload_closing_connections = 32
    max_overload_drain_bytes = 64 * 1024
    overload_close_timeout_seconds = 1.0

    def __init__(self, server_address, RequestHandlerClass, bind_and_activate=True):
        host, port = server_address
        self._request_slots = threading.BoundedSemaphore(self.max_request_threads)
        self._overload_closes: dict[socket.socket, tuple[float, int]] = {}
        super().__init__(
            (validated_local_bind_host(host), port),
            RequestHandlerClass,
            bind_and_activate=bind_and_activate,
        )

    def process_request(self, request, client_address):
        if not self._request_slots.acquire(blocking=False):
            self._reject_overloaded_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()

    def _reject_overloaded_request(self, request: socket.socket) -> None:
        try:
            request.settimeout(0.1)
            request.sendall(
                b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n"
                b"Retry-After: 1\r\nConnection: close\r\n\r\n"
            )
            request.shutdown(socket.SHUT_WR)
            if len(self._overload_closes) < self.max_overload_closing_connections:
                request.setblocking(False)
                self._overload_closes[request] = (
                    time.monotonic() + self.overload_close_timeout_seconds,
                    self.max_overload_drain_bytes,
                )
                return
        except OSError:
            pass
        self._close_overloaded_request(request)

    def _close_overloaded_request(self, request: socket.socket) -> None:
        self._overload_closes.pop(request, None)
        with suppress(OSError):
            self.close_request(request)

    def service_actions(self) -> None:
        super().service_actions()
        if not self._overload_closes:
            return
        # Keep rejected sockets out of request threads and let the accept loop
        # perform a bounded, nonblocking receive after closing the write side.
        now = time.monotonic()
        for request, (deadline, remaining) in tuple(self._overload_closes.items()):
            if now < deadline:
                try:
                    received = len(request.recv(remaining))
                except BlockingIOError:
                    continue
                except OSError:
                    pass
                else:
                    if 0 < received < remaining:
                        self._overload_closes[request] = (deadline, remaining - received)
                        continue
            self._close_overloaded_request(request)

    def server_close(self) -> None:
        for request in tuple(self._overload_closes):
            self._close_overloaded_request(request)
        super().server_close()

    def get_request(self):
        request, client_address = super().get_request()
        request.settimeout(HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS)
        return request, client_address


LOCAL_BIND_HOSTS = frozenset({"127.0.0.1", "localhost"})
LOCAL_REQUEST_HOSTS = frozenset({*LOCAL_BIND_HOSTS, "::1"})


def validated_local_bind_host(value: str) -> str:
    host = str(value or "").strip().lower()
    if host not in LOCAL_BIND_HOSTS:
        raise argparse.ArgumentTypeError("ABCD 只支持 127.0.0.1/localhost 本机监听")
    return host


def _local_authority(value: str, *, default_port: int, origin: bool) -> tuple[str, int] | None:
    raw = str(value or "").strip()
    try:
        parsed = urlparse(raw if origin else f"//{raw}")
        host = str(parsed.hostname or "").lower()
        if (
            (origin and parsed.scheme.lower() != "http")
            or parsed.username is not None
            or parsed.password is not None
            or host not in LOCAL_REQUEST_HOSTS
            or (parsed.path and not (origin and parsed.path == "/"))
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            return None
        return host, int(parsed.port or default_port)
    except (TypeError, ValueError):
        return None


def finish_early_http_reply(connection: socket.socket, deadline: float) -> None:
    # Windows may reset a connection closed with unread bytes before the client
    # sees the response. Send EOF first, then discard a bounded prefix only.
    try:
        connection.shutdown(socket.SHUT_WR)
        remaining = 64 * 1024
        while remaining and (wait := deadline - time.monotonic()) > 0:
            connection.settimeout(wait)
            chunk = connection.recv(min(8192, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
    except OSError:
        pass


class LocalRequestHandler(SimpleHTTPRequestHandler, ABC):
    protocol_version = "HTTP/1.1"

    @abstractmethod
    def send_json(self, payload: Any, status: int = 200) -> None:
        """使用应用自己的响应头和序列化规则发送 JSON。"""

    def upload_media_types(self, route: str) -> frozenset[str] | None:
        """默认只接受 JSON。上传路由由应用声明允许的媒体类型。"""
        return None

    def handle_one_request(self) -> None:
        self._json_body_cache = _JSON_BODY_UNSET
        self._request_body_error_sent = False
        self._unread_body = False
        self._request_content_length = 0
        self._request_media_type = ""
        super().handle_one_request()
        if self._unread_body:
            finish_early_http_reply(self.connection, time.monotonic() + 0.1)

    def reject_request(self, message: str, code: str, *, status: int) -> bool:
        self.close_connection_with_unread_body()
        self.send_json({"error": message, "code": code}, status=status)
        return False

    def validate_local_request_boundary(self) -> bool:
        host_headers = self.headers.get_all("Host") or []
        if len(host_headers) != 1:
            return self.reject_request(
                "请求必须包含唯一的 localhost Host",
                "LOCAL_SERVICE_HOST_REQUIRED",
                status=403,
            )
        host_header = str(host_headers[0] or "").strip()
        host_authority = _local_authority(
            host_header,
            origin=False,
            default_port=int(getattr(self.server, "server_port", 80)),
        )
        if host_authority is None:
            return self.reject_request(
                "ABCD 本地服务只接受 localhost 请求",
                "LOCAL_SERVICE_HOST_REQUIRED",
                status=403,
            )
        fetch_site = str(self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site in {"cross-site", "same-site"}:
            return self.reject_request(
                "已拒绝非同源浏览器请求",
                "CROSS_ORIGIN_REQUEST_REJECTED",
                status=403,
            )
        origin_headers = self.headers.get_all("Origin") or []
        if len(origin_headers) > 1:
            return self.reject_request(
                "请求只能包含一个 Origin",
                "CROSS_ORIGIN_REQUEST_REJECTED",
                status=403,
            )
        origin_header = str(origin_headers[0] if origin_headers else "").strip()
        if not origin_header:
            return True
        origin_authority = _local_authority(origin_header, default_port=80, origin=True)
        if origin_authority != host_authority:
            return self.reject_request(
                "请求 Origin 与本地服务地址不一致",
                "CROSS_ORIGIN_REQUEST_REJECTED",
                status=403,
            )
        return True

    def validate_post_body_headers(self) -> bool:
        if any(str(value or "").strip() for value in self.headers.get_all("Transfer-Encoding") or []):
            return self.reject_request(
                "本地服务不接受分块请求体",
                "REQUEST_BODY_TRANSFER_ENCODING_UNSUPPORTED",
                status=400,
            )
        length_headers = self.headers.get_all("Content-Length") or []
        if len(length_headers) > 1:
            return self.reject_request("Content-Length 不能重复", "REQUEST_BODY_LENGTH_INVALID", status=400)
        raw_length = str(length_headers[0] if length_headers else "0").strip()
        try:
            content_length = int(raw_length)
        except (TypeError, ValueError):
            return self.reject_request("Content-Length 格式错误", "REQUEST_BODY_LENGTH_INVALID", status=400)
        if content_length < 0:
            return self.reject_request("Content-Length 不能为负数", "REQUEST_BODY_LENGTH_INVALID", status=400)
        self._request_content_length = content_length
        self._request_media_type = ""
        if content_length == 0:
            return True
        content_type_headers = self.headers.get_all("Content-Type") or []
        if len(content_type_headers) != 1:
            return self.reject_request(
                "带请求体的 POST 必须包含唯一的 Content-Type",
                "REQUEST_CONTENT_TYPE_UNSUPPORTED",
                status=415,
            )
        media_type = str(content_type_headers[0] or "").split(";", 1)[0].strip().lower()
        upload_media_types = self.upload_media_types(urlparse(self.path).path)
        allowed_media_types = upload_media_types or frozenset({"application/json"})
        if media_type not in allowed_media_types:
            return self.reject_request(
                "请求体类型与当前接口不匹配",
                "REQUEST_CONTENT_TYPE_UNSUPPORTED",
                status=415,
            )
        self._request_media_type = media_type
        if upload_media_types is None and content_length > MAX_JSON_BODY_BYTES:
            return self.reject_request(
                f"JSON 请求体不能超过 {MAX_JSON_BODY_BYTES} 字节",
                "REQUEST_JSON_BODY_TOO_LARGE",
                status=413,
            )
        if upload_media_types is not None and content_length > MAX_UPLOAD_BODY_BYTES:
            return self.reject_request(
                f"上传请求体不能超过 {MAX_UPLOAD_BODY_BYTES} 字节",
                "REQUEST_UPLOAD_BODY_TOO_LARGE",
                status=413,
            )
        return True

    def send_request_body_error(self, error: Exception) -> bool:
        body_error = error
        if isinstance(error, TimeoutError):
            body_error = RequestBodyError(
                "读取请求体超时",
                "REQUEST_BODY_TIMEOUT",
                status=408,
            )
        if not isinstance(body_error, RequestBodyError):
            return False
        if not getattr(self, "_request_body_error_sent", False):
            self._request_body_error_sent = True
            self.close_connection = True
            self._unread_body = True
            self.send_json(
                {"error": str(body_error), "code": body_error.code},
                status=body_error.status,
            )
        return True

    def _read_json_request_body(self, length: int) -> Any:
        try:
            body_bytes = self.rfile.read(length) if length else b"{}"
        except TimeoutError as error:
            raise RequestBodyError("读取 JSON 请求体超时", "REQUEST_BODY_TIMEOUT", status=408) from error
        if length and len(body_bytes) != length:
            raise RequestBodyError("JSON 请求体不完整", "REQUEST_BODY_INCOMPLETE", status=400)
        try:
            body = body_bytes.decode("utf-8")
        except UnicodeDecodeError as error:
            raise RequestBodyError("JSON 请求体必须使用 UTF-8", "REQUEST_JSON_ENCODING_INVALID", status=400) from error
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as error:
            raise RequestBodyError("JSON 格式错误", "REQUEST_JSON_INVALID", status=400) from error
        if not isinstance(payload, dict):
            raise RequestBodyError(
                "JSON 请求体顶层必须是对象",
                "REQUEST_JSON_OBJECT_REQUIRED",
                status=400,
            )
        return payload

    def prepare_post_body(self) -> bool:
        if not self.validate_post_body_headers():
            return False
        length = int(getattr(self, "_request_content_length", 0) or 0)
        media_type = str(getattr(self, "_request_media_type", "") or "")
        if length == 0:
            self._json_body_cache = {}
            return True
        if media_type != "application/json":
            return True
        try:
            self._json_body_cache = self._read_json_request_body(length)
            return True
        except RequestBodyError as error:
            self.send_request_body_error(error)
            return False

    def close_connection_with_unread_body(self) -> None:
        """Prevent an authentication rejection body from becoming the next request line."""

        if str(getattr(self, "command", "")).upper() in {"POST", "PUT", "PATCH"}:
            self.close_connection = True
            self._unread_body = True

    def read_json_body(self) -> dict:
        cached = getattr(self, "_json_body_cache", _JSON_BODY_UNSET)
        if cached is not _JSON_BODY_UNSET:
            return cached
        length = int(self.headers.get("Content-Length", "0"))
        return self._read_json_request_body(length)
