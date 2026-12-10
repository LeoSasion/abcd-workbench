from __future__ import annotations

import importlib
import importlib.util
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from types import ModuleType
from typing import Any


RUNTIME_DEPENDENCIES = {
    "duckdb": "1.5.4",
    "fastexcel": "0.20.2",
    "pyarrow": "25.0.0",
}
RUNTIME_REQUIREMENTS_PATH = Path(__file__).resolve().parent / "requirements" / "runtime.txt"
PROJECT_VENDOR_RELATIVE_PATH = Path(".vendor") / "python"
_BUNDLED_RUNTIME_RELATIVE_PATH = (
    Path(".cache")
    / "codex-runtimes"
    / "codex-primary-runtime"
    / "dependencies"
    / "python"
)


class RuntimeDependencyError(RuntimeError):
    code = "RUNTIME_DEPENDENCY_UNAVAILABLE"

    def __init__(self, message: str, *, dependency: str = "", details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.dependency = dependency
        self.details = dict(details or {})


@dataclass(frozen=True)
class RuntimeDependencyCapability:
    dependency: str
    required_version: str
    available: bool
    version: str = ""
    origin: str = ""
    controlled: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_resolve(path: Path) -> Path:
    try:
        return path.resolve(strict=False)
    except OSError:
        return path.absolute()


def _is_relative_to(path: Path, root: Path) -> bool:
    resolved_path = _safe_resolve(path)
    resolved_root = _safe_resolve(root)
    return resolved_path == resolved_root or resolved_root in resolved_path.parents


def controlled_runtime_roots(project_root: Path | None = None) -> tuple[Path, ...]:
    project = _safe_resolve(project_root or Path(__file__).resolve().parent)
    project_vendor = _safe_resolve(project / PROJECT_VENDOR_RELATIVE_PATH)
    if not _is_relative_to(project_vendor, project):
        raise RuntimeDependencyError(
            "项目 .vendor/python 解析到当前 ABCD 仓库之外",
            details={"projectRoot": str(project), "vendorRoot": str(project_vendor)},
        )
    roots: list[Path] = [project_vendor]
    explicit_vendor = str(os.environ.get("ABCD_PYTHON_VENDOR") or "").strip()
    if explicit_vendor:
        explicit_path = _safe_resolve(Path(explicit_vendor))
        if not _is_relative_to(explicit_path, project):
            raise RuntimeDependencyError(
                "ABCD_PYTHON_VENDOR 必须位于当前 ABCD 仓库内",
                details={"projectRoot": str(project), "vendorRoot": str(explicit_path)},
            )
        roots.insert(0, explicit_path)
    home = Path.home()
    bundled_root = _safe_resolve(home / _BUNDLED_RUNTIME_RELATIVE_PATH)
    executable = _safe_resolve(Path(sys.executable))
    if _is_relative_to(executable, bundled_root):
        roots.append(bundled_root)
    unique: list[Path] = []
    for root in roots:
        resolved = _safe_resolve(root)
        if resolved not in unique:
            unique.append(resolved)
    return tuple(unique)


def _install_project_vendor_on_sys_path(project_root: Path | None = None) -> None:
    project = _safe_resolve(project_root or Path(__file__).resolve().parent)
    # Insert lowest-priority roots first because every accepted root is placed at
    # sys.path[0].  The public order is explicit vendor -> project vendor ->
    # bundled runtime and must remain the effective import order.
    for root in reversed(controlled_runtime_roots(project_root)):
        if not _is_relative_to(root, project) or not root.is_dir():
            continue
        value = str(root)
        if value not in sys.path:
            sys.path.insert(0, value)


def _module_origin(module_or_spec: ModuleType | Any) -> Path | None:
    raw = getattr(module_or_spec, "__file__", None) or getattr(module_or_spec, "origin", None)
    if not raw or raw in {"built-in", "frozen"}:
        return None
    return _safe_resolve(Path(str(raw)))


def _controlled_origin(origin: Path | None, project_root: Path | None = None) -> bool:
    return origin is not None and any(
        _is_relative_to(origin, root)
        for root in controlled_runtime_roots(project_root)
    )


def probe_runtime_dependency(name: str, project_root: Path | None = None) -> RuntimeDependencyCapability:
    required_version = RUNTIME_DEPENDENCIES.get(name)
    if required_version is None:
        raise ValueError(f"未知运行依赖：{name}")
    _install_project_vendor_on_sys_path(project_root)
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, AttributeError, ValueError) as error:
        return RuntimeDependencyCapability(name, required_version, False, reason=str(error))
    if spec is None:
        return RuntimeDependencyCapability(name, required_version, False, reason="未安装")
    origin = _module_origin(spec)
    origin_text = str(origin or "")
    controlled = _controlled_origin(origin, project_root)
    if not controlled:
        return RuntimeDependencyCapability(
            name,
            required_version,
            False,
            origin=origin_text,
            controlled=False,
            reason="依赖来自未受控的全局 Python 路径",
        )
    try:
        module = importlib.import_module(name)
    except Exception as error:  # noqa: BLE001 - capability probe must return a closed result
        return RuntimeDependencyCapability(
            name,
            required_version,
            False,
            origin=origin_text,
            controlled=True,
            reason=f"加载失败：{error}",
        )
    loaded_origin = _module_origin(module)
    if not _controlled_origin(loaded_origin, project_root):
        return RuntimeDependencyCapability(
            name,
            required_version,
            False,
            origin=str(loaded_origin or ""),
            controlled=False,
            reason="已加载模块来自未受控路径",
        )
    version = str(getattr(module, "__version__", "") or "")
    if version != required_version:
        return RuntimeDependencyCapability(
            name,
            required_version,
            False,
            version=version,
            origin=str(loaded_origin or ""),
            controlled=True,
            reason=f"版本不匹配，要求 {required_version}，实际 {version or '未知'}",
        )
    return RuntimeDependencyCapability(
        name,
        required_version,
        True,
        version=version,
        origin=str(loaded_origin or ""),
        controlled=True,
    )


def probe_runtime_dependencies(project_root: Path | None = None) -> dict[str, Any]:
    capabilities = {
        name: probe_runtime_dependency(name, project_root).to_dict()
        for name in RUNTIME_DEPENDENCIES
    }
    return {
        "ok": all(item["available"] for item in capabilities.values()),
        "requirementsPath": str(RUNTIME_REQUIREMENTS_PATH),
        "dependencies": capabilities,
    }


def load_runtime_dependency(name: str, project_root: Path | None = None) -> ModuleType:
    capability = probe_runtime_dependency(name, project_root)
    if not capability.available:
        raise RuntimeDependencyError(
            f"受控运行依赖 {name} 不可用：{capability.reason}",
            dependency=name,
            details=capability.to_dict(),
        )
    module = sys.modules.get(name) or importlib.import_module(name)
    if not _controlled_origin(_module_origin(module), project_root):
        raise RuntimeDependencyError(
            f"拒绝使用未受控路径中的 {name}",
            dependency=name,
            details=capability.to_dict(),
        )
    return module


def load_duckdb(project_root: Path | None = None) -> ModuleType:
    return load_runtime_dependency("duckdb", project_root)


def load_fastexcel(project_root: Path | None = None) -> ModuleType:
    return load_runtime_dependency("fastexcel", project_root)


def load_pyarrow(project_root: Path | None = None) -> ModuleType:
    return load_runtime_dependency("pyarrow", project_root)


if __name__ == "__main__":
    result = probe_runtime_dependencies(Path(__file__).resolve().parent)
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["ok"] else 1)
