# ABCD

**Analytics for Business. Control over Data.**

中文品牌释义：**智能业务，驾驭数据。**

品类描述：**智能数据分析、自动化与可视化平台**

ABCD 是本地优先的智能数据工作台。将 CSV 或 Excel 工作簿导入独立的 DuckDB 沙盒后，可以核对字段和跨表金额，将分析保存为视图或仪表盘，并使用受控 AI 动作辅助分析。

## 启动

在 Windows 上准备 Python 3.12、Node.js 24 和 npm。

**首次安装**请先按[服务手册](docs/runbooks/server.md)准备运行依赖、预览空库初始化并部署前端。已有工作区或旧安装文件缺失时，保留原目录，按[备份与恢复](docs/runbooks/backup-restore.md)处理。

已完成安装后，在仓库根目录启动或重启本地服务。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\restart_dashboard_server.ps1
```

启动后打开 [Classic 经典版](http://localhost:8765/) 或 [Studio 新版](http://localhost:8765/?ui=studio)。两版共用同一服务，切换方式和草稿保留范围见[界面版本](docs/product/scope.md#界面版本)。如提示端口归属不明或有任务正在运行，请按[服务手册](docs/runbooks/server.md)排查。

## 验证

以下命令默认运行完整隔离回归，在 `tmp/` 中准备合成工作区。运行前按[质量检查](docs/quality/checks.md#常用入口)安装测试依赖。只需验证两版界面时，见[双版本检查](docs/quality/checks.md#双版本检查)。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_isolated_regression.ps1
```

稳定版本发布前运行 `scripts/release_check.ps1`。检查范围见 [质量检查](docs/quality/checks.md)。

## 许可证与商用授权

ABCD 以源码公开方式发布，适用 [PolyForm Noncommercial License 1.0.0](LICENSE)。超出公开许可证范围的商业用途须另行取得付费授权，见 [商用授权说明](COMMERCIAL-LICENSE.md)。

## 文档

- [文档索引](docs/README.md)：所有当前文档、事实归属和阅读顺序。
- [AGENTS.md](AGENTS.md)：仓库隔离、数据安全、Git 和验证强制规则。
- [产品总纲](docs/product/scope.md)：当前能力、稳定规则与非目标。
- [产品路线图](docs/product/roadmap.md)：仅记录用户明确授权进入开发的正式目标。
- [CodingAgent Skill](.agents/skills/coding-agent/SKILL.md)：Codex/IDE 仓库维护身份及唯一的 Agent 侧密码维护入口。
- [CLIAgent Skill](.agents/skills/cli-agent/SKILL.md)：OpenClaw/第三方 Agent 加载的受控 `bi_cli.py` 操作入口。
- [WebAgent Skill](.agents/skills/web-agent/SKILL.md)：网页 AI 助手的人类可读产品语义、格式模板和内置领域增强资源。
- [CLIAgent 集成与维护参考](docs/reference/cli/integration.md)：面向 harness 宿主开发者的信任、进程认证、回执和测试边界。

需要核对表、看板和关系时，在已登录的沙盒查看系统状态。外部宿主按[工作区与认证](docs/reference/cli/workspaces.md)指定目标沙盒并获取当次回执。
