# 质量检查

更新时间：2026-12-10

验证按实际改动面升级，不按文件数量决定。先选择相关检查；自动预检可辅助判断，已通过且未受后续改动影响的检查不重复运行。

## 持续集成

[架构检查工作流](../../.github/workflows/architecture-checks.yml)在拉取请求和 `main` 更新时复用项目卫生、前端类型规范、API 路由与请求选项、工作区初始化与重连、请求结果发布、工作区操作归属和操作状态契约检查。工作流先复用顶层依赖固定版本和前端构建配置门禁，再从锁文件安装前端依赖。后续使用 Python AST 与 TypeScript 分析仓库内导入，核对 API 路径、HTTP 方法、工作区作用域类型和取消信号转发。前端回归执行编译后的实现，核对过期响应拦截、面板草稿、列表读取与写入回执重叠、重连和状态分类。工作区归属检查覆盖所有者密码草稿的同父与跨父切换，以及成员面板移除后的迟到回执。项目卫生检查复用循环依赖检查的 Python 建图逻辑，可标出 Agent 经共享模块或包初始化进入上层受保护入口的完整静态路径。工作流还运行前端源码门禁，使用同一锁文件进行生产构建并检查包体。源码、包体、CSS 与仓库文件门禁要求覆写阈值为有限数值，超限比较使用精确数值。运行级验证按下文的自动预检和完整回归执行。

完整回归和架构 CI 共用同一次 TypeScript 语法树检查，核对原生按钮的显式类型和可访问名称，以及标签和面板的关联、共享键盘导航入口。安装锁定的前端依赖后，可独立运行 `node scripts/regression_frontend_native_button_a11y.mjs` 检查按钮和标签列表，或运行 `node scripts/regression_frontend_api_routes.mjs` 对照前端 API 调用与 Python 服务端路由声明。路由门禁按对象成员的实际覆盖顺序分析 HTTP 方法，动态表达式导致方法无法判定时报告 `unresolved-http-method`。导入和恢复点的封闭分段路由进一步核对声明中的动作和段数。路由检查使用 Python 标准库，必要时可通过 `--python <路径>` 指定解释器。相对路径以仓库根目录解析。

前端类型、CSS、可访问性、API 和 Node 脚本语法检查共用物理文件枚举。TypeScript 入口和包体门禁复用本地模块脚本的 HTML 解析，包体按实际构建索引加载的入口计量。扫描根须为实际目录，只递归实体子目录。两项 API 门禁共用顶层 API 模块清单并要求物理 `api.ts`。调用规则还要求物理 `apiClient.ts` 与 `apiResponse.ts`。原生按钮、关闭图标按钮、图标按钮和对话框检查均通过锁定的 TypeScript 读取实际 JSX。对话框检查核对 `AppDialogFrame` 的表单及普通容器各自的焦点引用和外层 ARIA 属性。

