"""Workspace-bound local Douyin bridge. Callers own authorization and transactions."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib import error as urllib_error
from urllib import request as urllib_request

from bi_metadata import ensure_local_secret_table, read_local_secret_row, upsert_local_secret_row
from browser_runtime import NODE_EXE, PLAYWRIGHT_PACKAGE, find_chrome_executable
from stored_json import decode_json_object_or_empty


ROOT = Path(__file__).resolve().parent
DOUYIN_AUTH_KEY = "douyin_auth"
DOUYIN_BRIDGE_PORT = 18765
DOUYIN_BRIDGE_PROCESS: subprocess.Popen | None = None
DOUYIN_BRIDGE_PROCESS_SCOPE: str | None = None
DOUYIN_BRIDGE_LOCK = threading.RLock()
DOUYIN_BRIDGE_TOKENS: dict[str, str] = {}


def normalize_cookie_header(value: str) -> str:
    text = (value or "").replace("\r", "\n")
    lines = []
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.lower().startswith(("cookie:", "set-cookie:")):
            line = line.split(":", 1)[1].strip() if ":" in line else ""
        if line:
            lines.append(line)
    cookie = "; ".join(lines)
    cookie = re.sub(r"\s*;\s*", "; ", cookie).strip(" ;")
    return cookie[:20000]


def load_douyin_auth(connection: sqlite3.Connection) -> dict:
    row = read_local_secret_row(connection, DOUYIN_AUTH_KEY)
    if not row:
        return {"enabled": False, "cookie": "", "updatedAt": "", "cookieLength": 0}
    payload = decode_json_object_or_empty(row["凭据JSON"])
    cookie = normalize_cookie_header(str(payload.get("cookie") or ""))
    return {
        "enabled": bool(cookie),
        "cookie": cookie,
        "updatedAt": row["更新时间"],
        "cookieLength": len(cookie),
    }


def public_douyin_auth_status(auth: dict) -> dict:
    return {
        "enabled": bool(auth.get("enabled")),
        "updatedAt": str(auth.get("updatedAt") or ""),
        "cookieLength": int(auth.get("cookieLength") or 0),
    }


def save_douyin_cookie(connection: sqlite3.Connection, cookie: str) -> dict:
    cookie = normalize_cookie_header(cookie)
    if not cookie:
        return public_douyin_auth_status(load_douyin_auth(connection))
    timestamp = datetime.now().isoformat(timespec="seconds")
    ensure_local_secret_table(connection)
    upsert_local_secret_row(connection, DOUYIN_AUTH_KEY, json.dumps({"cookie": cookie}, ensure_ascii=False), timestamp, timestamp)
    return public_douyin_auth_status(load_douyin_auth(connection))


def douyin_bridge_scope_key(user_workspace_key: str, workspace_key: str) -> str:
    user_key = user_workspace_key.strip()
    sandbox_key = workspace_key.strip()
    if not user_key or not sandbox_key:
        raise ValueError("抖音桥接需要明确的用户工作区和沙盒")
    return hashlib.sha256(f"{user_key}\n{sandbox_key}".encode("utf-8")).hexdigest()


def require_douyin_bridge_scope(status: dict, expected_scope: str) -> str:
    actual = str(status.get("workspaceScope") or "")
    if not actual:
        raise PermissionError("检测到未绑定工作区的旧版抖音桥接，请先关闭后再重新启动")
    if actual != expected_scope:
        raise PermissionError("抖音桥接已绑定其他工作区；请先在原工作区关闭登录桥接")
    return actual


def douyin_bridge_profile_dir(scope_key: str) -> Path:
    return ROOT / "tmp" / "douyin-auth-profiles" / scope_key


def douyin_bridge_instance_token(scope_key: str) -> str:
    with DOUYIN_BRIDGE_LOCK:
        cached = DOUYIN_BRIDGE_TOKENS.get(scope_key)
        if cached:
            return cached
        token_path = douyin_bridge_profile_dir(scope_key) / ".bridge-token"
        try:
            token = token_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            token = ""
        if len(token) < 32:
            token = secrets.token_urlsafe(48)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(token, encoding="utf-8")
        DOUYIN_BRIDGE_TOKENS[scope_key] = token
        return token


def request_douyin_bridge(
    path_name: str,
    payload: dict | None = None,
    timeout: int = 8,
    *,
    scope_key: str,
) -> dict:
    url = f"http://127.0.0.1:{DOUYIN_BRIDGE_PORT}{path_name}"
    data = None
    headers = {"Accept": "application/json"}
    headers["X-ABCD-Workspace-Scope"] = scope_key
    headers["X-ABCD-Bridge-Token"] = douyin_bridge_instance_token(scope_key)
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib_request.Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    opener = urllib_request.build_opener(urllib_request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            text = response.read(6_000_000).decode(response.headers.get_content_charset() or "utf-8", errors="replace")
    except urllib_error.HTTPError as exc:
        text = exc.read(6_000_000).decode(exc.headers.get_content_charset() or "utf-8", errors="replace")
        try:
            loaded_error = json.loads(text)
        except json.JSONDecodeError:
            loaded_error = {}
        if isinstance(loaded_error, dict):
            message = str(loaded_error.get("error") or loaded_error.get("message") or f"HTTP {exc.code}")
            if exc.code in {403, 409}:
                raise PermissionError(message) from exc
            raise RuntimeError(message) from exc
        raise
    loaded = json.loads(text)
    status = loaded if isinstance(loaded, dict) else {}
    require_douyin_bridge_scope(status, scope_key)
    return status


def ensure_douyin_bridge_process(expected_scope: str) -> None:
    global DOUYIN_BRIDGE_PROCESS, DOUYIN_BRIDGE_PROCESS_SCOPE
    with DOUYIN_BRIDGE_LOCK:
        running_status: dict | None = None
        try:
            running_status = request_douyin_bridge("/status", timeout=2, scope_key=expected_scope)
        except PermissionError:
            raise
        except Exception:
            pass
        if running_status is not None:
            require_douyin_bridge_scope(running_status, expected_scope)
            DOUYIN_BRIDGE_PROCESS_SCOPE = expected_scope
            return

        if DOUYIN_BRIDGE_PROCESS and DOUYIN_BRIDGE_PROCESS.poll() is None:
            if DOUYIN_BRIDGE_PROCESS_SCOPE != expected_scope:
                raise PermissionError("抖音桥接已绑定其他工作区；请先在原工作区关闭登录桥接")
        else:
            DOUYIN_BRIDGE_PROCESS = None
            DOUYIN_BRIDGE_PROCESS_SCOPE = None
            if not NODE_EXE.exists():
                raise FileNotFoundError(f"未找到 Node.js：{NODE_EXE}")
            if not PLAYWRIGHT_PACKAGE.exists():
                raise FileNotFoundError(f"未找到 Playwright：{PLAYWRIGHT_PACKAGE}")
            chrome_exe = find_chrome_executable()
            script_path = ROOT / "scripts" / "douyin_auth_bridge.mjs"
            profile_dir = douyin_bridge_profile_dir(expected_scope)
            env = os.environ.copy()
            env.update({
                "DOUYIN_BRIDGE_PORT": str(DOUYIN_BRIDGE_PORT),
                "DOUYIN_BRIDGE_PROFILE": str(profile_dir),
                "DOUYIN_BRIDGE_WORKSPACE_SCOPE": expected_scope,
                "DOUYIN_BRIDGE_INSTANCE_TOKEN": douyin_bridge_instance_token(expected_scope),
                "CHROME_EXECUTABLE_PATH": str(chrome_exe),
                "PLAYWRIGHT_PACKAGE": str(PLAYWRIGHT_PACKAGE),
            })
            startupinfo = None
            creationflags = 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            DOUYIN_BRIDGE_PROCESS = subprocess.Popen(
                [str(NODE_EXE), str(script_path)],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                startupinfo=startupinfo,
                creationflags=creationflags,
            )
            DOUYIN_BRIDGE_PROCESS_SCOPE = expected_scope

        deadline = time.monotonic() + 8.0
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            if DOUYIN_BRIDGE_PROCESS and DOUYIN_BRIDGE_PROCESS.poll() is not None:
                break
            try:
                status = request_douyin_bridge("/status", timeout=2, scope_key=expected_scope)
                require_douyin_bridge_scope(status, expected_scope)
                return
            except PermissionError:
                raise
            except Exception as error:
                last_error = error
                time.sleep(0.15)
        raise RuntimeError(f"抖音桥接启动失败：{last_error or '进程未就绪'}")


def normalize_bridge_status(status: dict, auth_status: dict | None = None) -> dict:
    return {
        "running": bool(status.get("running")),
        "authenticated": bool(status.get("authenticated")),
        "qrDataUrl": str(status.get("qrDataUrl") or ""),
        "qrSource": str(status.get("qrSource") or ""),
        "qrElement": str(status.get("qrElement") or ""),
        "loginState": status.get("loginState") if isinstance(status.get("loginState"), dict) else {},
        "browserVisible": bool(status.get("browserVisible")),
        "url": str(status.get("url") or ""),
        "message": str(status.get("message") or ""),
        "updatedAt": str(status.get("updatedAt") or ""),
        "cookieLength": int(status.get("cookieLength") or 0),
        "douyinAuth": auth_status or {},
    }


def run_bridge_action(scope_key: str, path_name: str, payload: dict, *, timeout: int = 30) -> dict:
    ensure_douyin_bridge_process(scope_key)
    return request_douyin_bridge(path_name, payload, timeout=timeout, scope_key=scope_key)


def stop_douyin_bridge(expected_scope: str) -> dict:
    global DOUYIN_BRIDGE_PROCESS, DOUYIN_BRIDGE_PROCESS_SCOPE
    try:
        status = request_douyin_bridge("/shutdown", {}, timeout=8, scope_key=expected_scope)
    except Exception:
        status = {"running": False, "authenticated": False, "message": "桥接服务已停止或未启动"}
    finally:
        with DOUYIN_BRIDGE_LOCK:
            if DOUYIN_BRIDGE_PROCESS_SCOPE == expected_scope:
                if DOUYIN_BRIDGE_PROCESS and DOUYIN_BRIDGE_PROCESS.poll() is None:
                    try:
                        DOUYIN_BRIDGE_PROCESS.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        DOUYIN_BRIDGE_PROCESS.terminate()
                DOUYIN_BRIDGE_PROCESS = None
                DOUYIN_BRIDGE_PROCESS_SCOPE = None
    return status
