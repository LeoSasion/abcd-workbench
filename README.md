# ABCD

**Analytics for Business. Control over Data.**

中文品牌释义：**智能业务，驾驭数据。**

品类描述：**智能数据分析、自动化与可视化平台**

ABCD 是本地优先的智能数据工作台：将 CSV 或 Excel 工作簿导入隔离的数据沙盒，通过语义口径、关系、视图、仪表盘和受控 AI 动作形成可追溯的分析闭环。

## 启动

在 Windows 上安装 Python 3.12、Node.js 24 和 npm，然后在项目根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap_runtime_dependencies.ps1
npm ci --prefix frontend
powershell -ExecutionPolicy Bypass -File .\scripts\deploy_frontend.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\restart_dashboard_server.ps1
```

访问 `http://localhost:8765/`。依赖安装、后续重启和排障见 [服务手册](docs/runbooks/server.md)。

## 验证

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1
```

运行表格回归和完整回归前，在执行检查的 Python 3.12 环境中安装测试依赖 `python -m pip install openpyxl==3.1.5`。完整回归会在 `tmp/` 生成合成数据。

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

运行时数量、表键、看板和关系以当前沙盒的 `python bi_cli.py --json status` 为准，不在 README 固化。
