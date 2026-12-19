# ABCD 协作规则

本文件只保存执行本仓库任务时必须遵守的规则。产品事实、命令参数和运行步骤分别由 [文档索引](docs/README.md) 指向对应权威文档，不在这里重复维护。

## 仓库边界

- 根目录为本次任务指定的 ABCD 检出目录。
- 公开仓库 `LeoSasion/abcd-workbench` 是唯一推送目标，`origin` 的拉取和推送地址均为 `https://github.com/LeoSasion/abcd-workbench.git`。
- 私有备份 `LeoSasion/abcd_backup` 保持归档，不解除归档、不推送、不修改。不使用指向备份的旧地址。
- 服务：`dashboard_server.py` 托管 React 前端，端口 `8765`
- 当前项目名称为 `ABCD`，与其他产品和工作树相互独立。

任务开始或切换工作目录时核对一次仓库与已有改动；同一目录内无需在每次读取、编辑前重复：

```powershell
git rev-parse --show-toplevel
git remote get-url origin
git remote get-url --push --all origin
git status --short
```

结果不是本仓库和上述远端时立即停止。不得跨项目混用代码、配置、数据库、测试、端口、进程、密钥、文档或回执。可以比较设计；迁移功能必须由用户明确指定来源和目标，并按 ABCD 在本仓库中的当前架构重构适配。

## 数据与工作区

- 产品数据操作优先使用 `bi_cli.py` 或受控 API，不绕过协议直接修改正式 SQLite 业务表。
- 原始表保持忠实；附加字段、公式计算、指标、关系过滤和预聚合保存在语义或元数据层。
- 导入、覆盖、删除、配置应用和永久删除先确认目标与影响，使用预览、dry-run、备份或显式 `--yes`。
- 本地测试只使用 `tmp/` 下隔离且可丢弃的合成夹具，不连接正式服务、生产环境、外部系统或用户业务数据。授权范围内可自行执行相关测试、修复本次引入的问题并重跑受影响检查。
- 所有读取和写入同时按 `userWorkspaceKey` 与 `workspaceKey` 隔离，禁止隐式跨工作区回退。
- 工作区模型与恢复边界见 [工作区模型](docs/architecture/workspaces.md) 和 [备份恢复](docs/runbooks/backup-restore.md)。

## 代码与 Git

- 保留用户或其他任务的未提交改动，不回退、不覆盖、不清理无关文件。
- 禁止 `git reset --hard` 和未经明确授权的 `git checkout --` 等破坏性操作。
- 只有用户明确要求时才 commit、push、创建分支或 PR；提交前核对完整差异和验证结果。
- 推送前确认 `origin` 只有上述一个推送地址，核对待公开的提交和文件。若本地与公开仓库没有共同祖先，先基于公开分支核对并迁移所需改动，不得强推覆盖或直接发布私有历史。
- 数据库、源数据、凭据、备份、导出、构建缓存和临时验收产物不得进入 Git。
- 优先复用现有模块、协议和回归入口；新增支持文件应有明确用途和调用入口。

## 产品与安全边界

- ERP、API 和 database connector 执行器保持暂停；只有用户主动恢复后才开发。现有 `file` connector 仅用于受控本地文件同步。
- AI 只能执行结构化白名单动作，不执行模型返回的任意 command、SQL 或代码。
- 用户确认必须对应明确对象和动作；高影响写入不能继承模糊或过期确认。
- 当前稳定能力和非目标以 [产品总纲](docs/product/scope.md) 为准；只有用户明确确认并授权进入开发的正式目标才写入 [产品路线图](docs/product/roadmap.md)，候选建议、观察项和未获授权事项不进入路线图。

## 受保护决策与变更确认

以下是用户锁定的长期约定，不得在维护、重构、自动修复、文档同步、兼容处理或发布准备中顺带改变：

