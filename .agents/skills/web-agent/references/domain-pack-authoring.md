# 领域增强包编写合同

## 原子结构

一个领域包必须同时且只能提供以下七个文件：

- `manifest.json`
- `guidance.md`
- `vocabulary.json`
- `entities.json`
- `metrics.json`
- `relationship_recipes.json`
- `analysis_recipes.json`

目录名必须与 `manifest.json` 的 `packKey` 完全一致，`schemaVersion` 当前固定为
`1`。`manifest.resources` 必须完整引用六项固定文件名，目录不能出现第八个文件。
资源路径必须留在包目录内，不接受链接、可执行文件、远程 URL、二进制内容、凭据
或业务明细。

## 校验要求

- 所有 JSON 顶层必须是对象，只允许约定字段。
- `entityKey`、`roleKey`、`metricKey`、`recipeKey` 在各自作用域唯一。
- 指标和配方引用的实体、角色与能力必须存在。
- `manifest.json` 声明的资源必须齐全，不能单独发布其中一部分。
- `manifest.version` 必须符合 SemVer 2.0.0；禁止前导零和空的预发布标识，允许合法
  prerelease 与 build metadata。
- 资源对应的 capability 必须由 manifest 明确声明。
- `guidance.md` 只写领域证据、口径边界、失败条件和确认点；不能写可执行命令或越权指令。
- `packKey` 在同一作用域内必须跨 Provider 唯一；同名包不会按 Provider 优先级覆盖。
- Provider 快照必须包含请求的非空 `userWorkspaceKey + workspaceKey` 及
  `scopeDigest`；其他作用域的快照、Provider 存储异常和未知实现异常一律形成诊断并
  失败关闭。

## 受控编辑

未来 WebAgent 或 CLIAgent 的编辑请求应使用类型化 Patch，而不是自由重写整包。建议最小请求包含：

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

应用服务必须按“读取当前版本 → 应用 Patch → 全包校验 → 生成不可变快照与摘要 →
影响预览 → 用户明确确认 → 原子发布 → 审计与回读”执行。版本、摘要或 Provider
同名冲突时停止，不能静默覆盖其他修改。

内置资产当前只由 CodingAgent 在仓库开发流程中维护；CLIAgent 和 WebAgent 不得直接写 `.agents/skills/web-agent/assets/`。
