# ABCD 统一任务运行时架构

文档状态：当前稳定架构契约。

本文只定义通用 Operation Runtime：`TaskSpec`、`OperationScheduler`、
`OperationStore`、`ExecutionBackend`、状态机、结构化错误和
`OperationReceipt`。它是受控任务可复用的执行设施，不拥有 Prompt、领域包、Agent
会话、业务工作流、结构化动作或业务回执。

谁可以调用该设施以及它与 AgentAsk 的关系见
[三层 Agent 体系架构](agent-system.md)。WebAgent 的 API、run/session 投影、
上下文回执、工作流和动作合同见 [WebAgent 架构与运行闭环](web-agent.md)。
领域增强资源见 [领域增强包架构](domain-enhancement-packs.md)。

## 边界与原则

| 组件 | 拥有 | 不拥有 |
| --- | --- | --- |
| `operation_runtime.py` | TaskSpec、Scheduler、Store/Backend 接口、状态、超时、取消、OperationReceipt | 应用 Prompt、语义、领域规则和业务动作 |
| `operation_handlers.py` | 静态 Handler Registry 和受控装配 | 动态模块发现、模型指定函数、任意命令 |
| `operation_worker.py` | 有界 IPC、受控子进程执行和结果传回 | Agent 工作流、Prompt、SQL 或业务分支 |
| 应用适配器 | 可信身份与作用域解析、应用上下文、TaskSpec 构造 | 另一套任务状态机 |

核心原则：

1. 只有 Scheduler 可以驱动任务状态；Store 保存状态，Backend 承载执行，Handler
   返回业务结果。
2. 调度器只理解信封、作用域、幂等、截止时间、取消、并发和执行后端，不理解具体
   业务。
3. 统一协议不等于统一物理队列。短任务、后台任务和需要硬终止的任务可以选择不同
   Backend。
4. 只有已经明确接入 Operation Runtime 的入口才使用本合同。当前
   `bi_cli.py ask` 是已接入示例，不能由此推断全部 CLI 命令都已迁入。
5. 未知任务、非法作用域、过期上下文、超时和无法验证的写入结果失败关闭。

## TaskSpec

当前 schema 为 `abcd-operation-task/v1`：

```json
{
  "schema": "abcd-operation-task/v1",
  "operationKey": "operation_xxx",
  "kind": "application.task-kind",
  "scope": {
    "userWorkspaceKey": "user-main",
    "workspaceKey": "main",
    "actor": "local-owner",
    "role": "owner"
  },
  "payload": {},
  "timeoutSeconds": 120,
  "backendPolicy": "process",
  "persistencePolicy": "durable",
  "requestId": "client-idempotency-key",
  "contextDigest": "sha256:..."
}
```

稳定约束：

- `scope` 必须同时包含非空 `userWorkspaceKey` 和 `workspaceKey`。
- `operationKey` 在双工作区作用域内唯一；相同 key 可以存在于不同沙盒。
- `requestId` 用于作用域内幂等提交。相同请求键对应不同任务或上下文时返回冲突。
- `kind` 只能映射到静态白名单 Handler；payload 不能携带模块路径、函数、SQL、
  shell 或 Worker 启动参数。
- `actor`、`role`、数据库位置和可信应用上下文由适配器解析，不能直接信任客户端
  payload。
- `timeoutSeconds` 必须大于零。
- `backendPolicy` 只接受已注册的 `inline/thread/process`。
- `persistencePolicy` 只接受已配置的 `memory/durable`。
- `contextDigest` 是运行时不解释的不透明冻结证据。应用提供摘要算法；Backend 在任务
  开始前按受信任上下文复核，变化时返回 `OPERATION_CONTEXT_CHANGED`。

## 状态机

统一状态：

```text
queued -> running -> succeeded
                  -> failed
                  -> timed-out
        -> canceling -> canceled
```

