# 业务上下文归属

| 内容 | 权威位置 | 运行方式 |
|---|---|---|
| 公共字段词汇 | `assets/core/semantic_vocabulary.json` | 所有工作区可读取，不自动启用行业包 |
| 内置领域增强包 | `assets/domain-packs/<packKey>/` | 工作区明确选择后只读加载 |
| 内置领域包 Provider | `web_agent/domain_packs.py` 登记的只读 Provider | 返回已校验快照，不允许工作区写回 Git 资产 |
| 用户创建的领域包 | 未来的产品版本化存储与工作区 Provider | WebAgent/CLIAgent 通过受控应用服务编辑 |
| WebAgent 上下文回执 | WebAgent run 结果 | 锁定公共语义、双工作区、Provider 与领域包摘要 |
| 用户语义、指标、关系、看板 | 当前用户工作区的产品数据 | 按 `userWorkspaceKey` 与 `workspaceKey` 隔离 |
| 沙盒业务数据 | 沙盒数据库 | 继承所属用户工作区门禁 |
| 凭据、密码、模型 Key | 专用凭据或工作区注册存储 | 不进入 Skill、领域包或 Prompt |
| 产品执行代码 | 仓库正常源码目录 | 不迁入 `.agents/skills/web-agent` |

领域包只表达可复用的业务语义和分析约束。实时业务数字、客户名称、私有枚举、连接信息和操作回执都不属于内置包。

Provider、作用域和上下文回执属于产品代码与运行记录，不写入领域包七文件。包内
`manifest.json` 也不能伪造 `providerKey`、`sourceType`、`readOnly` 或运行作用域。
