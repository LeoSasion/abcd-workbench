# ABCD WebAgent 架构与运行闭环

文档状态：当前稳定架构契约。

更新时间：2026-08-31

本文是 WebAgent 应用层的权威架构文档，唯一维护 WebAgent 的适配器、HTTP API、
run/session 投影、`WebAgentContextReceipt`、应用工作流、结构化动作协议和上下文
连续性。通用任务信封、Scheduler、Store、Backend、状态、取消和
`OperationReceipt` 只在[统一任务运行时架构](operation-runtime.md)维护；领域增强包
的 Provider 和生命周期见[领域增强包架构](domain-enhancement-packs.md)，机器格式
见[领域包格式合同](../reference/web-agent/domain-pack-contract.md)。

## 所属与边界

WebAgent 是 ABCD 网页产品中的 AI 应用层。AI Assistant（网页 AI 助手）是它的前端
呈现与交互适配器，不是独立 Agent。三层身份、依赖方向和 AgentAsk/Operation Runtime
的跨层调用范围统一见 [三层 Agent 体系架构](agent-system.md)；本文不重复维护。

| 层 | 主要位置 | 拥有 | 不拥有 |
| --- | --- | --- | --- |
| AI Assistant | `AiAssistantPanel.tsx`、`useWebAgentRuns.ts`、`webAgentApi.ts` | WebAgent 面向人的交互、请求与结果呈现 | 独立 Agent 身份、服务端权限或模型文本执行权 |
| WebAgent Skill | `.agents/skills/web-agent/` | 人类可读产品语义、模板、公共语义和内置领域包 | Python/TypeScript 运行代码、工作区私有数据 |
| WebAgent 应用层 | `web_agent/` | 资源解析、上下文回执、规划、工作流、run/session、结构化动作和业务回执 | 通用线程/进程调度器、Store 状态迁移权 |
| 产品 API | `dashboard_server.py` 及现有应用服务 | 身份解析、权限、确认、白名单写入和审计 | 任意模型命令、任意 SQL 或任意函数调用 |

通用 TaskSpec、Scheduler、Store/Backend、状态和 OperationReceipt 属于
[Operation Runtime](operation-runtime.md)，不归 WebAgent 所有。

## 适配器与模块职责

### Web 适配器

`dashboard_server.py`：

- 从已认证请求解析 `userWorkspaceKey`、`workspaceKey`、actor 和 role。
- 按当前双工作区设置解析公共语义和领域包，构建可信
  `WebAgentContextReceipt`；客户端不能覆盖该回执。
- 将认证后的身份和请求交给 [RunSubmission](../../web_agent/run_submission.py)，由它核对历史上下文、识别重复请求并生成白名单 `TaskSpec`。
- 通过 `OperationScheduler` 提交任务。并发提交同一请求时，回执采用实际入队记录的工作流标识。
- 提供 `/api/web-agent/runs` 和 `/api/web-agent/session`。
- 把通用 `OperationError`、WebAgent run/session 错误映射为稳定 HTTP 响应。
- 将经过长度和结构约束的请求交给 run 存储，其中包含用户 Prompt；不把 Prompt
  当作命令执行，不创建业务 Worker 闭包，也不直接管理线程池或子进程。

前端 `webAgentApi.ts` 只封装 WebAgent API；`useWebAgentRuns.ts` 负责提交、轮询、
取消和最新请求控制；`AiAssistantPanel.tsx` 负责网页 AI 助手的交互与确认。前端不能把模型文本
解释成写入命令。

### Handler 适配器

当前 WebAgent 任务由通用 Thread Backend 承载，通过静态 Registry 调用
`web_agent/operation_handlers.py` 中的受控 Handler，并回传进度、结果或结构化错误。
Handler 不扫描 Python 模块，不另存 Prompt，也不重新实现业务工作流；通用
`operation_worker.py` 只属于其他明确选择 Process Backend 的任务。

### WebAgent 应用模块

- `web_agent/resources.py`：产品代码连接
  `.agents/skills/web-agent/assets/` 的唯一显式入口。
- `web_agent/domain_packs.py`：Provider、双工作区 scope、不可变领域包快照、校验
  和诊断。
- `web_agent/context.py`：构建、验证和激活 `WebAgentContextReceipt`。
- `web_agent/operation_handlers.py`：WebAgent 任务类型、TaskSpec 上下文校验和
  受控 Handler。
- `web_agent/application_service.py`：规划、确认、执行和结果报告的应用用例。
- `web_agent/workflow.py`：匹配确认、动作确认、执行与验证的业务状态机。
- `web_agent/action_catalog.py`：结构化白名单动作及风险、写入和确认元数据。
- `web_agent/runs.py`：durable Store、run 记录、事件和查询投影，不拥有 Scheduler。
- `web_agent/sessions.py`：会话快照及乐观并发控制。

规划仍复用 `semantic_query_planner.py`、`analysis_definition.py`、
`domain_recipe_compiler.py`、`semantic_units.py` 和 `business_knowledge.py` 等共享
分析模块。LLM 只生成候选或结构化草案；字段、关系、单位、权限、确认和白名单验证
由本地确定性模块完成。

`web_agent/resources.py` 只登记白名单 `assets`。WebAgent 产品代码不会扫描或注入整个
`SKILL.md`、`references/`、`templates/` 或 `agents/openai.yaml`。

## HTTP API

WebAgent 只使用下列正式入口，不保留旧 runtime 命名的并行别名：

| 方法与路径 | 作用 | 成功响应 |
| --- | --- | --- |
| `POST /api/web-agent/runs` | 提交一个工作流事件 | `202`，返回 `agentRun/workflow/session/created` |
| `GET /api/web-agent/runs/{runKey}?afterSequence=N` | 查询 run 和增量事件 | `200`，返回 `agentRun/events` |
| `POST /api/web-agent/runs/{runKey}/cancel` | 幂等请求取消 | `200`，返回 `agentRun` |
| `GET /api/web-agent/session` | 读取当前或指定会话及近期 runs | `200` |
| `POST /api/web-agent/session` | 保存会话快照，或以 `action=clear` 清理 | `200` |

参数错误、资源不存在和状态冲突分别使用 `400/404/409` 语义。所有查询、取消和会话
操作都必须由已认证请求提供完整双工作区作用域；`runKey` 或 `sessionKey` 本身不是
越权凭据。

## Run、事件与 Session 投影

### Agent run

`runKey` 是通用 `operationKey` 的 WebAgent 投影名，不创建第二个任务身份。
run 的稳定投影至少包含：

```text
runKey, operationKey, userWorkspaceKey, workspaceKey, sessionKey, workflowKey,
requestId, kind, status, stage, progress, title, currentStep, request, taskSpec,
timeoutSeconds, result, error, cancelRequested, lastSequence,
createdAt, startedAt, updatedAt, finishedAt
```

WebAgent 状态为：

```text
queued -> running -> succeeded
                  -> failed
                  -> timed-out
        -> canceling -> canceled
```

终态不可逆。`result` 可以包含 `agentAsk`、`workflow`、业务上下文回执、图表建议回执、
`analysisReceipt` 和 `webAgentContextReceipt`，但不能把业务验证结果冒充运行状态。

事件保留 `runKey/sequence/type/level/stage/progress/message/data/createdAt`。同一 run
的 `sequence` 严格递增；事件是诊断时间线，状态权威仍是 Scheduler 使用的 Store。

WebAgent run 稳定错误码包括：

```text
RUN_PROGRESS_INVALID, RUN_NOT_FOUND, RUN_STATE_INVALID, RUN_ALREADY_TERMINAL,
RUN_SESSION_REQUIRED, RUN_PREVIOUS_REQUIRED, RUN_RESULT_INCOMPLETE,
AGENT_PROMPT_REQUIRED, AGENT_PROMPT_TOO_LONG, WEB_AGENT_FAILED
```

通用任务错误码见[统一任务运行时架构](operation-runtime.md)。

### 浏览器观察与恢复

[任务观察](../../frontend/src/useWebAgentRuns.ts)将本地提交、轮询、取消等待、读取剩余事件和连接中断分开。轮询中断不改变服务端状态。“重新连接原任务”按原 `runKey` 读取，核对两层工作区与任务身份，不会重放写入。终态到达后，后续事件页只补充时间线。切换任务后忽略原任务的迟到回执。

