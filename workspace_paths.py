"""Physical locations shared by the workspace registry and its consumers."""

import hashlib
import re
from pathlib import Path


WORKSPACES_DIRECTORY_NAME = "workspaces"
WORKSPACE_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def abcd_project_root_digest(project_root: Path) -> str:
    normalized_root = project_root.resolve().as_posix().casefold()
    return "sha256:" + hashlib.sha256(normalized_root.encode("utf-8")).hexdigest()


def workspaces_root(project_root: Path) -> Path:
    return project_root.resolve() / WORKSPACES_DIRECTORY_NAME


def path_is_symlink_or_junction(path: Path) -> bool:
    """Detect filesystem links and Windows directory junctions."""
    is_junction = getattr(path, "is_junction", None)
    return path.is_symlink() or bool(callable(is_junction) and is_junction())


def registry_path(project_root: Path) -> Path:
    return workspaces_root(project_root) / "registry.json"


def credential_database_path(project_root: Path) -> Path:
    return workspaces_root(project_root) / "workspace_registry.sqlite"
