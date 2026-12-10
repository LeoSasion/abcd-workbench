"""Identify the local ABCD Web service for workspace lifecycle callers."""

import json
import re
import socket
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from workspace_paths import abcd_project_root_digest


ABCD_WEB_SERVICE_CURRENT_REPOSITORY = "current-repository"
ABCD_WEB_SERVICE_FOREIGN_REPOSITORY = "foreign-repository"
ABCD_WEB_SERVICE_CONNECTION_REFUSED = "connection-refused"
ABCD_WEB_SERVICE_INDETERMINATE = "indeterminate"
_LOOPBACK_HOST = "127.0.0.1"
_DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent


def _loopback_port_exclusively_available(port: int) -> bool:
    candidate = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            candidate.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        candidate.bind((_LOOPBACK_HOST, port))
        return True
    except OSError:
        return False
    finally:
        candidate.close()


def probe_abcd_web_service(
    project_root: Path = _DEFAULT_PROJECT_ROOT,
    *,
    timeout_seconds: float = 0.5,
    port: int = 8765,
) -> tuple[str, str]:
    connection: HTTPConnection | None = None
    try:
        connection = HTTPConnection(_LOOPBACK_HOST, port, timeout=timeout_seconds)
        connection.request(
            "GET",
            "/api/user-workspaces",
            headers={"Accept": "application/json", "Connection": "close"},
        )
        response = connection.getresponse()
        body = response.read(1024 * 1024 + 1)
        if response.status != 200:
            return ABCD_WEB_SERVICE_INDETERMINATE, f"{port} 返回 HTTP {response.status}"
        if len(body) > 1024 * 1024:
            return ABCD_WEB_SERVICE_INDETERMINATE, f"{port} 响应体超过 1 MiB 限制"

        service_identity = str(response.getheader("X-ABCD-Service") or "").strip()
        root_digest = str(response.getheader("X-ABCD-Project-Root-Digest") or "").strip()
        if service_identity != "ABCD":
            return ABCD_WEB_SERVICE_INDETERMINATE, f"{port} 缺少可信的 ABCD 服务身份"
        if re.fullmatch(r"sha256:[0-9a-f]{64}", root_digest) is None:
            return ABCD_WEB_SERVICE_INDETERMINATE, f"{port} 缺少可信的项目根目录摘要"

        payload = json.loads(body.decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("userWorkspaces"), list):
            return ABCD_WEB_SERVICE_INDETERMINATE, f"{port} 工作区探针响应不符合协议"
        if root_digest == abcd_project_root_digest(project_root):
            return ABCD_WEB_SERVICE_CURRENT_REPOSITORY, "检测到本仓库的 ABCD Web 服务"
        return ABCD_WEB_SERVICE_FOREIGN_REPOSITORY, "检测到其他仓库的可信 ABCD Web 服务"
    except ConnectionRefusedError:
        return ABCD_WEB_SERVICE_CONNECTION_REFUSED, f"{port} 明确拒绝连接"
    except TimeoutError:
        # Windows can time out for a closed loopback port. Test exclusive binding
        # before treating the port as vacant.
        if _loopback_port_exclusively_available(port):
            return ABCD_WEB_SERVICE_CONNECTION_REFUSED, f"{port} 探测超时，但端口可被独占绑定，确认无监听服务"
        return ABCD_WEB_SERVICE_INDETERMINATE, f"{port} 工作区探针超时"
    except HTTPException as error:
        return ABCD_WEB_SERVICE_INDETERMINATE, f"{port} HTTP 协议异常：{type(error).__name__}"
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, AttributeError) as error:
        return ABCD_WEB_SERVICE_INDETERMINATE, f"{port} 响应解析异常：{type(error).__name__}"
    except OSError as error:
        return ABCD_WEB_SERVICE_INDETERMINATE, f"{port} 连接状态无法确认：{type(error).__name__}"
    finally:
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass
