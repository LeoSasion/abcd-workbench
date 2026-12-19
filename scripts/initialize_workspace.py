"""Explicit first-install entry point. No upgrade, overwrite or recovery operations."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bi_cli import CliError, _read_new_user_workspace_password
from workspace_bootstrap import initialize_workspace_root, workspace_initialization_plan


def main() -> None:
    parser = argparse.ArgumentParser(description="预览或初始化全新的 ABCD 用户工作区与首个沙盒", allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True, help="全新的安装根目录或空目录")
    parser.add_argument("--yes", action="store_true", help="执行创建，省略时只预览")
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument("--password-stdin", action="store_true", help="从标准输入读取一行新密码")
    policy.add_argument("--no-password", action="store_true", help="明确不设置新用户工作区密码")
    args = parser.parse_args()
    try:
        receipt = workspace_initialization_plan(args.root)
        if args.yes:
            password = _read_new_user_workspace_password(args)
            receipt = initialize_workspace_root(args.root, password=password)
    except (CliError, ValueError, OSError, RuntimeError) as error:
        parser.error(str(error))
    print(json.dumps({"ok": True, **receipt}, ensure_ascii=False))


if __name__ == "__main__":
    main()