[动作卡片](../../frontend/src/useAgentActionController.ts)独立保存确认、执行、待核对或完成状态。二次点击须对应同一个草案和目标。主动作和重复创建共用执行锁，服务端仍校验原计划及权限。客户端丢失业务响应时仍提交验证事件。只有本次动作键和类型匹配且服务端验证通过的结果才能显示为已完成、记录为成功或用于导航。无法核实的写入保留待核对提示。

### Session

Session 保存用户选择保留的交互快照、当前 workflow/run 引用和近期 runs，不保存
工作区密码、模型密钥或无界业务明细。保存携带 `expectedVersion` 时使用乐观并发；
版本不一致必须返回冲突，不能静默覆盖另一客户端更新。

[会话写入](../../frontend/src/webAgentSession.ts)在当前工作区的面板内串行执行。仅知道任务所属会话的标识时，以 `expectedVersion: 0` 尝试新建，不能据此覆盖已有会话。后续保存沿用已读或已确认的版本。输入新问题或选择示例后，旧的恢复请求不能覆盖当前输入。清理会让排队中的旧快照失效，正在保存的快照先返回标识，再清理它所属的会话。面板缺少会话标识时只重置本地状态。

[会话存储](../../web_agent/sessions.py)在写入时再次比对版本，返回本次写入的快照。并发首次创建或旧版本覆盖遇到冲突时返回 `SESSION_VERSION_CONFLICT`。会话保存失败独立提示，已核验的业务结果仍然有效。

清理 Session 不删除 run 审计、业务资产或分析回执。重启后的会话可以引用已经失败
关闭的 run，但不能把它恢复成运行中。

## WebAgentContextReceipt

`WebAgentContextReceipt` 是 WebAgent 应用证据，不是通用 TaskSpec 或
`OperationReceipt` 的字段集合。schema `abcd-web-agent-context/v1` 固定覆盖：

- `agentIdentity=web-agent`。
- `scope.userWorkspaceKey + scope.workspaceKey`。
- 公共语义的来源、版本、只读标记和资源摘要。
- 可选领域包的 Provider、来源类型、只读标记、revision、包键、SemVer、
  capabilities、scope 和资源摘要。
- 对上述规范化内容生成的 `contextDigest`。

端到端闭环：

```text
已认证 Web 请求
  -> 解析双工作区设置与 Provider 快照
  -> 构建 WebAgentContextReceipt
  -> 写入 Thread Backend trustedContext 与 TaskSpec.contextDigest
  -> OperationScheduler 调度
  -> 静态 Handler Registry 分派
  -> WebAgent Handler 复核 receipt、TaskSpec.scope 与 trustedContext
  -> Planner / application_service
  -> plan、confirm、execute、action-result 和业务回执沿用同一 receipt
```

第一次 `start-request` 建立上下文。后续步骤读取前一个 run 结果中的
`webAgentContextReceipt` 并与当前可信回执比较；公共语义、双工作区、Provider、
包版本、能力或任一资源摘要改变时返回 `OPERATION_CONTEXT_CHANGED`，要求重新规划。
不能只比较包键，也不能中途按最新设置重新加载后继续执行。

回执同时写入 run 顶层结果和面向前端的 `agentAsk` 结果，用于恢复、证据展示和审计。
它不替代用户确认、`OperationReceipt`、`analysisReceipt` 或写入审计。

## 应用工作流

WebAgent 接受以下受控事件：

| `eventType` | 作用 | 关键约束 |
| --- | --- | --- |
| `start-request` | 创建请求、语义匹配和初始计划 | prompt 必填且有长度上限 |
| `update-selection` | 更新当前表、字段、关系或看板选择 | 重新计算选择摘要，旧计划不能直接执行 |
| `confirm-match` | 用户确认匹配候选 | 必须引用前一个 run 和匹配证据 |
| `confirm-action` | 用户确认具体结构化动作 | 必须匹配 `planDigest`、`actionKey` 和动作内容 |
| `action-result` | 报告产品 API 的执行结果 | 必须属于已确认动作，不接受无来源结果 |

应用流程：

```text
用户请求
  -> 候选匹配与确定性规划
  -> 必要时确认匹配
  -> 生成带 digest 的结构化动作草案
  -> 用户确认动作
  -> 前端 Action Executor 调用现有受控产品 API
  -> 前端提交 action-result
  -> WebAgent 验证结果并生成业务回执
```

