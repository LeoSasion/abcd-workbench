# CLI：用户工作区、沙盒与认证

更新时间：2026-08-31

返回 [CLI 集成与维护参考](integration.md)。工作区的隔离、角色和生命周期不变量见 [用户工作区与沙盒工作区](../../architecture/workspaces.md)。

## 调用与认证规则

面向产品工作区的所有 `bi_cli.py` 调用都应通过全局 `--workspace <workspace-key>` 显式选择当前沙盒；不得依赖默认工作区、已注册数据库的 `--db` 路径或上一次调用的状态推断目标。注册路径和等价文件别名仍需反查双工作区并逐次认证；开发者控制的 `tmp/` DuckDB 副本是单独的测试边界，见 [CLI 集成与维护参考](integration.md#开发与测试边界)。

受密码保护的用户工作区及其沙盒还必须在**每次调用**中加入全局 `--auth-password-stdin`。该参数必须位于子命令之前，宿主通过 stdin 第一行提供当前用户工作区的正确密码：

```powershell
python bi_cli.py --workspace <workspace-key> --auth-password-stdin --json status
```

每次 CLI 调用都是独立认证；成功调用不会建立可供后续命令复用的 CLI 会话。密码不得进入命令参数、环境变量、Prompt、JSON、日志或审计详情。普通沙盒继承所属用户工作区的密码门禁，不单独设置密码。

## 查看与创建

以下命令中的 `--workspace <current-workspace-key>` 是当前调用的认证与作用域上下文；创建新用户工作区时，它不是新工作区的键。

```powershell
python bi_cli.py --workspace <current-workspace-key> --json list-user-workspaces --status all
python bi_cli.py --workspace <current-workspace-key> --json list-workspaces --user-workspace <user-workspace-key> --status all
python bi_cli.py --workspace <current-workspace-key> --json create-user-workspace --name "销售二部"
python bi_cli.py --workspace <current-workspace-key> --json create-user-workspace --name "销售二部" --password-stdin
python bi_cli.py --workspace <current-workspace-key> --json create-user-workspace --name "销售二部" --no-password
python bi_cli.py --workspace <current-workspace-key> --json create-workspace --name "退款分析" --mode clone --source-workspace <source-workspace-key> --user-workspace <user-workspace-key>
python bi_cli.py --workspace <current-workspace-key> --json create-workspace --name "退款分析" --mode clone --source-workspace <source-workspace-key> --user-workspace <user-workspace-key> --request-key <stable-request-key> --yes
```

`create-workspace` 第一条只输出 dry-run，第二条才执行。列表可用 `active`、`archived` 或 `all` 过滤；回执同时给出 `isDefault`、`canArchive`、`canRestore`、`canDelete`、`purgeAfter` 与 `blockingReasons`，用于在提交前解释当前门禁。用户工作区的 `canDelete` 固定为 `false`，因为 CLIAgent 不具备永久删除用户工作区的权限。

新用户工作区的首个沙盒以及 `blank`、`clone` 创建结果均为 DuckDB；CLIAgent 不迁移或打开 SQLite 业务库。存储事实以 [工作区模型](../../architecture/workspaces.md#存储边界) 为准。

`blank` 只复制数据库结构，并使用“无”领域增强；`clone` 复制来源数据、定义、看板和有效领域选择。来源与目标沙盒必须属于同一用户工作区；用户意图不能确定空白还是复制时才询问该选择。沙盒继承父级密码，不单独设置密码。

显示名可改，键、数据库路径和双作用域不变；两种改名都默认只预览：

```powershell
python bi_cli.py --json rename-user-workspace <user-workspace-key> --name "华东区"
python bi_cli.py --json rename-user-workspace <user-workspace-key> --name "华东区" --yes --request-key <stable-request-key>
python bi_cli.py --json rename-workspace <workspace-key> --name "退款专项"
python bi_cli.py --json rename-workspace <workspace-key> --name "退款专项" --yes --request-key <stable-request-key>
```

不带 `--password-stdin` 或 `--no-password` 的创建命令只用于交互终端，并会主动询问是否设置密码。非交互调用必须在两者中明确选择一个。

如果当前调用上下文已受密码保护，还要加入 `--auth-password-stdin`。当同一次调用既验证当前工作区又用 `--password-stdin` 设置新用户工作区密码时，stdin 第一行是当前用户工作区密码，第二行是新密码。

## 归档、恢复与永久删除

归档、恢复和永久删除默认只预览；执行时增加 `--yes`。全局 `--workspace` 指向当前可访问的活跃沙盒，位置参数才是待操作对象：

```powershell
python bi_cli.py --workspace <active-workspace-key> --json archive-workspace <target-workspace-key>
python bi_cli.py --workspace <active-workspace-key> --json archive-workspace <target-workspace-key> --yes
python bi_cli.py --workspace <active-workspace-key> --json restore-workspace <target-workspace-key> --yes
python bi_cli.py --workspace <active-workspace-key> --json delete-workspace <target-workspace-key> --yes --confirm-name "<target-current-full-name>"
```

归档当前沙盒前必须先切换到同一用户工作区中的其他活跃沙盒。彻底删除只允许 `owner`，对象必须已归档，并同时提供 `--yes` 与和对象当前完整名称完全一致的 `--confirm-name`。确认缺失、使用工作区键、名称不完整、大小写或空白不一致都会拒绝，且不会创建删除意图或恢复点。重试未知结果时复用原 `requestKey` 和同一个确认名称。

用户工作区也可归档和恢复，但 CLIAgent 不提供用户工作区永久删除：

```powershell
python bi_cli.py --json archive-user-workspace <user-workspace-key>
python bi_cli.py --json archive-user-workspace <user-workspace-key> --yes --request-key <stable-request-key>
python bi_cli.py --json restore-user-workspace <user-workspace-key> --yes --request-key <stable-request-key>
```

本仓库 8765 在线时，上述创建、归档、恢复和沙盒永久删除由 `bi_cli.py` 发布到服务所有的耐久生命周期队列；外部 Agent 仍只调用 CLI，不调用 Web API。服务离线时由 CLI 持相同跨进程锁执行。任何等待超时都应保留并重用原 `requestKey`，不得换 key 猜测重试。

## 恢复点

恢复点读取与手动创建同样受用户工作区密码和沙盒双作用域约束：

```powershell
python bi_cli.py --json list-workspace-snapshots <workspace-key> --status all
python bi_cli.py --json verify-workspace-snapshot <workspace-key> <snapshot-key>
python bi_cli.py --json create-workspace-snapshot <workspace-key> --label "季度结账前"
python bi_cli.py --json create-workspace-snapshot <workspace-key> --label "季度结账前" --yes --request-key <stable-request-key>
```

创建默认只预览，执行后必须返回 `status=ready` 与清单摘要。CLI 不提供原地覆盖恢复；产品恢复语义始终是从可信恢复点创建新的同级沙盒。

## CodingAgent 专用密码维护

Agent 侧的密码修改、清除和遗忘恢复只属于 CodingAgent。CLIAgent 的 `bi_cli.py` 不提供这些命令，WebAgent 也没有密码动作；宿主收到相关请求时必须停止并交回 CodingAgent owner。前端中已认证的人类 `owner` 修改本人工作区密码属于用户操作，不是 Agent 权限。

CodingAgent 维护入口默认只预览。用户明确授权执行后，必须先停止本仓库 8765 服务并确保端口空闲；成功后重新启动服务，使旧会话失效：

```powershell
python scripts/coding_agent_manage_user_workspace_password.py <user-workspace-key>
python scripts/coding_agent_manage_user_workspace_password.py <user-workspace-key> --yes
python scripts/coding_agent_manage_user_workspace_password.py <user-workspace-key> --password-stdin --yes --json
python scripts/coding_agent_manage_user_workspace_password.py <user-workspace-key> --clear --yes --json
```

交互修改会隐藏并重复确认新密码；非交互修改从 stdin 读取一行新密码。CodingAgent 恢复不要求旧密码，但必须留下 `source=coding-agent` 审计；历史 `source=ide-work` 审计保持原样。密码不写入环境变量、文档、参数、Prompt 或日志。

## 验证

工作区实现变化后运行：

```powershell
python scripts/regression_workspace_registry.py
python scripts/regression_workspace_request_scope.py
python scripts/regression_workspace_http_roles.py
node scripts/regression_frontend_workspace_scope.mjs
python bi_cli.py --workspace <workspace-key> --json validate-config
```

备份必须同时覆盖注册表和全部沙盒数据库，见 [本地备份与恢复](../../runbooks/backup-restore.md)；验证分层见 [质量检查](../../quality/checks.md)。
