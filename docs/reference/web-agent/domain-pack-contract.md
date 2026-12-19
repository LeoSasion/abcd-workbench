# ABCD WebAgent 领域包格式合同

文档状态：当前机器格式与未来受控编辑合同。

本文维护领域增强包的七文件格式、schema、摘要和发布约束。设置、Provider、快照、
生命周期与产品边界见[领域增强包架构](../../architecture/domain-enhancement-packs.md)；
WebAgent 上下文闭环见[WebAgent 架构与运行闭环](../../architecture/web-agent.md)。

## 原子七文件结构

一个内置领域包必须同时且只能包含：

```text
<packKey>/
├─ manifest.json
├─ vocabulary.json
├─ guidance.md
├─ entities.json
├─ metrics.json
├─ relationship_recipes.json
└─ analysis_recipes.json
```

目录名必须与 `manifest.json.packKey` 完全一致。七个文件是一个原子版本：不能缺少、
按需省略、单独发布或附带第八个文件。资源必须是普通文件并留在包目录内；符号链接、
Windows junction、目录逃逸、远程 URL、可执行代码、二进制、凭据和业务明细均被
拒绝。

受控模板位于 `.agents/skills/web-agent/templates/domain-pack/`。模板是创建起点，
不是运行时自动补全器；缺失字段或文件仍然失败关闭。

## Manifest v1

`manifest.json` 只允许下列字段：

| 字段 | 约束 |
| --- | --- |
| `schemaVersion` | 必须为整数 `1` |
| `packKey` | 小写字母、数字和短横线；与目录名一致；不能为 `none` |
| `name` | 非空用户名称 |
| `version` | 合法 SemVer，允许合法 prerelease 和 build metadata |
| `description` | 简短用途说明 |
| `sort` | 非负稳定排序值 |
| `capabilities` | 去重并排序的受支持能力键 |
| `resources` | 完整列出六项固定资源名 |

`resources` 必须精确为：

```json
{
  "vocabulary": "vocabulary.json",
  "guidance": "guidance.md",
  "entities": "entities.json",
  "metrics": "metrics.json",
  "relationshipRecipes": "relationship_recipes.json",
  "analysisRecipes": "analysis_recipes.json"
}
```

当前受支持能力：

```text
semantic-vocabulary, agent-guidance, semantic-entities, metric-recipes,
relationship-recipes, analysis-recipes, refund-analysis
```

资源对应的能力必须在 manifest 中声明。包不能自行声明未知能力来扩展执行权限。

## 六项资源 schema

除 `guidance.md` 外，JSON 顶层必须是对象、`schemaVersion` 必须为 `1`，未知字段
被拒绝。

| 资源 | 顶层数据 | 稳定职责 |
| --- | --- | --- |
| `vocabulary.json` | 词组、标签规则、关系别名与候选提示 | 领域词汇和字段语义候选 |
| `guidance.md` | UTF-8 Markdown | 领域证据、判断边界、失败条件和确认点 |
| `entities.json` | `entities[]` | 实体、事实粒度、表术语、字段角色和数据类型要求 |
| `metrics.json` | `metrics[]` | 受限指标配方、输入角色、聚合、格式和解释 |
| `relationship_recipes.json` | `relationshipRecipes[]` | 实体映射、右表过滤、预聚合和连接约束 |
| `analysis_recipes.json` | `analysisRecipes[]` | 意图、实体/关系/指标需求和展示参数 |

稳定键在各自作用域唯一；引用的实体、角色、指标、关系配方和 capability 必须存在。
指标循环依赖、非法数据类型、非法聚合、非法过滤或未知配方类型均被拒绝。包只能使用
核心已经注册的声明式配方，不得携带 SQL、Python、JavaScript、shell、模板执行器或
迁移代码。

`guidance.md` 不是系统命令。它不能覆盖角色、工作区、确认、白名单或安全规则，也
不能要求读取包外资源。

## 字段等价行业模板

`vocabulary.json` 的可选数组 `fieldEquivalences` 最多包含 256 条。每项包含 `platform`、`meaning`、`grain`、`kind`、`roles` 和 `aliases`。后两项各按相同顺序存放两项逻辑名称。`kind` 接受标识、文本、数值、时间。省略此数组的已有包沿用原来的摘要。

建模工作台把七个固定文件按文件名封装在一个 JSON 中导出。导入会逐项核对文件、版本和声明式内容。发布版本单独保存在当前沙盒。导出只包含可分享的语义信息，本地表绑定、人工纠错、样本证据和工作区身份由当前沙盒保存。具体工作流见[关联建模](../../product/relationship-modeling.md)。

## 指标配方

