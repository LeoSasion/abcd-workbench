# 本地服务与端口手册

更新时间：2026-12-12

ABCD 通过 `dashboard_server.py` 在本机提供服务，默认监听 `127.0.0.1:8765`。

```text
http://localhost:8765/
```

`dashboard/` 是唯一前端部署目录。服务对 `/` 和 `/index.html` 返回同一入口文件，前端按当前标签页的 `ui` 参数选择[界面版本](../product/scope.md#界面版本)。直接打开 [Studio 新版](http://localhost:8765/?ui=studio) 无需另启服务。`/next`、`/next/` 及其子路径不受支持，不提供重定向、静态文件或根页面回退。仓库与进程隔离以 [AGENTS.md](../../AGENTS.md) 的“仓库边界”为准，不得停止其中定义的其他项目服务。

当前生产索引包含双键首屏主题脚本，服务直接返回构建文件。已部署的旧构建继续沿用服务兼容引导。两种首页响应均使用 `no-store`，可通过首页的运行态主题门禁校验。

服务不接受 `0.0.0.0`、LAN IP 或其他非 loopback 监听，也会拒绝非 localhost `Host`、跨源浏览器请求和非受控请求体类型。需要从其他设备访问时，在本机前置具备认证、TLS、Host/Origin 校验和访问审计的反向代理或 VPN；不得直接暴露 8765。

带正文的普通 POST 只接受 `application/json`，默认上限 8 MiB；只有持久导入、文件夹副本和达人导入的明确上传路由接受对应的 `application/octet-stream` 或 `multipart/form-data`，默认上限 512 MiB。`BI_HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS`（默认 30 秒）限制单次 socket 请求 I/O 的无进展等待时间，不是整个业务操作的绝对执行时限；旧的 `BI_HTTP_REQUEST_TIMEOUT_SECONDS` 仅作为兼容回退值。JSON 与上传上限可分别用 `BI_MAX_JSON_BODY_BYTES`、`BI_MAX_UPLOAD_BODY_BYTES` 调整，修改后需重启服务。

## 全新安装

以下操作从 ABCD 仓库根目录执行。**已有安装请跳过初始化**。如果 `financial_reports.sqlite`、`workspaces/` 或已注册的沙盒文件缺失、损坏，先保留现场并按[备份与恢复](backup-restore.md)处理。禁止通过移走旧文件或创建同名空库掩盖缺失。

### 准备依赖

选择同一个 Python 解释器完成依赖安装、初始化和服务启动。下面的命令优先选择本机的 Codex 运行时，也可以将 `$PythonPath` 改为可用解释器的完整路径。

```powershell
$PythonPath = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    $PythonPath = (Get-Command python -CommandType Application).Source
}
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap_runtime_dependencies.ps1 -PythonPath $PythonPath
```

脚本按 `requirements/runtime.txt` 在临时目录安装依赖并执行版本与来源检查，通过后才替换受控目录 `.vendor/python`。该目录只用于本机运行，不进入 Git。

### 创建首个用户工作区和空白沙盒

在新安装的代码根目录先执行预览，核对返回的 `root`、`userWorkspaceKey`、`workspaceKey`、`databasePath` 和 `dryRun`。不带 `--yes` 时不会创建工作区。

```powershell
& $PythonPath .\scripts\initialize_workspace.py --root .
```

确定目标后再执行创建。终端会询问是否为用户工作区设置密码，选择设置后通过隐藏输入传递密码。非交互调用必须明确选择 `--password-stdin` 或 `--no-password`。不能把密码写在命令行、配置示例或日志中。沙盒继承所属用户工作区的密码门禁。

```powershell
& $PythonPath .\scripts\initialize_workspace.py --root . --yes
```

创建过程在临时目录准备控制文件、注册表、成员与初始设置，以及空白 DuckDB 业务库。看到 `ok=true` 和 `dryRun=false` 后再启动。目标已有 `workspaces/`、`financial_reports.sqlite*` 或初始化残留时脚本会拒绝覆盖。单独指定其他空目录只会在该目录准备数据文件，不会改变当前代码的服务根目录。

### 构建并部署网页

从源码安装时需要 Node.js 和 npm。先装前端锁定依赖，成功后再执行部署。部署脚本会构建前端并替换 `dashboard/` 中的静态文件。

```powershell
npm --prefix frontend ci
powershell -ExecutionPolicy Bypass -File .\scripts\deploy_frontend.ps1
```

### 双版本发布与回滚

[两种界面](../product/scope.md#界面版本)使用同一个入口文件。日常更新使用[隔离验收与发布回执](../quality/checks.md#收尾与发布)，授权范围需包含本次更新和重启。`deploy_frontend.ps1` 在构建成功后检查两个版本的入口、分块和体积，再把整包复制到本仓库 `tmp/frontend-releases/` 内。逐文件校验后才交换目录，旧版保留原文件及 SHA-256 清单。相同产物重复部署会跳过交换并保留原回滚点。交换期间请求可能短暂失败，已打开的旧页如需加载新模块，应先保存草稿再刷新。

要恢复最近一次交换前的静态文件，先核对 `tmp/frontend-releases/previous.txt` 对应的回执，再执行以下命令。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\deploy_frontend.ps1 -Rollback
```

回滚会校验上一份清单并保留替换前的版本。再次回滚可恢复刚被替换的版本。首次部署没有旧包时无回滚点，旧包位于临时目录，清理前应确认不再需要恢复。首次升级前的旧包可能仅支持 Classic。回滚仅处理静态前端，后端和数据保持不变，须核对接口兼容性。回滚后与当前 `frontend/dist/` 有差异属于预期。如要重新发布当前源码，重新构建部署并检查一致性。

## 启动与重启

首次启动和后续重启均使用单实例脚本。沿用上面的解释器时执行以下命令。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\restart_dashboard_server.ps1 -PythonPath $PythonPath
```

省略 `-PythonPath` 时依次尝试环境变量 `PYTHON`、随 Codex 提供的解释器和系统 `python`。`start_dashboard_server.bat` 调用同一脚本。

1. 启动前检查 DuckDB、fastexcel 与 PyArrow 的版本和来源。检查失败时保留原进程。
2. 端口已占用时，核对每个监听 PID 对应的 Python 进程和脚本绝对路径。命令行不可读、路径不明、来自其他目录或存在多个监听时，脚本拒绝停止进程。
3. 确认单一监听属于当前仓库后，向根路径发出本机 HEAD 探测。任务繁忙、回执异常或停止前 PID 变化时拒绝继续。旧版服务若没有任务状态响应头，只有 HEAD 成功且端口没有已建立的连接时才继续并告警。该兼容检查无法排除后台任务，升级旧版前请先在任务中心核实。
4. 完成上述检查后，脚本停止已核实的进程并确认端口释放。新进程必须成为唯一监听者，默认还检查根路径返回 200。`-StopOnly` 仅停服，跳过启动依赖检查，保留进程归属和任务状态检查。`-SkipHttpCheck` 仅跳过新进程的根路径检查。

后端 Python、路由或服务配置变化后必须重启。只改前端时可以分开执行构建和部署。

```powershell
npm --prefix frontend run build
powershell -ExecutionPolicy Bypass -File .\scripts\deploy_frontend.ps1 -SkipBuild
```

交付和日常验收均以 8765 上的已部署页面为准。

## 查询并发与过载

前端表格与关系查询共用最多 4 个在途请求，各自独立返回结果，为取消、状态查询等交互保留传输容量。看板优先初始化可见区域及附近卡片，已加载结果滚动离开后保留；编辑模式立即挂载全部卡片。

服务端表格查询、关系查询、字段分析、整表查重与关系推荐共用计算准入队列：全局并发取逻辑 CPU 数的两倍与 32 的较小值（至少 1），每个双键工作区最多使用该上限的一半（向下取整，至少 1），最多 64 个排队请求。排队继续接受取消并计入操作超时，空闲工作区可以使用被其他工作区限额留出的容量。队列满时返回可重试的 `QUERY_OVERLOADED`（HTTP 503）；不会通过增加线程数无限堆积计算。

相同双键工作区中的相同聚合请求会等待首个计算发布缓存，再核对缓存指纹和版本；缓存有效时直接读取独立副本，省去查询连接与重复扫描。每个请求保留独立操作键、取消和回执。缓存仍按数据库指纹及作用域版本失效，不跨工作区共享结果。

HTTP 服务最多同时运行 128 个请求处理线程。达到上限时发送 `503`、`Retry-After: 1` 和 `Connection: close`，关闭发送端并由接入循环完成连接关闭。接入循环最多暂留 32 个这样的连接，每个连接最多非阻塞读取并丢弃 64 KiB，等待期限为 1 秒，下一次循环检查到期时释放。暂留上限已满时，发送后直接释放连接。普通连接的空闲时间仍受 I/O 超时约束。分阶段关闭遵循 HTTP/1.1 的连接关闭约定。 [RFC 9112 §9.6](https://www.rfc-editor.org/rfc/rfc9112.html#section-9.6)

## 健康检查

```powershell
netstat -ano | Select-String ':8765'
curl.exe -I --max-time 8 http://localhost:8765/
```

在浏览器登录目标用户工作区，进入指定沙盒，打开系统状态并点击“重新体检”。在网络面板核对数据和状态请求。两个 API 都需要有效的工作区上下文，浏览器会携带 `X-BI-User-Workspace-Key` 和 `X-BI-Workspace-Key`。缺少作用域或认证时，单独请求 API 得到的拒绝响应不能用于判断服务宕机。

按以下项目核对结果。

- 8765 只有一个属于当前 ABCD 仓库的 `LISTENING` PID。
- 根路径使用 HTTP/1.1 返回 200。
- 数据与系统状态 API 返回 200，系统状态 `ok=true`。
- 系统状态中的 AI 任务摘要可读取；服务启动会把遗留的 `running/canceling` 任务清算为可解释终态，不会悄悄重复执行动作。
- “当前沙盒待修复变更”对应 `summary.pendingRepairs`，仅统计当前用户工作区与沙盒的 `pending_repair` 记录。执行中的变更可能短暂计入，操作完成后请再次刷新。控制库不可读时显示“暂时无法读取”。配置检查 `ok` 不代表待修复数为零。

用 `netstat -ano` 核对监听。Windows 虚拟环境可能由子进程监听，需核对父进程 PID。端口号只能定位监听进程。若系统拒绝读取进程信息，请保留现场，交由有权限的本机维护人员核对来源。

## 文件连接器目录

`file` 连接器默认只能读取当前双工作区作用域目录：

```text
workspaces/.connector-files/<userWorkspaceKey>/<workspaceKey>/
```

连接器中的相对路径从该目录解析。确需读取固定外部目录时，设置白名单基目录后重启：

```powershell
$env:BI_CONNECTOR_ALLOWED_DIRS = "D:\BI导入;C:\固定导入目录"
powershell -ExecutionPolicy Bypass -File .\scripts\restart_dashboard_server.ps1
```

Windows 多目录用分号分隔。白名单中的每一项只是基目录；实际文件仍必须放在 `<base>/<userWorkspaceKey>/<workspaceKey>/` 下。服务会拒绝其他用户工作区、其他沙盒、越界路径以及路径中的 symlink/junction。只放行专用导入目录，不要放行用户目录或磁盘根目录。连接器能力与确认规则见 [导入与连接器](../reference/cli/imports.md)。

旧配置若仍指向仓库根目录或白名单基目录中的文件会失败关闭；先把源文件移动到对应双键子目录，再把配置改为该目录内的相对路径或完整路径。

## 故障排查

脚本拒绝重启时，先定位监听者，保留其他项目和身份未确认的进程。

```powershell
netstat -ano | Select-String ':8765'
```

不要根据端口号批量强停进程。若有活动任务，待其完成后再运行重启脚本。若是手工以相对脚本路径启动的本项目服务，请先确认启动终端和任务状态，在原终端正常结束服务。若为其他项目占用，先由该项目维护人员处理端口冲突。

服务启动后立即退出时，确认端口空闲，在当前 ABCD 仓库根目录前台运行以查看错误。

```powershell
& $PythonPath (Resolve-Path -LiteralPath .\dashboard_server.py).Path --host 127.0.0.1 --port 8765
```

诊断完成后在原终端按 `Ctrl+C` 停止这个以前台相对路径启动的进程，再用单实例脚本启动。修复后重新执行健康检查，并按 [质量检查](../quality/checks.md) 补足对应验证。
