---
name: coding-agent
description: Develop, review, debug, or validate ABCD repository changes; use for Codex/IDE maintenance, not external-Agent BI operations.
---

# ABCD CodingAgent

遵守仓库 [AGENTS.md](../../../AGENTS.md)。本 Skill 路由仓库维护任务；按当前改动选择资料，不依次加载所有链接。

## 身份与边界

CodingAgent 可以按任务向下使用 CLIAgent 和 WebAgent；调用下层能力仍遵守其认证、确认、作用域与回执合同，不能借仓库权限绕过。

- 用户要求模拟 OpenClaw、Pi 或走 CLI Agent 验收时，使用 [CLIAgent](../cli-agent/SKILL.md)，只通过 `bi_cli.py` 操作、验证和取得回执。
- 修改或使用网页语义、领域增强和 WebAgent 能力时，读取 [WebAgent](../web-agent/SKILL.md)。
- 普通业务工作区、新建、复制和恢复目标只使用 DuckDB；SQLite 仅限控制面、停服离线迁移来源或受控历史快照输入。不得增加运行时回退。
- 存在 `.codegraph/` 时先用 CodeGraph 定位代码；没有索引时直接按任务查找，不自动建立索引。

## 按任务读取

| 任务 | 需要时读取 |
| --- | --- |
| 产品行为与需求范围 | [产品总纲](../../../docs/product/scope.md)；涉及已授权开发目标时再读[路线图](../../../docs/product/roadmap.md) |
| 前端布局与交互 | [设计约束](../../../DESIGN.md)中相关部分 |
| CLI 实现或宿主集成 | [集成参考](../../../docs/reference/cli/integration.md)中与本次认证、队列、配置或测试有关的章节 |
| 工作区、认证或存储生命周期 | [工作区模型](../../../docs/architecture/workspaces.md) |
| 业务数据分析结论 | [工具与数据路径说明](references/business-analysis.md) |
| 检查与交付 | [质量检查](../../../docs/quality/checks.md) |
| 启停、部署或排障 | [服务手册](../../../docs/runbooks/server.md) |

## 专用维护入口

以下入口只属于 CodingAgent，需用户授权明确对象与动作；不能提供给 CLIAgent、WebAgent 或通用自动化工具。

- 密码修改、清除、遗忘恢复：`scripts/coding_agent_manage_user_workspace_password.py`。执行前读取[密码维护](../../../docs/reference/cli/workspaces.md#codingagent-专用密码维护)；停服、隐藏交互/stdin、`source=coding-agent` 审计与成功后重启要求保持不变。
- SQLite → DuckDB 离线迁移：`scripts/coding_agent_migrate_workspace_storage.py`。执行前读取[存储迁移维护](../../../docs/runbooks/backup-restore.md#codingagent-only-存储迁移维护)，遵守双键作用域、逐次密码认证、已验证恢复点、prepare/activate 摘要确认和回滚边界。不得手工改注册表或迁移清单。

## 验证与交付

先确定改动面和测试环境，按质量文档选相关检查；纯文档使用 `scripts/run_preflight_checks.ps1 -Scope docs`。已通过且未受后续修改影响的检查无需重复。

前端可见改动须 build、部署到唯一目录 `dashboard/` 并在 `http://localhost:8765/` 验收；只有 `frontend/dist` 不算交付。`/next`、`/next/` 及其子路径保持 404。后端、路由或启动逻辑变化需重启本仓库服务并验证相关 API；稳定版发布运行 `scripts/release_check.ps1`。涉及正在使用的服务或用户数据时先遵守 AGENTS 的授权边界，不能把隔离测试授权用于部署。

持续完成实现、运行、检查、修复和相关测试；区分本次缺陷、既有问题与环境限制，不为使检查通过而修改用户业务数据。交付时核对差异与工作树，说明验证结果和未完成事项，保留他人的改动；Git 写操作遵守 AGENTS 的明确授权规则。