## 自动预检

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1 -PlanOnly
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1
```

脚本根据 Git 变更选择文档、只读、普通代码、前端、风险、视觉或完整检查。重命名的旧路径和新路径均参与判定。常规风险路径（如 CLI、HTTP 入口和 Skill 运行资产）与前端或视觉文件同时变化时，自动选择 `full`。必要时可用 `-Scope <scope>` 显式选择。混合工作树包含其他任务的改动时，先查看计划，再按本任务的改动面选择检查。

自动预检遇到看板、审计、导入、任务、工作区存储和恢复等持久化实现的改动时，会安排完整合成回归。原计划为 `code` 时改选 `risky`。原计划为 `frontend` 或 `visual` 时，先运行同一套合成回归，再用其构建产物继续原计划。已有的 `full` 计划包含该回归。

`docs` 覆盖根文档、局部 AGENTS.md、docs 中的 Markdown，以及 Skill 的主文件、参考 Markdown 和 `agents/openai.yaml`。它只检查文档引用、CLI `--help` 和差异空白，不访问业务数据库或服务。无变更时也默认走 `docs`。Skill 的运行资产（包括 `assets/**/guidance.md`）、模板和脚本仍按风险检查；文档与代码混合时按代码风险升级。显式 `readonly` 保留业务 `status`/`validate-config`，不能用于隔离文档测试。 `code` 和 `frontend` 的配置校验在临时 DuckDB 上运行同一个业务校验器。

本地测试只使用 `tmp/` 下可丢弃的合成夹具，不访问生产环境、外部系统或用户业务数据。涉及运行服务、部署或真实数据的检查，先确认其授权范围；自动选中的命令不是执行授权。检查失败后可自行修复本次引入的问题并重跑受影响检查；遇到既有数据问题或范围外缺陷时记录原因，不扩大修复。

| 改动面 | 最低要求 |
| --- | --- |
| 纯文档 | 文档/脚本引用检查、`git diff --check`；声明新行为时验证实现 |
| Python 或配置 | 语法、`validate-config`；API/存储/权限/查询变化加回归 |
| 前端 | build 与源码/包体门禁；布局、主题、交互变化加视觉检查 |
| 导入、关系、语义、AI 写入 | 完整回归；真实数据风险加备份与浏览器闭环 |
| 业务存储与工作区生命周期 | 完整回归；覆盖普通运行 DuckDB-only、SQLite 描述符失败关闭、注册/自定义 `--db` 边界，以及新建、复制和恢复输出 DuckDB；控制面 SQLite 保持独立 |
| 恢复点、危险操作保护、工作区恢复 | 完整回归；覆盖 DuckDB checkpoint/复制一致性、历史 SQLite 输入转换、摘要/路径篡改、双工作区隔离、权限、幂等、失败关闭、恢复为新 DuckDB 沙盒和设置恢复 |
| SQLite → DuckDB 离线存储迁移 | 完整回归；覆盖停服门禁、逐次密码认证、双键作用域、迁移前已校验恢复点、候选启动 schema 迁移与产品等价校验、显式 activationKey/requestKey/`--yes`、耐久切换、无写入回滚和工件保留 |
| 统一任务生命周期、Store、Backend 或 Worker | 完整回归；覆盖幂等、排队、取消、超时、重启恢复、进程终止和双工作区隔离 |
| 服务、路由、部署 | build、部署、重启和 HTTP 健康 |
| 稳定版交付 | 完整质量检查和发布检查 |

## 常用入口

文档：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1 -Scope docs
```

配置与 Python：

```powershell
python bi_cli.py --workspace <workspace-key> --json status
python bi_cli.py --workspace <workspace-key> --json validate-config
python scripts/regression_python_script_syntax.py dashboard_server.py bi_cli.py
```

前端构建与部署：

```powershell
npm --prefix frontend run build
powershell -ExecutionPolicy Bypass -File .\scripts\deploy_frontend.ps1 -SkipBuild
```

路径含方括号时，可从已确认的绝对脚本路径用 PowerShell 7 的 `pwsh -File` 启动。Windows PowerShell 5.1 的首次加载使用 `& ([System.Management.Automation.WildcardPattern]::Escape($scriptPath))`，其中 `$scriptPath` 是调用前已确定的绝对路径。Windows PowerShell 5.1 启动时的 `Get-Location` 可能指向匹配的同级目录或 PowerShell 安装目录。

数据、安全和跨域回归：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_regression_checks.ps1
```

完整回归入口在 `tmp/` 创建一次性项目和合成导入表格。配置校验、CLI 状态和写入回归使用该项目，HTTP 状态按临时环回端口检查。回归完成后自动清理，故障排查时可设置 `KEEP_REGRESSION_DB` 保留夹具。第 2 步会在启动每项运行回归前输出脚本名。要在同样的临时环境中重跑其中一项，向完整回归脚本传入 `-RuntimeCheck <脚本文件名>`（例如 `-RuntimeCheck regression_workspace_database.py`）。单项 Python 回归将临时文件定向到仓库 `tmp/`，由对应脚本准备所需夹具。单独运行 `-RuntimeCheck validate-config` 仍会创建一次性 CLI 项目。其他步骤可按失败输出运行相应脚本。涉及正式服务的运行态验证由质量和发布检查入口显式启用。

`run_quality_checks.ps1 -Url <url>` 将系统状态和界面检查指向同一验收目标，默认使用 `http://localhost:8765/`。页面检查访问指定的 URL，API 检查按同一来源的根路径请求 `/api/...`。构建、部署与重启仍由原有流程和开关控制。