- `succeeded/failed/canceled/timed-out` 是不可逆终态。
- 重复取消返回当前回执；不会把已完成任务改为失败。
- 排队任务可以直接取消。同步 HTTP 读取由[请求队列](../../read_queue.py)按已认证主体、角色和双层工作区登记。等待工作区锁和用户工作区生命周期期间检查取消与剩余预算。取得锁后再核对权限、作用域和数据路径。超时或已取消的排队请求不进入业务查询。批量聚合逐项保留回执。若工作区锁先于读取预算超时，HTTP 仍返回 `503 WORKSPACE_OPERATION_LOCK_TIMEOUT`，按原号可查到 `timed-out`，执行耗时为零。
- 同一用户工作区的不同沙盒中，表查询和经营复盘可共享用户级读锁。每个沙盒仍独占自身的操作锁。用户级写锁独占，写请求排队后停止接纳新的共享读取，避免归档和恢复长期等待。
- 查询或取消请求可能先于操作登记到达。尚无回执时的 `pendingRegistration` 只表示待登记，`cancelAccepted` 只表示已接收取消请求。没有对应终态时不能推定任务已取消。
- 运行中任务先进入 `canceling`。在不可安全中断的最小写入临界区内，只记录取消请求，
  等待受控提交或回滚完成。
- Scheduler 统一计算截止时间。Backend 可以有更短的进程或网络等待，但最终必须映射
  到统一状态或结构化错误。

持久任务可以保存按序递增的通用事件：

```text
queued, started, progress, cancel-requested, succeeded, failed, timed-out, canceled
```

事件只是诊断时间线，不是第二份状态权威。短任务可以只返回最终回执，不强制写事件。

## OperationReceipt

当前 schema 为 `abcd-operation-receipt/v1`。稳定字段：

```text
schema, operationKey, userWorkspaceKey, workspaceKey, scope, kind, status,
stage, progress, message, queuedAt, startedAt, finishedAt, durationMs,
timeoutSeconds, requestId, cancelRequested, cancelable, error, result
```

同步查询的内存回执另含 `queueMs` 和 `totalMs`。从登记开始至启动执行的时间为排队时间，`durationMs` 记录执行时间，总耗时到终态或当前采样时刻为止。未启动就取消或超时的读取，执行耗时为零。这些时间不含送达、首次身份核对和网络回传。

持久化 WebAgent 任务从入队时间计算超时。新记录的时间戳保留微秒，避免因整秒取整而提前判定超时。已有整秒时间戳仍按原值读取。

示例：

```json
{
  "schema": "abcd-operation-receipt/v1",
  "operationKey": "operation_xxx",
  "kind": "application.task-kind",
  "scope": {
    "userWorkspaceKey": "user-main",
    "workspaceKey": "main"
  },
  "status": "running",
  "stage": "processing",
  "progress": 35,
  "message": "正在处理",
  "queuedAt": "",
  "startedAt": "",
  "finishedAt": null,
  "durationMs": 0,
  "timeoutSeconds": 120,
  "cancelRequested": false,
  "cancelable": true,
  "error": null,
  "result": {}
}
```

`OperationReceipt` 只回答任务是否排队、运行、超时、取消或失败。应用业务回执可以
放在 `result` 中，但不能复用 Scheduler 状态。例如，任务成功不自动证明数值已经
独立对账；业务定义已验证也不是运行状态。

结果必须有大小上限。大型表格、文件或审计明细保存为受控资产或持久记录，回执只
返回引用和摘要。

## 结构化错误

统一结构：

```json
{
  "code": "OPERATION_TIMED_OUT",
  "message": "任务超时，已停止执行",
  "retryable": true,
  "requiresReview": false,
  "details": {}
}
```

稳定通用错误码：

| 错误码 | 语义 |
| --- | --- |
| `OPERATION_INVALID` | TaskSpec、作用域、Handler 或策略无效 |
| `OPERATION_CONFLICT` | 幂等键、任务状态或运行时状态冲突 |
| `OPERATION_CONTEXT_CHANGED` | 排队或执行前可信上下文已变化 |
| `OPERATION_NOT_FOUND` | 当前双工作区内不存在该任务 |
| `OPERATION_CANCELED` | 任务已取消 |
| `OPERATION_TIMED_OUT` | 超出 Scheduler 截止时间 |
| `OPERATION_FAILED` | 未分类执行失败的稳定兜底 |