- Agent 身份固定分为三层，均从开放共享根 `.agents/skills/` 发现：Codex/IDE 侧仓库维护身份为 **CodingAgent**（`.agents/skills/coding-agent`）；OpenClaw、Pi 等第三方 harness agent 身份为 **CLIAgent**（`.agents/skills/cli-agent`），受控入口是 `bi_cli.py`；网页产品 Agent 身份为 **WebAgent**（`.agents/skills/web-agent`），只使用产品 API、结构化白名单动作和该 Skill 的受信任运行资源。三者不得互相冒充或借用另一层权限。
- 依赖方向固定为 CodingAgent → CLIAgent/WebAgent、CLIAgent → WebAgent、WebAgent → WebAgent。上层只能遵守下层既有认证、确认、作用域和回执合同调用其能力；CLIAgent 不得调用 CodingAgent，WebAgent 不得调用 CodingAgent 或 CLIAgent，也不得因为共享 Skill 路径获得更高权限。
- `bi_cli.py` 是 CLIAgent 的受控可执行入口，不提供用户工作区密码修改、清除或遗忘恢复。Agent 侧只有 CodingAgent 可以通过 `scripts/coding_agent_manage_user_workspace_password.py` 执行该维护；执行时必须停止本仓库 8765 服务、留下 `source=coding-agent` 审计并在成功后重启服务。CLIAgent 和 WebAgent 均不得管理密码；已认证的人类 `owner` 使用前端/API 修改本人工作区密码不属于 Agent 权限。
- 面向 harness 宿主开发者的集成与维护参考为 `docs/reference/cli/integration.md`。
- 三层 Skill 的人类可读说明与随产品发布的资源统一位于 `.agents/skills/`。`coding-agent/` 只维护仓库协作规则，`cli-agent/` 只维护外部 harness 的受控 CLI 协议，`web-agent/` 维护 WebAgent 的人类可读产品语义、格式模板和内置领域增强包；运行时 Python/TypeScript 代码不搬入 Skill。内置领域包根目录固定为 `.agents/skills/web-agent/assets/domain-packs/`，不得再从旧 Skill 或旧领域包根目录提供兼容加载。
- 外部 AI 或 CLI 进入受密码保护的用户工作区时，每次都必须提供并验证正确密码；默认工作区、`--workspace`、已注册数据库的 `--db` 路径及其等价文件别名都不能成为认证旁路。密码只通过隐藏交互或 stdin 传递。
- 新建用户工作区必须主动询问是否设置密码。非交互调用必须明确选择设置密码或确认无密码；用户工作区下的沙盒继承父级密码门禁，不单独设置密码。

任何代码、配置、文档、测试或兼容层若需要改变上述名称、身份边界、认证条件、密码传递方式、创建确认流程或继承关系，必须在编辑前停止，并在当前 Codex 对话中列明原因、影响和安全/兼容风险，询问用户。只有用户针对该具体变更作出的明确同意才构成授权；历史同意、宽泛的“继续”、既有 Goal、自动化任务、测试期望或模型推断均不能代替本次确认。存在歧义时按“需要确认”处理。

仅用于修复实现偏离、补充回归或恢复上述已锁定行为的改动，不视为重新定义规则，但不得借修复之名扩大或缩小其边界。

## 持续推进与完成标准

- 只读取当前任务需要的规则和参考资料；维护任务由 [CodingAgent](.agents/skills/coding-agent/SKILL.md) 路由，文档与检查分层见 [质量检查](docs/quality/checks.md)。
- 完成意味着改动已实现、已实际运行相关检查或构建、已检查结果、已修复本次引入的问题，相关测试通过且无明显遗留缺陷或冗余。纯文档运行文档验证，不以构建或业务查询代替。
- 已通过的检查只在后续改动、失败或未解决疑点影响其结论时重跑；无需为每次安全本地修复另行确认。
- 操作可能影响生产数据、外部系统、用户数据或超出任务范围时，先停止该操作并说明目标、影响和所需授权；仍可继续不依赖该操作的安全工作。实质性产品决策及受保护决策沿用上面的确认边界。

## 文档与语言

- [docs/README.md](docs/README.md) 是文档导航和事实归属表。一个事实只在一个权威文档维护，其他位置只写摘要和链接。
- `docs/archive/` 仅保留里程碑索引；历史审计、已完成计划和运行时数字不作为当前事实或待办。
- 修改文档时同步修复相对链接；只有经过当前代码或运行态核验的内容才能标为当前事实。
- 规则、开发记录和沟通以中文语境为主；路径、identifier、API、library 和标准专业名词保留英文。
