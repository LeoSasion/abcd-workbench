# CLI：导入与连接器

更新时间：2026-12-26

返回 [CLI 集成与维护参考](integration.md)。网页入口统一为“数据源 -> 导入数据源”；关联页不承载采集配置。

以下示例都显式选择目标沙盒。若其所属用户工作区受密码保护，每次调用还必须在子命令前加入全局 `--auth-password-stdin`，并通过 stdin 提供正确密码；完整规则见 [工作区与认证](workspaces.md)。

## 边界

- 稳定格式：CSV，以及 Excel 工作簿 XLS、XLSX、XLSM、XLSB。
- 当前可配置、可执行 connector：受控 `file` 本地文件同步；同步方式仅限人工触发。
- 历史 ERP、API、database 配置可列出、导出和删除，但不能新建、更新、启用、排期或同步；相关命令稳定返回 `CONNECTOR_EXECUTOR_PAUSED`。
- 导入会修改业务数据；元数据导出不能替代数据库备份。

## 文件导入

```powershell
python bi_cli.py --workspace <workspace-key> --json preview-import <file.xlsx>
python bi_cli.py --workspace <workspace-key> --json preview-import <file.csv> --table <table-key> --unique-field <key> --conflict-rule overwrite
python bi_cli.py --workspace <workspace-key> --json import-file <file.csv> --mode create
python bi_cli.py --workspace <workspace-key> --json import-file <file.csv> --mode append --table <table-key>
python bi_cli.py --workspace <workspace-key> --json import-file <file.csv> --mode merge --table <table-key> --unique-field <key> --conflict-rule overwrite
python bi_cli.py --workspace <workspace-key> --json import-file <file.csv> --mode replace --table <table-key>
```

需要先预演再确认时，应提交 `preview-import` 返回的同一份 sealed staging；不要再次把文件传给
`import-file`：

```powershell
$preview = python bi_cli.py --workspace <workspace-key> --json preview-import <file.csv> --mode merge --table <table-key> --unique-field <key> --conflict-rule overwrite --request-key <stable-preview-key> | ConvertFrom-Json
python bi_cli.py --workspace <workspace-key> --json import-file --preview-job $preview.jobKey --plan-digest $preview.planDigest --request-key <stable-commit-key>
```

第二条命令不接收文件路径，只提交预演任务已经封存的暂存表；即使原文件随后不可用，也不会重读或重解析。若目标表在预演后变化，提交会以 `IMPORT_PREVIEW_STALE` 失败，必须重新预演。普通 `preview-import <file>` 后再执行带文件的 `import-file <file>` 是两个独立任务，会各自读取文件，不属于 staging 复用流程。

预检重点：字段匹配、全空/部分空复合键、文件内重复、已有冲突、预计新增/覆盖/跳过/导入后行数和 `willAbort`。只有整组复合键为空才无法参与去重，部分字段为空仍按完整组合匹配。

`overwrite` 和 `fillEmpty` 发现同一键明确跨店时禁止提交。核对 `mergePlan.review.shopCheck` 的冲突组数、文件和目标行数及建议字段。确认业务含义后，按店铺和单号分别传入 `--unique-field` 重新预演，使用新摘要提交。改写已有行前须成功创建并校验恢复点。

文件中的重复字段名按出现顺序保留首个原名，后续字段自动追加 `_2`、`_3` 等后缀，并避开文件中原本已有的同名后缀；空字段名仍会阻止导入。

Excel 导入只读取单元格值，不读取或解释字体、字号、行高、列宽等显示格式。没有字段名的格式化空列和全空数据行不计入有效内容；宏不会执行。XLS 与 XLSB 必须由受控固定版本的 fastexcel/pyarrow 解析，不能回退到机器全局依赖。

模式：`create`、`append`、`merge`、`replace`；未传 `--mode` 时默认 `create`。冲突策略：`overwrite`、`keepExisting`、`fillEmpty`、`abort`。`merge/append/replace` 必须明确目标表；`merge` 应声明一个或多个唯一键。

CLI 不依赖 Web 服务，但与网页复用同一套持久导入合同：每个直接导入任务的文件流只暂存和解析一次；预演确认流程按上例用 `jobKey + planDigest` 复用同一 staging。任务以稳定 `requestKey` 记录，提交只读取已暂存表并执行集合式写入。成功回执包含 `persistentImportJobKey`，同一请求重试恢复原任务和审计回执，不会重复写入；`replace` 仍必须先生成恢复点。CSV 编码只按有界前缀选择，完整严格性由唯一解析遍验证；任一数据行字段数与表头不一致时整批失败，回执给出首个源行、预期/实际列数且 `rejectedRows=0`，不做静默补列、丢列或部分导入。

网页只使用 `POST /api/import-uploads` → `POST /api/import-jobs` → `GET /api/import-jobs/{jobKey}`（预演确认再调用 `/commit`）。旧同步 multipart 端点 `/api/import-data` 和 `/api/module-import` 已返回 `410 LEGACY_IMPORT_ENDPOINT_REMOVED`，不能再作为兼容入口。

```powershell
python bi_cli.py --workspace <workspace-key> --json set-import-policy <table-key> --unique-field <key> --conflict-rule keepExisting
```

## 核对持久导入任务

提交后丢失响应，先用原工作区、原身份回查。两种查法任选一种，均只读，不会提交、恢复或取消任务。