错误码是机器协议，用户文案可以调整。写入任务在进程中断后无法证明最终结果时必须
设置 `requiresReview=true`，不能猜测成功或自动重放。应用专属错误码由对应应用文档
维护；WebAgent 错误见[WebAgent 架构与运行闭环](web-agent.md)。

## OperationScheduler

Scheduler 是统一生命周期门面：

- `submit(task_spec, *, dispatch=False)`：校验 TaskSpec，选择 Store，按请求键幂等创建，并
  可分派执行。
- `dispatch(user_workspace_key, workspace_key, operation_key)`：解析静态 Handler 和允许的
  Backend 后启动。
- `get(user_workspace_key, workspace_key, operation_key)`：读取当前作用域任务。
- `cancel(user_workspace_key, workspace_key, operation_key)`：幂等请求取消并通知 Backend。
- `wait(user_workspace_key, workspace_key, operation_key, *, timeout=None)`：供同步适配器
  等待终态。
- `events(user_workspace_key, workspace_key, operation_key, *, after_sequence=0)`：读取增量
  诊断事件。
- `recover()`：恢复或失败关闭持久任务。
- `prune()`：按 Store 策略清理终态任务和事件。
- `shutdown(wait=True)`：停止接收新任务并关闭 Backend。

所有查询、取消和等待都按
`userWorkspaceKey + workspaceKey + operationKey` 定位。operationKey 不是全局
查询凭据。Scheduler 不接受任意回调闭包作为公开协议，只接收白名单
`kind + payload`。

## OperationStore

Store 负责：

- 按双工作区身份保存 TaskSpec、状态、结果、错误和事件。
- 原子执行状态迁移，拒绝非法终态反转。
- 按 `requestId` 实现作用域内幂等。
- 向 Scheduler 提供 `OperationContext`，不自行选择或启动 Backend。

两种策略：

- Memory Store：有界内存和短期保留，适合客户端同步等待的短任务。
- Durable Store：持久保存长任务、事件和恢复证据；具体表结构和查询投影属于接入
  应用，不在通用运行时中定义。

重启时，未完成的只读任务可以按明确策略失败为可重试或重新提交；中断的写入任务
必须失败关闭并要求人工复核。

## ExecutionBackend

Backend 只负责执行承载：

| Backend | 用途 | 取消边界 |
| --- | --- | --- |
| Inline | 短、确定性、快速返回的受控任务 | 通过 OperationContext 合作式检查 |
| Thread | 有界后台任务，且所有阻塞点可控 | 合作式取消；线程不能安全强杀 |
| Process | LLM、文件解析或其他可能阻塞的任务 | terminate，宽限期后 kill，并收集有界诊断 |

Process Backend 只启动固定的 `operation_worker.py`，通过受控 IPC 传递有限
TaskSpec 和可信上下文。Backend 不理解业务结果，只把 Handler 返回值或结构化异常
交给 Scheduler。

当前不建设 Celery、Redis、RabbitMQ、分布式队列、远程 Worker 集群或模型指定
执行器。

## Handler 与 OperationContext

静态 Handler Registry 为每个 `kind` 声明允许的 Backend、持久化策略、payload
schema、默认超时、所需角色、确认要求和结果约束。应用任务必须在自己的模块拥有
定义和校验；注册到通用 Registry 不会把业务语义转移给 Operation Runtime。

Handler 只通过 `OperationContext` 感知运行时：

- 检查取消和截止时间。
- 报告 `stage/progress/message/data`。
- 注册或中断受控工作区数据库连接。
- 进入和退出最小不可取消临界区。
- 读取冻结后的 scope、角色和上下文摘要。

Context 不暴露 Store、线程池或子进程对象。

## 文档归属

- 本文：通用 TaskSpec、Scheduler、Store、Backend、状态、错误和
  OperationReceipt。
- [三层 Agent 体系架构](agent-system.md)：允许的直接调用方和 AgentAsk 结果合同。
- [WebAgent 架构与运行闭环](web-agent.md)：WebAgent API、run/session 投影、
  `WebAgentContextReceipt`、动作和业务工作流。
- [领域增强包架构](domain-enhancement-packs.md)：Provider、scope、不可变快照和
  生命周期。
- [文档索引](../README.md)：权威文档导航与事实归属。