`web_agent/workflow.py` 只决定业务阶段和允许的下一事件；线程、进程、排队、超时和
取消由通用运行时决定。一个工作流可以产生多个 run，每个 run 仍是独立、可审计的
Operation。

## 结构化动作协议

`recommendedCommands[].action` 是唯一机器执行合同：

- 可执行建议必须携带合法 `action.kind` 和类型化参数。
- 风险、是否写入和确认要求由后端 Action Catalog 决定。
- 用户确认对应明确的 `planDigest + actionKey + action`；模糊或过期确认不能继承。
- 持久写入调用现有受控产品 API，并再次校验作用域、角色、确认和参数。
- `command` 字符串仅供人工复制或说明，前端不得从字符串解析或执行动作。
- 模型不能提交任意 SQL、Python、shell、CLI 字符串、模块路径或函数名。

打开页面等纯客户端动作不必进入 Scheduler；需要后台执行的动作可以另行提交白名单
TaskSpec。任务调度协议与 Agent 动作协议相邻但不等同。

## 安全、一致性与恢复

- WebAgent 身份至少由
  `userWorkspaceKey + workspaceKey + operationKey` 组成。
- 数据库位置和引擎由可信工作区解析器决定，当前业务描述符必须是已注册 DuckDB；Handler 不接受客户端文件路径，SQLite 描述符失败关闭。
- actor 和 role 由服务端已认证会话解析，执行前按动作要求复核。
- run 记录保存经过长度和结构约束的请求（其中包含 Prompt）、digest、状态和业务结果；
  不保存密码、模型密钥、原始导入文件或无界业务明细。
- 相同作用域和 `requestId` 的重试幂等返回原任务；同一请求键对应不同任务或上下文
  时返回冲突。
- 未知执行结果的写入任务不得自动重放；重启恢复时标记失败并
  `requiresReview=true`。
- 取消、超时和当前 Thread Backend 的合作式中断遵循
  [统一任务运行时架构](operation-runtime.md)，WebAgent 不另建状态。
- Provider 冲突、明确选择的包缺失或非法快照失败关闭；普通产品页面仍可展示诊断，
  但不能伪装领域包已激活。

## 架构不变量

- WebAgent 只使用 `/api/web-agent/runs` 和 `/api/web-agent/session`。
- `runKey` 与 `operationKey` 是同一个任务身份的两个投影视图。
- `dashboard_server.py` 不定义 WebAgent Worker 闭包，也不直接管理 WebAgent 子进程。
- `web_agent/runs.py` 不拥有线程池或独立调度状态机。
- `web_agent/resources.py` 是 Skill 资产的唯一显式产品入口；运行时不扫描整个 Skill。
- WebAgent Handler 在执行前校验 receipt、TaskSpec.scope 与 trustedContext 一致。
- plan、confirm、execute、action-result 和恢复会话使用同一
  `WebAgentContextReceipt`。
- 结构化 `action` 是唯一机器执行协议；前端不解析 CLI 文本执行动作。
- 双工作区、角色、确认、幂等、分析定义和回执语义不能被适配器绕过。

## 文档归属

- 本文：WebAgent API、投影、上下文回执、应用工作流、动作协议和适配器。
- [三层 Agent 体系架构](agent-system.md)：三层身份、依赖方向、AI Assistant 所属
  关系，以及 AgentAsk/Operation Runtime 的跨层调用边界。
- [统一任务运行时架构](operation-runtime.md)：TaskSpec、Scheduler、Store、
  Backend、状态、取消、结构化错误和 OperationReceipt。
- [领域增强包架构](domain-enhancement-packs.md)：设置、Provider、快照、生命周期和
  失败关闭边界。
- [领域包格式合同](../reference/web-agent/domain-pack-contract.md)：七文件格式、
  schema、摘要、受限 Patch 和发布合同。
- [WebAgent Skill](../../.agents/skills/web-agent/SKILL.md)：人类可读产品语义、
  模板与内置运行资源入口。
- [CLIAgent 集成参考](../reference/cli/integration.md)：外部 harness 的认证、确认、
  命令与回执边界。
