# ABCD 领域增强包架构

文档状态：当前稳定架构契约。

本文定义通用分析核心与 WebAgent 可插拔领域知识之间的边界，只维护设置、
Provider、不可变快照、生命周期和失败关闭不变量。七文件、schema、摘要和未来受控
编辑协议见[领域包格式合同](../reference/web-agent/domain-pack-contract.md)；
`WebAgentContextReceipt` 的端到端闭环只在
[WebAgent 架构与运行闭环](web-agent.md)维护。

## 固定边界

1. 产品正式名称为“领域增强包”，属于 WebAgent 的公共业务语义资源。
2. 内置服装电商包键为 `apparel-ecommerce`，但系统默认值为 `none`。
3. 设置采用 `global/user/workspace` 三层；每层至多选择一个包。
4. 用户层和沙盒层支持“继承”和“无”；全局层不提供“继承”。
5. “继承”表示删除本层覆盖，不是持久化包键；“无”持久化为 `none` 并终止父层
   回退。
6. 内置包只从 `.agents/skills/web-agent/assets/domain-packs/` 发现，前端不维护
   固定包列表，也不加载旧目录。
7. 包只包含声明式 JSON/Markdown，不能执行代码、SQL、命令或网络请求。
8. 包不能绑定当前沙盒的表键、字段 ID、关系 ID、看板键、行数或运行快照。
9. 包只提供候选、配方和业务证据；schema、权限、确认、白名单执行、回执和审计仍由
   产品核心拥有。
10. 当前只配置内置只读 Provider。工作区可编辑 Provider 是扩展点，不是已交付能力。

## 产品资源边界

| 概念 | 归属 | 作用 |
| --- | --- | --- |
| 领域增强包 | WebAgent 业务资源 | 词汇、判断边界、能力和声明式配方 |
| Provider | WebAgent 资源适配边界 | 按双工作区列出或解析不可变快照 |
| `WebAgentContextReceipt` | WebAgent 应用证据 | 锁定一次工作流实际使用的语义、scope 和包快照 |
| 用户语义模型 | 产品数据 | 当前表、字段、关系、指标和人工业务知识 |
| 核心编译器 | 通用执行层 | 将已验证定义编译为结构化白名单动作 |

`.agents/skills/web-agent/` 保存人类可读规范、模板和声明式资源，Python/TypeScript
实现仍位于产品源码。WebAgent 产品代码只通过 `web_agent/resources.py` 加载白名单
`assets`，不会注入整个 Skill。

三层 Agent 如何复用这些资源及其权限方向见
[三层 Agent 体系架构](agent-system.md)，本文不重复维护身份关系。

## 设计不变量

- **核心中立**：选择“无”后，导入、字段画像、关系、公式、视图、看板和通用 AI
  受控动作仍可用。
- **双工作区隔离**：每次解析都携带 `userWorkspaceKey + workspaceKey`，不得按
  进程全局状态猜测。
- **单一语义来源**：公共语义和领域包归 WebAgent，上层不维护副本。
- **声明式扩展**：包只能使用核心已注册的 schema、配方和 capability。
- **动态绑定**：包描述角色和需求，运行时才绑定当前用户资产。
- **快照执行**：一次规划及后续确认、执行和验证锁定同一 Provider 快照。
- **故障隔离**：无关损坏包不阻止其他包发现；明确选择的损坏包失败关闭。
- **来源可追溯**：包参与生成的动作和资产记录 Provider、版本、摘要和配方来源。

当前非目标包括：在线市场、远程下载或自动更新；第三方代码执行；按字段猜测后静默
切换包；同层多包；绕过确认自动写入资产；恢复暂停中的 ERP、API 或 database
connector；跨用户工作区共享资产；为 CLIAgent/CodingAgent 建立专属领域副本。

## 设置继承层级

| 内部 scope | 界面名称 | 父层 |
| --- | --- | --- |
| `global` | 全局设置 | 系统默认 |
| `user` | 用户设置 | 全局设置 |
| `workspace` | 沙盒设置 | 用户设置，再到全局设置 |

