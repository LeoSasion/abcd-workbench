# CLIAgent 集成与维护参考

更新时间：2026-08-31

本文只面向 OpenClaw 等宿主的接入开发者和 ABCD 维护者，说明宿主信任模型、进程认证、内部回执协议和开发测试边界。它不是第三方 Agent 的操作入口，也不重复维护命令清单。

- 三层身份、AI Assistant 所属关系和共享能力边界见 [三层 Agent 体系架构](../../architecture/agent-system.md)，本文不重复定义。
- OpenClaw/第三方 Agent 以 [CLIAgent Skill](../../../.agents/skills/cli-agent/SKILL.md) 作为唯一 CLI 操作入口；领域任务通过共享产品服务使用 WebAgent 的语义能力，不加载 CodingAgent。
- CLI 参数和可用命令以 `python bi_cli.py --workspace <workspace-key> --help` 与 `python bi_cli.py --workspace <workspace-key> <command> --help` 为准。

## 在三层体系中的位置

本文只维护 CLIAgent 的宿主接入合同：它通过 `bi_cli.py` 工作，可以按产品合同复用
WebAgent 公共能力，但不能使用 CodingAgent 权限或 WebAgent 产品 API。

## 宿主信任模型

- CLIAgent 是受控的 harness-agent 协议，不是 CodingAgent 维护身份或多成员身份代理。认证成功后只能使用 `bi_cli.py --help` 暴露的能力；用户工作区密码管理不在协议内。
- 用户工作区密码是进入该用户工作区及其全部沙盒的门禁，不是数据库文件加密。拥有同一 Windows 账户 shell 或文件读取权限的进程仍可能直接读取数据库；宿主还应使用命令白名单、受限 OS 身份或文件 ACL。
- 每次 CLI 调用都是独立认证。上一次密码验证不会建立长期 CLI 会话。
- 普通 CLIAgent 只操作已注册 DuckDB。`--db` 仅接受已注册 DuckDB 的路径或等价文件别名，以及开发者控制的自定义 DuckDB；路径命中注册记录时仍按该记录反查双工作区并要求逐次认证。SQLite 业务文件不能作为 `--db` 打开；CodingAgent 停服离线迁移和受控历史快照恢复是独立流程。外部 Agent 的工具定义不得开放任意 `--db`。
- 来源、`agentManaged` 或“由 AI 发起”只用于审计，不等于用户确认。

## 进程认证与秘密注入

- 密码只通过隐藏交互或 stdin 注入，不得进入命令参数、环境变量、Prompt、JSON、日志或审计详情。
- 受保护用户工作区的现有密码作为 stdin 第一行，并使用写在子命令之前的全局 `--auth-password-stdin`。
- 密码缺失或错误时，命令以退出码 `2` 失败，且不会打开目标业务数据库执行命令。
- 非交互新建用户工作区必须显式选择设置密码或确认无密码，不能由宿主静默选择。
- 同时验证受保护来源并设置新用户工作区密码时，stdin 第一行是现有用户工作区密码，第二行是新密码。
- 普通沙盒继承所属用户工作区的密码门禁，不单独设置密码。
- 宿主收到密码修改、清除或遗忘恢复请求时必须停止并交回 CodingAgent owner；不得调用未列入 CLIAgent Skill 的本机脚本绕过。

## 全局模型配置

DeepSeek V4 是本机全局模型配置，全部用户工作区和沙盒共用。凭据保存在 `workspaces/workspace_registry.sqlite`，不进入代码、业务明细、沙盒复制或配置导出。

```powershell
$env:DEEPSEEK_API_KEY='<key>'
python bi_cli.py --workspace <workspace-key> --json llm-config --set --api-key-env DEEPSEEK_API_KEY --model-variant pro --test
python bi_cli.py --workspace <workspace-key> --json llm-config --test
Remove-Item Env:\DEEPSEEK_API_KEY
```

模型版本只支持 `flash` 和 `pro`。也可在“设置 → 全局设置 → DeepSeek V4”中留空保留已保存 Key，切换版本后执行“保存并测试”；用户设置和沙盒设置不提供模型配置。环境变量只作为该次受控导入的进程输入，测试后立即移除，不得进入日志或文档。

## Scheduler 与回执协议

`ask` 把分析请求提交给本地统一 Scheduler，默认同步等待终态，不依赖 8765 服务在线。它只生成匹配和计划，不直接写入业务数据。

- 存在表、字段、关系或看板歧义时，确认前 `analysisDefinition` 必须为空。
- 确认后由本地编译器生成定义；执行结果使用同一 `definitionDigest` 的 `analysisReceipt` 对账。
- 网页 `/api/web-agent/runs` 只编排受控 WebAgent 工作流，机器执行合同只能是结构化白名单 `action`，不执行建议文本中的 `command`；`/api/web-agent/session` 只管理会话快照。
- 文件导入中断时先[按原任务或首次请求键核对进度](imports.md#核对持久导入任务)，区分等待、待确认和已提交。
- CLIAgent 的确认、幂等、停止条件与最终回执格式由 `.agents/skills/cli-agent/SKILL.md` 维护。

## 在线工作区生命周期执行

当本仓库 8765 服务在线时，`bi_cli.py` 不从外部 Agent 调用 Web API，也不与服务并行直接改注册表。需要停止或重建 WebAgent 运行资源的工作区动作会写入 `workspace_registry.sqlite` 中的服务所有耐久队列，由 8765 进程按统一的用户工作区门禁、沙盒锁、WebAgent 生命周期锁和注册表事务顺序执行；CLI 只轮询同一 `requestKey` 的终态回执。

- 队列只接受 `actor=local-owner`、`role=owner` 的已认证 CLI 请求，不保存密码或其他秘密。
- 请求同时绑定 `userWorkspaceKey`、`workspaceKey`、结构化 payload 与摘要；相同 `requestKey` 的不同意图会被拒绝。
- 服务中断后保留 `queued`/`running` 请求；重启时依靠底层耐久 mutation intent 幂等续跑。
- `pending_repair` 必须在问题修复后使用同一 `requestKey` 重试；等待超时属于终态未知，不能换 key 重复提交。
- 服务离线时，CLI 在相同跨进程锁和耐久 mutation intent 下本地执行；若服务在锁取得后启动，CLI 会在副作用前 fail-closed，要求以同一 key 重试。

该队列是 `bi_cli.py` 的内部实现，不是第三方可写协议。宿主不得直接连接 `workspace_registry.sqlite`、伪造队列行或把队列变成通用命令执行器。

## 开发与测试边界

- 风险命令只在开发者控制的 `tmp/` DuckDB 副本上使用 `--db <copy.duckdb>` 验证，不向正式沙盒写入测试数据。
- 修改 CLI、后端或前端实现后按 [质量检查](../../quality/checks.md) 升级验证。
- 高风险数据操作前按 [备份恢复](../../runbooks/backup-restore.md) 确认备份与恢复边界。
- 工作区认证、继承和生命周期模型见 [工作区模型](../../architecture/workspaces.md)。

## 专题参考

- [仪表盘、组件、筛选与视图](dashboards.md)
- [语义层与关系建模](relationships.md)
- [导入与连接器](imports.md)
- [指标、附加字段与公式计算](formulas.md)
- [用户工作区、沙盒与认证](workspaces.md)
