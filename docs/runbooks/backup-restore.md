# 本地备份与恢复

更新时间：2026-12-26

Git 只保存代码、脚本和文档，不保存业务数据库、工作区注册表、源数据、导出和临时文件。备份包可能包含业务明细、凭据或密码哈希，不得提交或公开分享。

## 先区分恢复点与整套备份

网页“工作区 -> 恢复点”用于单个沙盒的短链路数据保护：

- 可以为当前沙盒手动创建并校验恢复点。
- 覆盖导入、文件连接器替换整表、会改写已有行的覆盖或补空合并、应用配置、删除数据源、清理达人来源表和永久删除单个沙盒会先自动创建恢复点；创建或校验失败时原操作不执行。
- 恢复只会在同一用户工作区下创建新的同级沙盒，不覆盖当前或来源沙盒。
- 新恢复点保存 DuckDB 一致性副本及沙盒级设置覆盖；历史 SQLite 恢复点只作为受控历史恢复输入，恢复时转换并校验为新的 DuckDB 沙盒。恢复点不包含成员、密码、会话、用户级/全局设置，也不能恢复已经彻底删除的整个用户工作区。
- 所有者可在恢复窗口选择「核对恢复点内的原表和复盘数量」，校验后读取 DuckDB 副本内的登记原表、方案版本、未结待办、结案和经验样本数。普通校验不扫描这些统计。早期格式不提供分类计数。
- 恢复 DuckDB 副本后，从新沙盒「日常复盘 → 查看旧版方案」核对复盘历史。原方案也作为只读版本保留，旧待办、票据和写入回执不会在新作用域生效。新行动需重新选表、确认方案并计算。普通克隆不迁入这些只读记录。原沙盒保持不变。
- 复制或恢复未完成的多表更新时，先到新沙盒的文件导入页查看更新缺口，按[多表更新规则](../product/scope.md#数据与语义)核对。历史副本未留存本地缺口时，不能据此认定原批次完整，也不能借用其他沙盒的任务。应核对当时保留的原始文件和恢复点。旧恢复点不能证明原任务状态时保持暂停。
- 恢复点目录是 `workspaces/.snapshots/`，同样包含业务明细，不能提交 Git、公开分享或当作异地备份。

迁移电脑、磁盘损坏防护或恢复整个用户工作区时，仍必须使用整套停服备份。工作区模型和两种边界见 [工作区模型](../architecture/workspaces.md)。

## 确认整套备份范围

`create_local_backup.ps1` 生成 `abcd-full-workspace-backup/v1` 整套包。脚本在 8765 仍有监听时失败关闭；停服后按“用户恢复点门禁 → 排序后的沙盒写锁 → 注册表锁”冻结受控写入，再对每个已注册 DuckDB 执行 checkpoint 和一致性复制，并为包内每个文件记录大小与 SHA-256。独立 CLI 或维护进程仍在写入时脚本会等待有界锁而不是复制竞争中的文件；已注册工作区只要仍有非 DuckDB 描述符，整套备份就会拒绝成功。

整套包共同保存：

- `financial_reports.sqlite`（当前启动、整套备份和校验脚本仍要求此根目录文件。保留原文件，不得把它注册或恢复为普通业务沙盒）。
- `workspaces/registry.json`。
- `workspaces/workspace_registry.sqlite`。
- 注册表引用的全部沙盒目录和 DuckDB 数据库，以及存储迁移清单、历史快照输入及仍承担迁移/回滚锚点的来源 SQLite。
- 使用默认文件连接器目录时的 `workspaces/.connector-files/`；`BI_CONNECTOR_ALLOWED_DIRS` 指向的外部基目录需要另行备份其中各双工作区子目录。

包内清单覆盖 `workspaces/` 下的恢复点、迁移锚点和内部连接器文件；`.operation-locks/`、`.snapshot-locks/` 与 `.registry.lock` 是运行时易失协调文件，会被有意排除。显式配置在仓库外的 `BI_CONNECTOR_ALLOWED_DIRS` 仍需单独备份。不要把一个沙盒数据库覆盖到另一个沙盒路径，也不要只复制 `.snapshots` 就声称已经备份整套安装。

## CodingAgent-only 存储迁移维护

历史沙盒从 SQLite 切换到 DuckDB 只允许 CodingAgent 使用专用维护入口。它不属于 `bi_cli.py` 的 CLIAgent 协议，也不向 WebAgent 或网页 API 暴露；不会自动迁移正式数据、停止/启动服务或删除 SQLite 锚点、DuckDB 候选和迁移清单。普通业务运行只接受 DuckDB，遇到 SQLite 注册描述符会失败关闭。

先停止本仓库 8765 服务并确认端口空闲。脚本在任何动作前都会再次探测，只有明确的 connection refused 才继续；超时、未知服务、本仓库服务或其他仓库服务都失败关闭。所有命令必须同时给出用户工作区键和沙盒工作区键；受保护用户工作区的每次检查、准备、激活或回滚都要通过隐藏交互或 stdin 重新提供正确密码，不能把密码放入参数、环境变量、日志或清单：

```powershell
# 默认只检查，不创建或切换工件
python scripts\coding_agent_migrate_workspace_storage.py <user-workspace-key> <workspace-key> --json

# 创建并独立校验 SQLite 恢复点后，再生成和校验 DuckDB 候选
python scripts\coding_agent_migrate_workspace_storage.py <user-workspace-key> <workspace-key> --prepare --request-key <stable-request-key> --json
```

`prepare` 先核对 SQLite → DuckDB 的结构、外键、行数和行摘要，保留转换后的 DuckDB 作为启动前基线，再在候选副本上执行正式启动所需的 schema 迁移。产品验证以只读方式比较两个 DuckDB 上的表明细、聚合、有效视图、启用关系、看板组件及作用域审计读取；产品查询不再运行 SQLite 方言。`migration.productValidation` 只有在成功结果等价，或预存无效资产返回相同错误类别和消息摘要时才为 `passed`；回执绑定 SQLite 来源、DuckDB 基线/候选摘要、启动 schema、资产清单、逐项结果和验证实现摘要。

`prepare` 回执中的 `migration.activationKey` 是包含上述产品级回执的当前迁移清单 SHA-256。检查恢复点为 `ready`、作用域双键正确、`productValidation.status` 为 `passed` 且各类校验通过后，才可逐字传回该密钥；激活会再次校验数据库与验证实现均未漂移，同时要求新的稳定 `requestKey` 和显式 `--yes`：

```powershell
python scripts\coding_agent_migrate_workspace_storage.py <user-workspace-key> <workspace-key> --activate --activation-key <64-hex-key> --request-key <stable-request-key> --yes --json
```

激活要求准备回执绑定当前验证实现。待激活的 SQLite 沙盒若因实现升级导致准备回执失效，需重新准备。候选生成遇到现存 DuckDB 候选或迁移清单时会停止。CodingAgent 需先核验并保留已有工件，再按明确授权处理占用候选路径的旧工件。已完成切换并正常使用 DuckDB 的沙盒以当前注册记录为准。若注册表已切换、成功意图尚未持久化，启动恢复仍会校验回执，并在摘要不匹配时保留待修复意图。

激活原子切换注册表中的存储指向，保留来源 SQLite、候选 DuckDB 和清单。无损回滚要求 SQLite 锚点和未经后续写入的 DuckDB 候选均与清单中的文件摘要一致，并使用同一 `activationKey` 确认：

```powershell
python scripts\coding_agent_migrate_workspace_storage.py <user-workspace-key> <workspace-key> --rollback --activation-key <64-hex-key> --request-key <new-stable-request-key> --yes --json
```

`rollback` 只用于停服维护和恢复锚点验证。回滚后目标重新指向 SQLite，服务保持停止。已保留的候选和清单仍满足上述激活条件时，可使用该清单的 `activationKey`、新的请求键和明确确认再次激活。摘要不一致时需重新准备，并先按授权处理旧工件。

维护完成后由 CodingAgent 显式重启 8765，再验证目标沙盒的 `storageEngine=duckdb`、系统状态和产品读写闭环。不要手工编辑迁移清单或注册表，也不要为绕过摘要变化而复制、改名或删除候选/锚点。

## 创建整套工作区备份

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\create_local_backup.ps1
```

先停止本仓库 8765 服务，再运行上面的命令。仓库路径含方括号时，手动启动按[质量检查中的首次加载方式](../quality/checks.md#常用入口)选择绝对脚本路径。脚本默认输出 `backups/ABCD-local-backup-<时间>.zip`，包含：

- 根控制/遗留 SQLite、双工作区注册表和成员/认证/设置控制面 SQLite。
- 全部已注册 DuckDB 的一致性副本。
- `workspaces/` 中的恢复点、迁移锚点和内部连接器文件。
- 逐文件 SHA-256、工作区存储引擎和数据库摘要清单，以及恢复说明。

归档使用 Python ZIP64，不受 Windows PowerShell 5.1 `Compress-Archive` 的 2 GB 单文件上限影响，也不会忽略隐藏的恢复工件。按迁移需要可追加 `-IncludeDataFolders`、`-IncludeExports`、`-IncludeReports`；这些目录可能很大，不应作为日常默认项。`-OutputRoot` 与 staging 不得位于 `workspaces/` 或本次显式纳入的源数据、导出、报告目录内，也不得反向包住这些源目录，脚本会在复制前失败关闭以避免递归自包含。

## 恢复演练

[整套包验证脚本](../../scripts/verify_local_backup.ps1) 使用 Python ZIP64 逐条目检查后只在 `tmp/restore-test/` 安全解压，不覆盖正式注册表或沙盒。它拒绝绝对路径、越界、重复、NTFS ADS、Windows 设备保留名、加密和非普通文件条目，要求包内实际文件集合与唯一 manifest 完全相等，再校验清单路径边界、大小、逐文件 SHA-256、两个控制面 SQLite 的 `quick_check`、注册表与工作区清单一致性，并把每个包内业务库作为开发者控制的临时 DuckDB 副本分别执行 `validate-config` 和 `status`。受保护用户工作区也不需要把密码交给演练脚本，因为它不以正式注册身份打开副本。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify_local_backup.ps1 -BackupZip <full-workspace-backup.zip>
```

不提供 `-BackupZip` 时，脚本会先调用当前仓库的整套备份入口，因此同样要求 8765 已停止。`release_check.ps1` 在该步骤内用同一工作区的脚本停服、生成并验证备份。验证结束后由 `finally` 重启本仓库服务，验证子进程保留脚本的退出码。外部连接器基目录仍需独立恢复演练。

## 恢复整套工作区

整套恢复会替换控制面、注册表与全部工作区，必须先确认包来源、验证结果和目标安装：

1. 停止 ABCD 服务。
2. 在临时目录运行 `verify_local_backup.ps1 -BackupZip <包路径>`，确认清单和每个 DuckDB 均通过。
3. 为当前 `financial_reports.sqlite` 与 `workspaces/` 另建可恢复副本。
4. 从同一个已验证包共同恢复 `financial_reports.sqlite` 和 `workspaces/`；不得混用不同包的注册表、凭据库或沙盒数据库。
5. 恢复仓库外的连接器基目录，并保持原双工作区相对层级。
6. 运行 `python bi_cli.py --json validate-config`，确认注册表中的全部普通业务沙盒均为 DuckDB，再重启 8765 并逐个验证工作区。

全工作区恢复必须保持注册表、业务 DuckDB、迁移锚点和外部文件目录的原相对关系。历史 SQLite 不能作为恢复后的活动业务目标。

## 只恢复元数据

整套包不生成单一 `metadata_config.redacted.json`，因为它包含多个彼此隔离的工作区。只恢复元数据时，应使用事先从明确来源工作区导出的脱敏配置，并明确指定目标：

```powershell
python bi_cli.py --workspace <workspace-key> apply-config <备份目录>\metadata_config.redacted.json --yes
python bi_cli.py --workspace <workspace-key> --json validate-config
```

`apply-config` 覆盖导航、视图、看板、关系、字段等元数据，不恢复业务明细。执行前确认导出来源、目标沙盒和影响范围。受密码保护的工作区还要在每次调用中加入全局 `--auth-password-stdin`；完整认证规则见 [工作区、认证与生命周期](../reference/cli/workspaces.md)。

## 安全规则

- 高风险网页/CLI 操作先确认响应中的 `recoverySnapshot` 为 `ready`；迁移电脑前仍要停服做整套备份。
- 恢复点校验失败时不要手工改 manifest 或摘要；保留现场，重新创建有效恢复点或使用整套备份。
- 单独导出的 `metadata_config.redacted.json` 不含业务明细并脱敏连接器密钥，但整套包、控制面或历史 SQLite 仍可能包含凭据、Cookie、密码哈希和业务数据。
- `workspace_registry.sqlite` 包含成员和用户工作区密码哈希。
- Git 用于代码回滚，本地备份用于业务状态恢复，两者不能互相替代。
