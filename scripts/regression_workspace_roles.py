import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workspace_registry import list_user_workspace_members, set_user_workspace_member, user_workspace_member_role

with tempfile.TemporaryDirectory(prefix="abcd-workspace-roles-") as temporary:
    root = Path(temporary)
    set_user_workspace_member(root, "user-main", "finance-viewer", "财务查看者", "viewer")
    set_user_workspace_member(root, "user-main", "finance-editor", "财务编辑者", "editor")
    assert user_workspace_member_role(root, "user-main", "finance-viewer") == "viewer"
    assert user_workspace_member_role(root, "user-main", "finance-editor") == "editor"
    members = list_user_workspace_members(root, "user-main")
    assert members[0]["memberKey"] == "local-owner" and members[0]["role"] == "owner"
    assert {item["role"] for item in members} == {"owner", "editor", "viewer"}

source = (Path(__file__).resolve().parents[1] / "dashboard_server.py").read_text(encoding="utf-8")
assert 'if action == "delete" and self.request_role() != "owner"' in source
assert 'if self.request_role() == "viewer"' in source

print("workspace roles regression: ok")
