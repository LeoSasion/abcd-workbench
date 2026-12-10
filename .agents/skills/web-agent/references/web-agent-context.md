# WebAgent 上下文与执行边界

WebAgent 是网页 AI 助手的产品应用层，不是通用任务运行时的别名。
`operation_runtime.py` 只负责 TaskSpec、调度、状态、超时、取消和运行回执；
WebAgent 的语义、领域包、工作流、白名单动作和上下文连续性由
`web_agent/` 模块负责。

## Skill 资源如何进入产品

产品不会扫描或注入整个 WebAgent Skill。唯一显式代码入口是
`web_agent/resources.py`：

- `WEB_AGENT_SKILL_ROOT` 固定指向 `.agents/skills/web-agent/`。
- `assets/core/semantic_vocabulary.json` 是所有工作区可用的只读公共语义。
- `assets/domain-packs/` 由内置只读 Provider 提供。
- `SKILL.md`、`references/`、`templates/` 和 `agents/openai.yaml` 不进入模型上下文。

领域包通过 `web_agent/domain_packs.py` 的 Provider 合同发现。Provider 必须按
`userWorkspaceKey + workspaceKey` 接收作用域，并返回已经过 schema、来源和摘要
校验的快照。当前只配置仓库内置只读 Provider；未来的工作区可编辑 Provider
必须沿用同一合同和双工作区隔离，不能让产品代码直接扫描任意目录。

## 请求闭环

1. `dashboard_server.py` 从已认证请求解析 `userWorkspaceKey`、`workspaceKey`、actor、role 和有效领域包设置。
2. `web_agent/context.py` 解析公共语义与领域包快照，生成
   `WebAgentContextReceipt`。回执包含固定身份、双工作区作用域、公共语义摘要、
   Provider 来源、包版本、能力和资源摘要。
3. Web 适配器把该回执和服务端解析的已注册 DuckDB 描述符放入受信任上下文，并将其纳入 TaskSpec 的
   `contextDigest`；客户端不能自行提供数据库路径、领域包快照或可信回执，SQLite 描述符失败关闭。
4. 通用 `OperationScheduler` 与当前 WebAgent 使用的 `ThreadBackend` 只负责安全承载任务，
   Handler 只从静态 Registry 选择任务类型。
5. `web_agent/operation_handlers.py` 重新校验
   `WebAgentContextReceipt`、TaskSpec.scope 与可信作用域一致后，才激活当前
   WebAgent 上下文并调用 Planner 或应用服务。
6. `web_agent/application_service.py` 把当前业务元数据、用户请求和领域证据组合
   为计划；动作只来自 `web_agent/action_catalog.py` 的结构化白名单，不执行模型
   返回的任意命令、SQL 或代码。
7. 计划、匹配确认、动作确认、执行结果和最终业务回执都携带同一
   `WebAgentContextReceipt`。后续步骤必须核对前一运行记录中的
   `contextDigest`；公共语义、作用域、Provider 或领域包发生变化时，以
   `OPERATION_CONTEXT_CHANGED` 失败关闭并要求重新规划。
8. 写入或高影响动作仍需对象明确的用户确认、现有产品 API 校验、幂等处理和
   审计回执；WebAgent 上下文回执只是证据，不是授权。

## 领域包快照边界

领域包 v1 是完整、原子的七文件集合。Provider 快照至少标识
`providerKey`、`sourceType`、`readOnly`、`revision`、`packKey`、版本、
capabilities、`manifestDigest`、各资源摘要和 `packDigest`。同一作用域内：

- 明确选择 `none` 时只加载公共语义。
- 明确选择的包缺失、无效或来源冲突时失败关闭，不替换为其他包。
- 同一 `packKey` 被多个 Provider 提供时视为冲突，不按优先级静默覆盖。
- 单个无关包损坏可以形成目录诊断而不阻断其他有效包被列出。

Provider、快照和领域生命周期见
[领域增强包架构](../../../../docs/architecture/domain-enhancement-packs.md)，七文件格式与
发布约束见[领域包格式与发布合同](../../../../docs/reference/web-agent/domain-pack-contract.md)；
通用运行设施与 WebAgent 应用层的边界见
[WebAgent 架构与运行闭环](../../../../docs/architecture/web-agent.md)。

CodingAgent 和 CLIAgent 使用 WebAgent 能力时，仍必须遵守各自身份的认证、确认
和审计约束。读取公共语义或取得上下文回执不会授予更高权限。
