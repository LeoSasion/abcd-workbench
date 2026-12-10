# ABCD 三层 Agent 体系架构

文档状态：当前稳定产品架构。

更新时间：2026-07-31

本文是三层 Agent 身份、依赖方向、产品触点和共享能力归属的权威产品说明。仓库执行时
必须遵守的保护规则仍以 [AGENTS.md](../../AGENTS.md) 为准；各层的操作细节分别由对应
Skill 和专题文档维护。

## 核心结论

1. ABCD 只有 CodingAgent、CLIAgent 和 WebAgent 三种 Agent 身份。
2. AI Assistant（网页 AI 助手）是 WebAgent 的前端呈现层，不是第四种 Agent。
3. AgentAsk（当前结构合同为 `AgentAskResponse`）是结构化分析结果，不是 Agent。
4. Operation Runtime 是通用任务执行基础设施，不是 Agent，也不是 WebAgent 的别名。
5. 共享 Skill 根、结果合同或运行设施只提供复用，不产生身份或权限继承。

## 三层身份与依赖

| 身份 | 面向对象与入口 | 主要职责 | 允许向下使用 | 明确不拥有 |
| --- | --- | --- | --- | --- |
| CodingAgent | Codex/IDE；`.agents/skills/coding-agent/` | 仓库开发、维护、验证和受控交付 | CLIAgent、WebAgent | 不能绕过下层的认证、确认、作用域和回执合同 |
| CLIAgent | OpenClaw、Pi 等 harness；`.agents/skills/cli-agent/` 与 `bi_cli.py` | 通过受控 CLI 操作产品能力 | WebAgent 的公共业务与语义能力 | CodingAgent 仓库权限、Web API、任意 SQL/代码和密码管理 |
| WebAgent | 网页产品；`.agents/skills/web-agent/`、产品 API 与 `web_agent/` | 网页 AI 工作流、语义上下文、结构化动作和业务回执 | 仅自身的受控产品能力 | CodingAgent、CLIAgent、任意命令执行和密码管理 |

```mermaid
flowchart TB
    classDef agent fill:#EAF5F6,stroke:#26777D,stroke-width:1.5px,color:#143B3E;

    coding["CodingAgent<br/>仓库开发与维护"]:::agent
    cli["CLIAgent<br/>受控 CLI 入口"]:::agent
    web["WebAgent<br/>网页产品 Agent"]:::agent

    coding --> cli
    coding --> web
    cli --> web
```

箭头表示允许的向下依赖方向，不表示信任、认证或权限会自动传递。上层调用下层时，
仍必须遵守下层已有的认证、确认、作用域、白名单和回执合同；下层不能反向调用上层。

## 产品呈现与共享能力

下图只表达生产调用和结果流。为了避免连线遮挡文字，图内不放长说明；精确含义由下方
调用表维护。

```mermaid
flowchart TB
    classDef surface fill:#F7FBFC,stroke:#6B9DA2,stroke-width:1.2px,color:#173B3E;
    classDef web fill:#EAF2FA,stroke:#477CA7,stroke-width:1.2px,color:#17344D;
    classDef shared fill:#F4F1FA,stroke:#7564A6,stroke-width:1.2px,color:#30284F;
    classDef result fill:#FFF7E5,stroke:#B9852C,stroke-width:1.2px,color:#4A3611;
    classDef cli fill:#EEF6F1,stroke:#4C8264,stroke-width:1.2px,color:#244434;

    assistant["AI Assistant<br/>前端呈现"]:::surface
    api["WebAgent API"]:::web
    application["WebAgent 应用工作流"]:::web
    cliAsk["CLIAgent ask"]:::cli
    runtime["Operation Runtime"]:::shared
    handler["WebAgent Handler / Planner"]:::web
    agentAsk["AgentAskResponse"]:::result
    webResult["WebAgent run 结果<br/>供 AI Assistant 展示"]:::surface
    cliResult["CLIAgent 核心 JSON"]:::cli

    assistant --> api
    api --> application
    application --> runtime
    cliAsk --> runtime
    runtime --> handler
    handler --> agentAsk
    agentAsk --> webResult
    agentAsk --> cliResult
```

| 概念或能力 | WebAgent | CLIAgent | CodingAgent |
| --- | --- | --- | --- |
| AI Assistant | WebAgent 的前端呈现与交互适配器 | 不使用 | 不作为生产入口；可以在开发验收中测试 |
| Operation Runtime | 直接提交 durable TaskSpec，支撑 run/session 工作流 | 当前 `bi_cli.py ask` 直接提交 memory TaskSpec | 不维护独立生产入口；只按下层合同间接使用或用于开发、测试 |
| `AgentAskResponse` 核心结果 | 完整生成并写入 WebAgent run 结果 | `ask` 复用核心结构并输出 JSON | 不维护独立生产实现 |
| 字面量 `run.result.agentAsk` 信封 | WebAgent API 专有，供 AI Assistant 消费 | 不使用 | 不使用 |

Operation Runtime 只理解 TaskSpec、调度、状态、超时、取消、Backend、Store 和运行回执，
不会解释 AgentAsk、Prompt、领域包、会话或业务动作。AgentAsk 由 WebAgent 的
Handler/Planner 生成；共享的是结果合同，不是 WebAgent 的身份和权限。

当前不能因为 `bi_cli.py ask` 已接入 Operation Runtime，就推断所有 CLI 命令都已经
迁入该运行设施。每个入口是否接入必须以代码和对应专题文档为准。

## 文档分工

- 本文：三层身份、依赖方向、AI Assistant 所属关系，以及 AgentAsk/Operation Runtime
  的跨层调用边界。
- [WebAgent 架构与运行闭环](web-agent.md)：WebAgent API、run/session、上下文回执、
  应用工作流、结构化动作和恢复。
- [统一任务运行时架构](operation-runtime.md)：TaskSpec、Scheduler、Store、Backend、
  状态、错误和 OperationReceipt。
- [CLIAgent 集成与维护参考](../reference/cli/integration.md)：外部 harness 的认证、
  秘密注入、CLI 回执和测试边界。
- [领域增强包架构](domain-enhancement-packs.md)：WebAgent 领域资源、Provider、快照、
  设置和生命周期。
- [三层 Skills](../README.md#三层-agent-skills)：各身份的人类可读操作合同与资源入口。
