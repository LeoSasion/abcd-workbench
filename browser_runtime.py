"""Local browser dependencies shared by the automation entry points."""
import os
from pathlib import Path


CODEX_NODE_RUNTIME_PATH = Path.home() / ".cache" / "codex-runtimes" / "codex-primary-runtime" / "dependencies" / "node"
NODE_EXE_CANDIDATES = [
    Path(r"C:\Program Files\nodejs\node.exe"),
    CODEX_NODE_RUNTIME_PATH / "bin" / "node.exe",
]
NODE_EXE = Path(os.environ["CODEX_NODE_EXE"]) if os.environ.get("CODEX_NODE_EXE") else next(
    (candidate for candidate in NODE_EXE_CANDIDATES if candidate.exists()),
    NODE_EXE_CANDIDATES[-1],
)
PLAYWRIGHT_PACKAGE_CANDIDATES = [
    CODEX_NODE_RUNTIME_PATH / "node_modules" / ".pnpm" / "playwright@1.61.1" / "node_modules" / "playwright",
    CODEX_NODE_RUNTIME_PATH / "node_modules" / "playwright",
    CODEX_NODE_RUNTIME_PATH / "node_modules" / ".pnpm" / "playwright@1.60.0" / "node_modules" / "playwright",
]
PLAYWRIGHT_PACKAGE = Path(os.environ["CODEX_PLAYWRIGHT_PACKAGE"]) if os.environ.get("CODEX_PLAYWRIGHT_PACKAGE") else next(
    (candidate for candidate in PLAYWRIGHT_PACKAGE_CANDIDATES if candidate.exists()),
    PLAYWRIGHT_PACKAGE_CANDIDATES[-1],
)
CHROME_EXE_CANDIDATES = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
]


def find_chrome_executable() -> Path:
    for candidate in CHROME_EXE_CANDIDATES:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("未找到 Chrome 或 Edge 浏览器")
