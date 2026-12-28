# ABCD 文档索引

更新时间：2026-12-26

本页是当前文档的唯一导航和事实归属表。运行状态以代码、CLI 和目标沙盒的实时回执为准；研究材料、合成样本与历史提交不能覆盖当前产品事实。

## 阅读顺序

1. [AGENTS.md](../AGENTS.md)：操作仓库前必须遵守的边界和安全规则。
2. [产品总纲](product/scope.md)：已交付能力、稳定交互和非目标。
3. [产品路线图](product/roadmap.md)：仅记录用户明确确认并授权进入开发的正式目标；没有授权目标时保持空状态。
4. 维护代码时从[系统架构与改动入口](architecture/overview.md)定位模块与测试。操作服务或接入 CLI 时按下表查阅相应手册。

## 权威文档

| 主题 | 权威文档 | 只维护什么 |
| --- | --- | --- |
| 产品事实 | [产品总纲](product/scope.md) | 已交付能力、稳定规则、边界与非目标 |
| 产品定位 | [PRODUCT.md](../PRODUCT.md) | 目标用户、使用场景和设计原则 |
| Classic 与 Studio | [界面版本](product/scope.md#界面版本)、[双版本检查](quality/checks.md#双版本检查)、[双版本发布与回滚](runbooks/server.md#双版本发布与回滚) | 切换与草稿保留、共用能力验收、整包部署与回滚 |
| 已授权开发目标 | [产品路线图](product/roadmap.md) | 用户已授权目标、范围、验收与回滚；不收候选建议或观察项 |
| 关联建模 | [关联建模](product/relationship-modeling.md) | 补字段规则、字段等价证据、空闲续跑及模板操作 |
| 设计 | [DESIGN.md](../DESIGN.md) | 信息架构、布局、视觉与可访问性约束 |
| 系统架构 | [系统架构与改动入口](architecture/overview.md) | 入口依赖、共享业务逻辑、仪表盘保存路径和对应回归 |
| 状态与恢复 | [应用状态机与恢复索引](architecture/state-machines.md) | 跨端流程、隐式状态、迁移守卫、恢复入口与只读扫描 |
| 工作区 | [工作区模型](architecture/workspaces.md) | 用户工作区、沙盒、角色、认证与生命周期 |
| Agent 体系 | [三层 Agent 体系架构](architecture/agent-system.md) | CodingAgent、CLIAgent、WebAgent 的身份与依赖，AI Assistant 所属关系和共享能力边界 |
| 领域增强 | [领域增强包架构](architecture/domain-enhancement-packs.md) | 运行资源边界、包协议、三层选择、来源和回归不变量 |
| 通用任务运行时核心 | [统一任务运行时架构](architecture/operation-runtime.md) | TaskSpec、Scheduler、Backend、Store、状态、错误和运行回执；不拥有 WebAgent 业务语义 |
| WebAgent | [WebAgent 架构与运行闭环](architecture/web-agent.md) | WebAgent 应用层、API、run/session、上下文回执、工作流、动作安全和恢复 |
| 领域包格式 | [领域包格式与发布合同](reference/web-agent/domain-pack-contract.md) | 七文件格式、schema、摘要、受限 Patch、校验和发布合同 |
| 质量 | [质量检查](quality/checks.md) | 预检、回归、浏览器、运行态和发布检查分层 |
| 质量 | [服装电商指标验收](quality/apparel-metrics.md) | 合成七表的口径与校验方法 |
| 历史 | [里程碑索引](archive/README.md) | 已完成的里程碑 |
| 经营分析 | [看板与复盘入口](product/scope.md#经营看板和日常复盘)、[开发与验收](quality/data-trust.md) | 模板、工作台、原单核对、行动复查、合成回归和性能基线 |
| 服务运行 | [服务手册](runbooks/server.md) | 8765 启停、部署、健康检查和排障 |
| 数据保护 | [备份恢复](runbooks/backup-restore.md) | 备份范围、恢复演练和安全限制 |
| 聚水潭采集（暂停） | [聚水潭导出采集](runbooks/jushuitan-export.md) | 网页与直接脚本入口的暂停边界、留存资产和恢复条件 |

## 三层 Agent Skills

- [CodingAgent Skill](../.agents/skills/coding-agent/SKILL.md)：Codex/IDE 仓库维护身份；Agent 侧密码修改、清除和遗忘恢复的唯一入口。
- [CLIAgent Skill](../.agents/skills/cli-agent/SKILL.md)：OpenClaw/第三方 Agent 加载的 `bi_cli.py` 操作入口、认证门禁、确认和回执规范。
- [WebAgent Skill](../.agents/skills/web-agent/SKILL.md)：网页 AI 助手的人类可读产品语义、格式模板和内置领域增强资源。

产品层次和公共能力归属见 [三层 Agent 体系架构](architecture/agent-system.md)；
仓库执行时的保护规则以 [AGENTS.md](../AGENTS.md) 为准。共享 Skill 目录只用于发现和
资源归属，不构成权限继承。

## CLI 参考

- [CLIAgent 集成与维护参考](reference/cli/integration.md)：宿主信任、秘密注入、全局模型配置、内部回执和测试边界。
- [工作区、认证与生命周期](reference/cli/workspaces.md)
- [仪表盘、组件、筛选与视图](reference/cli/dashboards.md)
- [语义层与关系建模](reference/cli/relationships.md)
- [导入与连接器](reference/cli/imports.md)
- [指标、附加字段与公式计算](reference/cli/formulas.md)

命令和参数的机器权威是 `python bi_cli.py --help` 与 `python bi_cli.py --workspace <workspace-key> <command> --help`。专题文档只维护稳定流程和代表性示例，不复制完整命令清单。

## 质量验收

- [NVDA 手工验收](quality/nvda.md)：自动键盘检查无法覆盖的读屏流程。
- [复盘任务观察表](quality/review-study.html)供观察员离线准备合成样本、分段计时、记录配置步数和核对复访。使用方法见[任务演练和复访](quality/data-trust.md#任务演练和复访)。

## 运行资源

- [WebAgent 服装电商 guidance](../.agents/skills/web-agent/assets/domain-packs/apparel-ecommerce/guidance.md)：WebAgent 白名单业务资源；CLIAgent 通过共享产品能力使用，不直接加载整份 WebAgent Skill。

- [图表能力注册表](../config/chart_capabilities.json)：图表类型、字段形状和降级约束。
- [领域增强包 manifest](../.agents/skills/web-agent/assets/domain-packs/apparel-ecommerce/manifest.json) 及同目录 JSON：WebAgent 的声明式领域资源。
- [CLIAgent metadata](../.agents/skills/cli-agent/agents/openai.yaml)：Skill 的展示元数据，不维护业务规则。

## 维护规则

- 一个事实只在上表对应的权威文档维护，其他位置写摘要和链接。
- 运行时数量、文件体积、回归数量、表键、字段键和资产名称通过实时命令读取，不进入权威文档。
- 新增文档先判断能否并入现有主题；完成的临时计划压缩为里程碑，不保留实施日志。
- 修改 Markdown 后运行 `node scripts/regression_documented_script_references.mjs` 和 `git diff --check`。