运行时的机器合同是经过 schema、引用和摘要校验的 `metrics.json`。
[服装电商内置包的指标定义](../../../.agents/skills/web-agent/assets/domain-packs/apparel-ecommerce/metrics.json)
提供随包发布的实例。需要支持可执行的外部指标引用时，须先定义版本化 schema 和解析校验规则。

## 加载与校验

加载器必须：

- 限制 manifest、JSON 资源和 guidance 的字节大小。
- 验证 UTF-8、JSON 对象、严格字段、枚举、有限数值和稳定键。
- 验证目录名、七文件集合、包内路径和普通文件属性。
- 验证实体角色、指标引用、关系映射、过滤、预聚合、分析引用和循环依赖。
- 验证配方 capability 已由 manifest 声明。
- 隔离与当前选择无关的单包损坏，同时返回结构化诊断。
- 对明确选择的缺失、损坏、冲突或不兼容包失败关闭，不回退到 `none` 或其他包。

当前上限由 `web_agent/domain_packs.py` 中版本化校验器定义；调用方不得在前端或
CLIAgent 复制一套宽松 schema。

## 摘要合同

校验后的规范化内容生成 SHA-256：

- `manifestDigest`：规范化 manifest 摘要。
- `resourceDigests`：六项资源逐项摘要；`guidance` 按规范化 UTF-8 文本计算。
- `resourceDigest`：完整 `resourceDigests` 对象摘要。
- `packDigest`：`manifestDigest + resourceDigests` 的整包摘要。

Provider 快照 schema 为 `abcd-web-agent-domain-pack/v1`，必须精确包含包摘要字段、
六项已校验资源和 `resourceDigests`。快照还携带：

```text
providerKey, sourceType, readOnly, revision,
scope.userWorkspaceKey, scope.workspaceKey, scopeDigest
```

加载器重新计算并比较来源、scope 和所有摘要。错误包键、其他作用域快照、伪造
Provider 来源、缺失摘要或摘要不一致均返回 Provider 合同错误。Provider 优先级只
决定稳定发现顺序，不能解决同 `packKey` 覆盖；同名冲突必须失败关闭。

## 受限 Patch 与发布合同

本节是未来 WebAgent/CLIAgent 可编辑领域包必须遵守的协议边界，不表示相关界面或
CLI 命令已经交付。当前只配置内置只读 Provider。

编辑只能提交 schema 定义的类型化 Patch，不能自由重写整包 JSON、目录或
manifest。最小请求形态：

```json
{
  "packKey": "example-domain",
  "resource": "metrics",
  "operation": "upsert",
  "itemKey": "gross-sales",
  "expectedRevision": 3,
  "expectedDigest": "sha256:...",
  "changes": {}
}
```

作者应用服务必须按以下顺序执行：

```text
读取当前版本
  -> 应用类型化 Patch
  -> 七文件全包校验
  -> 生成不可变快照与全部摘要
  -> 影响预览
  -> 用户明确确认
  -> 原子发布
  -> 审计与回读验证
```

固定约束：

- Patch 只能修改允许的资源和字段，未知字段失败。
- 请求携带基准 revision 或 digest；并发变化返回冲突，不自动合并或覆盖。
- 发布必须有稳定请求键、明确确认和审计回执。
- 用户包保存于版本化产品数据层，按
  `userWorkspaceKey + workspaceKey` 隔离；不能写入 Git 内置目录。
- 内置包保持只读，只能由 CodingAgent 通过仓库开发与发布流程维护。
- WebAgent 和 CLIAgent 必须调用同一个作者应用服务；不能各自实现文件写入器。
- CLIAgent 只有在 `bi_cli.py --help` 明确暴露相应命令后才可使用，不得直接改文件。

## 版本演进

- 不受支持的 `schemaVersion` 直接拒绝，不能自动改写包或用户资产。
- 新资源、配方类型、操作符或外部契约引用必须先定义 schema 版本、冲突、依赖、
  循环和失败关闭语义。
- 包版本变化与内容摘要变化分别记录；仅改版本不能掩盖相同内容，内容变化也不能在
  不更新来源证据的情况下继续执行。
- 当前 `v1` 严格七文件合同不提供可选文件。

## 文档归属

- 本文：七文件、manifest/resource schema、摘要和受控编辑发布合同。
- [领域增强包架构](../../architecture/domain-enhancement-packs.md)：设置、
  Provider、快照、生命周期和产品边界。
- [WebAgent 架构与运行闭环](../../architecture/web-agent.md)：上下文回执及
  plan-confirm-execute 闭环。
- [WebAgent Skill](../../../.agents/skills/web-agent/SKILL.md)：WebAgent 使用边界、
  模板与内置资源入口。