设置键为 `domainEnhancementPackKey`：

| 状态 | 持久化形式 | 语义 |
| --- | --- | --- |
| 选择包 | 例如 `apparel-ecommerce` | 本层显式选择 |
| 无 | `none` | 显式关闭并终止父层回退 |
| 继承 | 本层不存在该键 | 继续解析父层；仅用户和沙盒层 |
| 系统默认 | 代码默认值 | 全局层无覆盖时使用 |

`inherit` 只允许作为前端控件值，不能写入数据库。有效值按系统默认、全局、用户、
沙盒顺序覆盖；`none` 与普通包键具有相同优先级。

创建语义：

- 新安装系统默认值为 `none`。
- 新用户工作区和 blank 沙盒显式记录 `none`，不能默认启用行业包。
- clone 沙盒把来源当时的有效值写成目标沙盒显式值。
- 历史数据只通过幂等迁移处理，不改变新建语义。

## “无”的语义

选择 `none` 时不加载领域 vocabulary、guidance、capability 或专项配方，也不按字段
猜测并临时恢复领域包。

仍然保留：

- 通用系统提示、安全规则、白名单动作和用户确认。
- 通用 `base` 词汇、数据类型和字段画像。
- 当前沙盒人工保存的语义、业务知识、关系、指标和公式。
- 模型依据当前问题、表结构和人工资产进行原生判断。
- 通用导入、建模、查询、视图和看板。

因此，“无”不是关闭 AI，也不是清空语义层。切换设置不会删除包曾参与创建的资产。

## Provider 与不可变快照

`web_agent/domain_packs.py` 定义 `WebAgentDomainPackProvider`：

- `list_snapshots(scope)`：列出当前双工作区可见快照和诊断。
- `resolve_snapshot(pack_key, scope)`：解析一个明确选择的包。
- Provider 声明稳定 `providerKey/sourceType/readOnly/priority`。
- Provider 由受信任的作用域感知工厂构造，不能从进程全局猜数据库或工作区。

当前 `DirectoryWebAgentDomainPackProvider` 只读内置目录，`sourceType=builtin`、
`readOnly=true`。priority 仅决定稳定发现顺序；同一作用域中两个 Provider 返回相同
`packKey` 时产生 `DOMAIN_PACK_KEY_CONFLICT`，不得选“优先级更高”的覆盖。

Provider 返回已校验的不可变快照，而不是后续仍可变化的路径引用。快照覆盖：

- 包身份、SemVer、能力和 manifest 摘要。
- Provider 来源、只读标记和 revision。
- 完整双工作区 scope 及 `scopeDigest`。
- 六项规范化资源、逐项摘要和整包摘要。

消费者再次复核来源、精确 scope 和摘要。错误包键、其他作用域快照、伪造来源、
缺失摘要或摘要不一致按 Provider 无效处理。详细字段和摘要算法见
[领域包格式合同](../reference/web-agent/domain-pack-contract.md)。

关联建模另提供范围限定为字段等价别名的用户模板。用户在沙盒中预览、发布、导入与绑定。已发布版本遵循七文件格式，模板条目通过词汇 schema 校验。业务模板的私有经验版本保存在对应沙盒中，关系和公式通过业务模板预演复用，只有字段别名进入七文件模板。应用入口见[关联建模](../product/relationship-modeling.md)。

未来工作区 Provider 必须实现同一合同，并将用户包保存在双工作区隔离、版本化的
产品数据层；不得直接改写内置 Git 资源。当前扩展点不能表述为已经交付的 Web 编辑
或 CLIAgent 编辑能力。

## 解析与失败关闭

每次 WebAgent 请求：

1. 已认证适配器解析双工作区与三层设置。
2. `web_agent/resources.py` 加载只读公共语义。
3. Provider 按明确选择解析快照；`none` 不解析领域包，回执中的 `domainPack` 为
   `null`。
4. `web_agent/context.py` 构建上下文回执并锁定本次工作流。