```powershell
python bi_cli.py --workspace <workspace-key> --json list-import-jobs --persistent-job <job-key>
python bi_cli.py --workspace <workspace-key> --json list-import-jobs --import-request-key <original-request-key>
```

- `--persistent-job` 接受预演的 `jobKey` 或导入完成回执的 `persistentImportJobKey`。
- `--import-request-key` 使用首次 `preview-import` 或直接带文件的 `import-file` 所用的 `--request-key`。确认封存计划时给出的提交键只用于该次提交，不能拿来定位原预演。
- 两个选项互斥，不能与日志筛选 `--status`、`--table`、`--search` 混用。只返回由同一 CLI 身份在当前双工作区创建的任务。未找到时退出码为 `2`，返回 `code`、`error` 和 `nextStep=reconcile`。查不到不能推断写入失败。

成功时 `count=1`。`importJobs[0]` 含 `jobKey`、`requestScope`、`status`、`terminal`、`cancelRequested`、`progress`、`nextStep`、`postprocessPending` 和 `updatedAt`，不返回文件、数据行或确认计划。读取方先核对任务和两层工作区，再按 `nextStep` 决定后续动作。

| `nextStep` | 调用方处理 |
| --- | --- |
| `wait` | 在暂存、规划或写入中，稍后用同一键查询。请求取消期间继续核对 |
| `review-preview` | 停止轮询，取回原预演并核对目标、计划及必要确认。此时 `terminal=false` |
| `preview-again` | 预演过期或目标变化，原计划不能继续使用。需要重新预演、重新确认 |
| `inspect-result` | 已有提交成功证据，核对原回执。若 `postprocessPending=true`，后处理仍在等待，避免重复导入 |
| `inspect-error` / `stop` | 失败时检查原错误。已取消时结束等待 |
| `reconcile` | 缺少足够证据，停止自动写入，核对标识及原操作记录 |

`nextStep` 只说明怎样核对进度，不构成写入授权。过期时间可以早于清理任务的运行时间，不能仅凭 `terminal=false` 一直轮询或继续确认。

## 任务记录

不带上述定位选项的 `list-import-jobs` 仍查询业务日志。`remove-import-job` 只接受日志键。

```powershell
python bi_cli.py --workspace <workspace-key> --json list-import-jobs --limit 20
python bi_cli.py --workspace <workspace-key> --json list-import-jobs --status failed --table <table-key> --search <keyword>
python bi_cli.py --workspace <workspace-key> --json remove-import-job <job-key>
python bi_cli.py --workspace <workspace-key> --json remove-import-job <job-key> --yes
```

删除任务记录不会删除数据源，也不会撤销导入。成功导入会刷新语义和自动指标，并返回后续口径、索引、看板和 AI 建议；字段画像与关系候选不在导入后自动计算，需要在对应工作区按需触发。

## 文件 connector

```powershell
python bi_cli.py --workspace <workspace-key> --json list-connectors
python bi_cli.py --workspace <workspace-key> --json save-connector --id local_file --name "本地文件同步" --type file --provider local --status active --endpoint <relative-file> --import-mode create --schedule '{"mode":"manual"}'
python bi_cli.py --workspace <workspace-key> --json sync-connector local_file --yes
python bi_cli.py --workspace <workspace-key> --json remove-connector local_file --yes
```

- 相对路径以当前 `workspaces/.connector-files/<userWorkspaceKey>/<workspaceKey>/` 为基准；文件只能属于当前双工作区作用域。
- 外部固定目录通过 `BI_CONNECTOR_ALLOWED_DIRS` 配置为基目录并重启，实际文件仍放在 `<base>/<userWorkspaceKey>/<workspaceKey>/` 下；不能放行用户目录或磁盘根目录，也不能通过 symlink/junction 越界。
- `merge/append/replace` connector 必须指定目标表，`merge` 还需唯一键。
- 同步写业务数据，CLI 需要 `--yes`，网页需要确认。
- `save-connector` 只接受 `file`；非 `manual` 调度稳定返回 `CONNECTOR_SCHEDULING_PAUSED` 且不写数据库。
- 配置导出递归脱敏密钥、token、password、Cookie 和 authorization。

路径白名单见 [服务手册](../../runbooks/server.md)，备份见 [备份恢复](../../runbooks/backup-restore.md)。

## 专项采集

- [聚水潭导出采集](../../runbooks/jushuitan-export.md) 当前暂停；网页和直接脚本均不得启动。用户手工导出的本地文件仍按本页标准导入流程处理。
- `douyin-auth` 仅用于本机达人昵称同步授权调试，不导入业务数据；手机号、验证码、Cookie 和登录凭据不得进入文档、配置导出或日志。

需要启动默认工作区的本机登录桥接时使用 `powershell -ExecutionPolicy Bypass -File .\scripts\start_douyin_bridge.ps1`；其他工作区显式传入 `-UserWorkspaceKey` 与 `-WorkspaceKey`。桥接进程、浏览器 profile 与 Cookie 持久化均绑定这一对工作区键，其他工作区不能复用；完成后仍通过对应工作区的 `douyin-auth --status` 核对状态。

## 验收

导入后核对任务行数与策略，使用 `inspect-table` 和受控查询对账，运行 `validate-config`；代码或运行时变化时按 [质量检查](../../quality/checks.md) 升级验证。
