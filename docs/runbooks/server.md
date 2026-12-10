# 本地服务与端口手册

更新时间：2026-12-10

ABCD 运行 `dashboard_server.py`，固定只监听本机 `127.0.0.1:8765`：

```text
http://localhost:8765/
```

`dashboard/` 是唯一前端部署目录，根路径是唯一网页入口。`/next`、`/next/` 及其子路径不受支持，不提供重定向、静态文件或根页面回退。仓库与进程隔离以 [AGENTS.md](../../AGENTS.md) 的“仓库边界”为准，不得停止其中定义的其他项目服务。

当前生产索引包含双键首屏主题脚本，服务直接返回构建文件。已部署的旧构建继续沿用服务兼容引导。两种首页响应均使用 `no-store`，可通过首页的运行态主题门禁校验。

服务不接受 `0.0.0.0`、LAN IP 或其他非 loopback 监听，也会拒绝非 localhost `Host`、跨源浏览器请求和非受控请求体类型。需要从其他设备访问时，在本机前置具备认证、TLS、Host/Origin 校验和访问审计的反向代理或 VPN；不得直接暴露 8765。

带正文的普通 POST 只接受 `application/json`，默认上限 8 MiB；只有持久导入、文件夹副本和达人导入的明确上传路由接受对应的 `application/octet-stream` 或 `multipart/form-data`，默认上限 512 MiB。`BI_HTTP_REQUEST_IO_IDLE_TIMEOUT_SECONDS`（默认 30 秒）限制单次 socket 请求 I/O 的无进展等待时间，不是整个业务操作的绝对执行时限；旧的 `BI_HTTP_REQUEST_TIMEOUT_SECONDS` 仅作为兼容回退值。JSON 与上传上限可分别用 `BI_MAX_JSON_BODY_BYTES`、`BI_MAX_UPLOAD_BODY_BYTES` 调整，修改后需重启服务。

## 启动与重启

首次在独立主机部署，或固定版本运行依赖缺失时，先把 `requirements/runtime.txt` 安装到当前仓库的受控目录 `.vendor/python`：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap_runtime_dependencies.ps1
```

脚本先在临时目录安装并执行版本与来源探针，通过后才原子替换 `.vendor/python`；不会把全局 Python 中偶然存在的同名包视为受控依赖。安装和启动依次使用显式 `-PythonPath`、`PYTHON`、存在的内置 Python 文件或 PATH 中的 `python`。随后启动脚本必须使用安装时选定的同一解释器。`.vendor/` 是本机运行工件，不进入 Git。

优先使用单实例脚本：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\restart_dashboard_server.ps1
```

`start_dashboard_server.bat` 调用同一脚本。脚本先验证 DuckDB、fastexcel 与 PyArrow 的固定版本和受控来源。停止旧实例前，脚本持有待停止进程的句柄，核对各监听进程的 Python 命令行是否指向本工作树 `dashboard_server.py` 的绝对路径，并复查端口监听列表。依赖探针失败、端口枚举失败、进程归属不明或监听列表改变时中止。

旧监听释放后，脚本启动新实例并确认单一监听属于本次启动的 Python 进程，再检查根路径。Windows 虚拟环境由子进程监听时，通过父 PID 核对归属。`-StopOnly` 的停止流程独立于 Python 解释器选择。

后端 Python、路由或服务配置变化后必须重启。只改前端时先构建并部署：

```powershell
npm --prefix frontend run build
powershell -ExecutionPolicy Bypass -File .\scripts\deploy_frontend.ps1 -SkipBuild
```

前端临时开发可运行 `npm --prefix frontend run dev`，但交付和日常验收仍以 8765 为准。

## 查询并发与过载

前端表格与关系查询共用最多 4 个在途请求，各自独立返回结果，为取消、状态查询等交互保留传输容量。看板优先初始化可见区域及附近卡片，已加载结果滚动离开后保留；编辑模式立即挂载全部卡片。

服务端表格查询、关系查询、字段分析、整表查重与关系推荐共用计算准入队列：全局并发取逻辑 CPU 数的两倍与 32 的较小值（至少 1），每个双键工作区最多使用该上限的一半（向下取整，至少 1），最多 64 个排队请求。排队继续接受取消并计入操作超时，空闲工作区可以使用被其他工作区限额留出的容量。队列满时返回可重试的 `QUERY_OVERLOADED`（HTTP 503）；不会通过增加线程数无限堆积计算。

相同双键工作区中的相同聚合请求会等待首个计算发布缓存，再核对缓存指纹和版本；缓存有效时直接读取独立副本，省去查询连接与重复扫描。每个请求保留独立操作键、取消和回执。缓存仍按数据库指纹及作用域版本失效，不跨工作区共享结果。

HTTP 服务最多同时运行 128 个请求处理线程。达到上限时发送 `503`、`Retry-After: 1` 和 `Connection: close`，关闭发送端并由接入循环完成连接关闭。接入循环最多暂留 32 个这样的连接，每个连接最多非阻塞读取并丢弃 64 KiB，等待期限为 1 秒，下一次循环检查到期时释放。暂留上限已满时，发送后直接释放连接。普通连接的空闲时间仍受 I/O 超时约束。分阶段关闭遵循 HTTP/1.1 的连接关闭约定。 [RFC 9112 §9.6](https://www.rfc-editor.org/rfc/rfc9112.html#section-9.6)

## 健康检查

```powershell
netstat -ano | Select-String ':8765'
curl.exe -I --max-time 8 http://localhost:8765/
Invoke-WebRequest -Uri 'http://localhost:8765/api/dashboard-data' -UseBasicParsing
Invoke-WebRequest -Uri 'http://localhost:8765/api/system-status' -UseBasicParsing
```

通过标准：

- 8765 只有一个属于当前 ABCD 仓库的 `LISTENING` PID。
- 根路径使用 HTTP/1.1 返回 200。
- 数据与系统状态 API 返回 200，系统状态 `ok=true`。
- 系统状态中的 AI 任务摘要可读取；服务启动会把遗留的 `running/canceling` 任务清算为可解释终态，不会悄悄重复执行动作。

用 `netstat -ano` 核对监听。本次启动的 PID 与监听 PID 不同时，验收脚本查询父进程。若进程查询受限，先核对实际监听进程再继续验收。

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

脚本失败时，先确认监听 PID 对应当前工作树的 ABCD 服务，再停止该进程并重启。

```powershell
netstat -ano | Select-String ':8765'
Stop-Process -Id <PID1>,<PID2> -Force
powershell -ExecutionPolicy Bypass -File .\scripts\restart_dashboard_server.ps1
```

服务启动后立即退出时，在当前 ABCD 仓库根目录前台运行以查看错误：

```powershell
python .\dashboard_server.py --host 127.0.0.1 --port 8765
```

诊断完成后在原终端按 `Ctrl+C` 停止这个以前台相对路径启动的进程，再用单实例脚本启动。修复后重新执行健康检查，并按 [质量检查](../quality/checks.md) 补足对应验证。