后续 plan-confirm-execute 闭环、上下文 digest 比较和运行回执归
[WebAgent 架构与运行闭环](web-agent.md)维护，本文不重复。

诊断至少区分：

```text
非法 key、缺失、包无效、Provider 合同无效、作用域不一致、
Provider 执行失败、同名冲突
```

与当前选择无关的单包损坏可以隔离并继续列出其他有效包；明确选择的包不可用时，
WebAgent 规划失败。普通产品页面可以继续访问并展示诊断，但不能把基础模式伪装为
领域包已激活。

## 前端设置

设置控件必须：

- 从后端动态包列表生成选项。
- 全局层显示“无”和有效包；用户、沙盒层再显示“继承”。
- “继承”同时显示父层当前有效名称。
- 显示当前有效值、来源、覆盖层和不可用诊断。
- 不把 `inherit` 写入 API，只在用户保存本层设置后持久化。
- 保存前展示停用、切换、升级、缺失和人工修改影响。

选择包本身不会创建字段、关系、指标或看板，也不会改写数据源；它只影响后续语义
匹配、领域资料和 capability 门控。

## 资产来源与生命周期

包参与生成的关系、附加字段、公式指标、视图、仪表盘和组件保存
`领域增强来源JSON`。来源至少记录包键、名称、版本、Provider、整包及资源摘要、
资源类型、配方键、capability、首次应用时间和修改状态。

人工编辑保留原来源并标记 `state=modified`，不能在后续保存时静默恢复
`active`。

`GET /api/domain-enhancement-impact` 是只读影响预览，按当前双工作区将相关资产归为：

- `current`：版本和摘要一致。
- `upgrade-available`：版本或摘要变化。
- `inactive`：设置为 `none` 或其他包。
- `missing`：来源包缺失或损坏。

影响预览不自动删除、覆盖或迁移资产。停用或切换后，已有资产继续按自身定义运行。
存在依赖时先按[备份恢复](../runbooks/backup-restore.md)保护数据库和部署版本。

## 动态绑定与指标事实

运行时按当前人工语义、已验证关系、字段别名、字段画像、数据类型、事实粒度和时间
范围绑定包角色。存在多组合理绑定时必须由用户确认；配方只能生成结构化候选，不能
提供最终 SQL、任意命令或可执行代码。

领域指标的运行时机器合同是经过校验的 `metrics.json`。指标定义、校验规则及内置包
示例见[领域包格式合同](../reference/web-agent/domain-pack-contract.md#指标配方)。

## 回归不变量

- 不同用户工作区和沙盒可同时解析不同有效值，并发请求不串包。
- 缺失、损坏或冲突包不会被替换成默认包、父层包或其他同名包。
- `none` 只加载通用语义，领域 capability 关闭，已保存人工资产仍可用。
- Provider 每次收到完整 scope；快照必须回显同一 scope 和摘要。
- 规划后的确认、执行和结果不得跨上下文快照。
- 内置包只从正式目录发现，不存在旧目录 fallback、符号链接或双写。
- 内置 Provider 保持只读；未来工作区 Provider 不能改变内置资源。
- 包内没有可执行代码、凭据或远程加载地址。
- 所有格式、引用、摘要和受限发布校验以
  [领域包格式合同](../reference/web-agent/domain-pack-contract.md)为准。

## 文档归属

- 本文：领域增强包设置、Provider、快照、生命周期和失败关闭不变量。
- [三层 Agent 体系架构](agent-system.md)：三层身份、向下依赖和公共业务资源的复用
  边界。
- [领域包格式合同](../reference/web-agent/domain-pack-contract.md)：七文件、
  schema、摘要和受限发布协议。
- [WebAgent 架构与运行闭环](web-agent.md)：上下文回执、API 和应用工作流。
- [WebAgent Skill](../../.agents/skills/web-agent/SKILL.md)：人类可读产品语义、
  模板和内置资源入口。
- [产品总纲](../product/scope.md)：已经交付的用户能力和非目标。
- [产品路线图](../product/roadmap.md)：仅维护用户已授权的正式目标。