CodingAgent-only 存储迁移入口的操作门禁和回执合同见 [本地备份与恢复](../runbooks/backup-restore.md#codingagent-only-存储迁移维护)。回归只能对 `tmp/` 中的双键工作区执行，不得把正式沙盒作为迁移验收夹具。

## 浏览器与视觉

布局、主题、响应式、弹窗、筛选或 AI 交互变化时，在 8765 服务上串行运行：

```powershell
node scripts\visual-check.mjs
node scripts\visual-check-themes.mjs
node scripts\ai-assistant-action-ux-check.mjs
```

主题脚本经产品配色入口应用主题。对旧前端构建，它临时投影匹配双键的启动读取结果，由旧版的启动逻辑应用主题。主题切换只在当次浏览器检查中生效。普通视觉与主题脚本共用浏览器取色、底色合成和静态文字对比度计算。静态取样按通用 CSS 字号和字重选择普通或大字门槛。[W3C 对比度参考](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)

用户指出具体页面、视口或交互时必须复现对应场景。键盘和读屏边界见 [NVDA 清单](nvda.md)。

视口验收使用 CSS px。正式矩阵至少包含 `1920×1080`、`1080×1920` 两个设计基准，`1280×720`、`720×1280` 两个逻辑底线，以及 `600×400`、`400×600`、`390×844` 三个兼容缩放场景；另用 719/720/721 短边检查边界连续性。浏览器页面缩放为 100% 时，应用缩放公式为 `scale=min(1,min(width,height)/720)`，逻辑宽高为 CSS 视口宽高除以 scale。用户主动放大页面或视觉视口时，应用必须把该放大倍率计入底线判断，不能用反向 `scale()` 抵消文本和控件放大效果。

低于 720 的验收必须成对比较排版：`600×400` 对应 `1080×720`，`400×600` 对应 `720×1080`。除无物理横向溢出外，还要用真实坐标点击导航、Dialog、SideSheet 和下拉层，确认 Portal、命中测试、拖拽与焦点返回均处于同一缩放坐标系，不使用强制点击掩盖错误。

需要定向验收时：

```powershell
node scripts\accessibility-keyboard-check.mjs
python scripts\benchmark_large_data.py --sizes 100000,500000,1000000
python scripts\benchmark_large_data.py --mode xlsx --xlsx-target-mb 30 --xlsx-format xlsx --storage-engines duckdb --request-timeout-seconds 900
python scripts\benchmark_large_data.py --mode xlsx --xlsx-rows 1000 --xlsx-format xlsm --storage-engines duckdb
```

基准生成合成数据到忽略目录，不读取正式业务表。Excel 基准只有显式提供 `--xlsx-rows` 或 `--xlsx-target-mb` 才会运行；表头计入单工作表 1,048,576 行上限，因此最多生成 1,048,575 行数据。`--xlsx-target-mb` 使用小型校准夹具估算近似压缩后大小，回执记录实际源文件大小、吞吐、导入峰值内存、临时空间、数据库大小和数据核对结果。Excel 工作簿的生产解析只接受受控固定版本的 fastexcel/pyarrow 运行依赖；`xlsm` 命令只验证不含宏的 OOXML 扩展名兼容合同，不伪造 VBA 项目。

## 收尾与发布

验收发布源码时，按显式文件清单准备独立检出，并在该检出中运行预检和构建。发布清单只收录源码、构建配置、运行资源和文档。

跨前后端或连续开发收口：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_quality_checks.ps1
```

稳定版、提交发布或用户要求上线检查：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\release_check.ps1
```

发布检查会以 `--require-git-snapshot` 重跑文档引用回归；Markdown 本地链接的目标必须已经进入 Git index，避免只提交旧文件删除和新索引、漏掉新文档或 Skill 资源。日常文档检查仍读取当前工作树，便于编辑过程中及时发现断链。

工作区有预期未提交改动时可用 `-SkipGitCleanCheck`，但仍需审查完整差异；该参数不会绕过文档 Git 快照检查。高风险操作前按 [备份恢复](../runbooks/backup-restore.md) 确认范围。

## 运行态通过标准

- `HEAD /` 与 `GET /` 返回 200；`/next`、`/next/` 及其子路径不重定向、不回退到根页面，返回 404。
- `/api/dashboard-data` 与 `/api/system-status` 返回 200，系统状态 `ok=true`。
- 8765 只有一个属于当前 ABCD 仓库的监听进程。
- 前端已部署到唯一部署目录 `dashboard/`，浏览器控制台没有与本轮改动有关的 warning/error。
