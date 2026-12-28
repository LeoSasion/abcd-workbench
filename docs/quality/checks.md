# 质量检查

更新于 2026-12-26

验证按实际改动面升级，不按文件数量决定。先选择相关检查；自动预检可辅助判断，已通过且未受后续改动影响的检查不重复运行。

## 持续集成

[架构检查工作流](../../.github/workflows/architecture-checks.yml)在拉取请求和 `main` 更新时复用项目卫生、前端类型规范、API 路由与请求选项、工作区初始化与重连、请求结果发布、工作区操作归属和操作状态契约检查。工作流先复用顶层依赖固定版本和前端构建配置门禁，再从锁文件安装前端依赖。后续使用 Python AST 与 TypeScript 分析仓库内导入，核对 API 路径、HTTP 方法、工作区作用域类型和取消信号转发。前端回归执行编译后的实现，核对过期响应拦截、面板草稿、列表读取与写入回执重叠、重连和状态分类。工作区归属检查覆盖所有者密码草稿的同父与跨父切换，以及成员面板移除后的迟到回执。工作流还运行前端源码门禁，使用同一锁文件进行生产构建并检查包体。源码、包体、CSS 与仓库文件门禁要求覆写阈值为有限数值，超限比较使用精确数值。运行级验证按下文的自动预检和完整回归执行。

[项目卫生检查](../../scripts/regression_project_hygiene.mjs)用 Python 静态导入图检查环路、[应用入口依赖](../architecture/overview.md#入口和依赖方向)和 Agent 权限边界。查看 `pythonImportCycles.entrypointImports` 可定位直接导入应用入口的文件。Agent 检查还会列出通过共享模块或包初始化进入受保护入口的路径。加 `--show-imports` 可查看各模块的直接依赖。

完整回归和架构 CI 共用同一次 TypeScript 语法树检查，核对原生按钮的显式类型和可访问名称，以及标签和面板的关联、共享键盘导航入口。安装锁定的前端依赖后，可独立运行 `node scripts/regression_frontend_native_button_a11y.mjs` 检查按钮和标签列表，或运行 `node scripts/regression_frontend_api_routes.mjs` 对照前端 API 调用与 Python 服务端路由声明。路由门禁按对象成员的实际覆盖顺序分析 HTTP 方法，动态表达式导致方法无法判定时报告 `unresolved-http-method`。导入和恢复点的封闭分段路由进一步核对声明中的动作和段数。路由检查使用 Python 标准库，必要时可通过 `--python <路径>` 指定解释器。相对路径以仓库根目录解析。

前端类型、CSS、可访问性、API 和 Node 脚本语法检查共用物理文件枚举。TypeScript 入口和包体门禁复用本地模块脚本的 HTML 解析，包体按实际构建索引加载的入口计量。扫描根须为实际目录，只递归实体子目录。两项 API 门禁共用顶层 API 模块清单并要求物理 `api.ts`。调用规则还要求物理 `apiClient.ts` 与 `apiResponse.ts`。原生按钮、关闭图标按钮、图标按钮和对话框检查均通过锁定的 TypeScript 读取实际 JSX。对话框检查核对 `AppDialogFrame` 的表单及普通容器各自的焦点引用和外层 ARIA 属性。

重启脚本回归 `scripts/regression_restart_dashboard_server.ps1` 使用模拟的进程、监听端口和依赖探针检查服务归属，不会重启本机服务。

## 自动预检

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1 -PlanOnly
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1
```

脚本根据 Git 变更选择检查范围。默认只列数量和命令，使用 `-ShowPaths` 核对文件名。混合工作树先看计划，必要时按本次改动用 `-Scope` 指定范围。预检不发布、不重启，也不接受运行地址。

- `docs` 检查文档引用、CLI 帮助和差异空白。根文档、局部 AGENTS.md、docs 中的 Markdown、Skill 主文件、参考 Markdown 和 agents/openai.yaml 均适用。无改动时默认采用此档。Skill 运行资产、模板和脚本按风险检查。
- `readonly` 在隔离副本检查状态和配置。`code` 编译 Python 并核验配置。`frontend` 在代码档基础上构建两版入口，检查源码和包体。`visual` 加上双版本浏览器检查。
- `risky` 启动完整固定回归。风险文件同时涉及前端或视觉时，升级到 `full`，加做双版本浏览器验收。显式跳过视觉的回执不能用于发布。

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

路径含方括号时，可从已确认的绝对脚本路径用 PowerShell 7 的 `pwsh -File` 启动。Windows PowerShell 5.1 的首次加载使用 `& ([System.Management.Automation.WildcardPattern]::Escape($scriptPath))`，其中 `$scriptPath` 是调用前已确定的绝对路径。Windows PowerShell 5.1 启动时的 `Get-Location` 可能指向匹配的同级目录或 PowerShell 安装目录。

完整回归需要在所选 Python 3.12 环境中安装测试依赖 `python -m pip install openpyxl==3.1.5`。

文档：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1 -Scope docs
```

可单独检查配置、代码或前端。下列命令按需选用。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1 -Scope readonly
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1 -Scope code
powershell -ExecutionPolicy Bypass -File .\scripts\run_preflight_checks.ps1 -Scope frontend
```

Windows 下统一使用 `scripts/build_frontend.ps1` 构建。只在检测到 libuv 的 `new_time >= loop->time` 时钟断言并且构建失败时，自动用独立子进程临时绑定单个逻辑核心再试一次。其他错误或重试仍失败会停止，正式服务保留原有 CPU 设置。构建成功后仍须通过源码和包体预算。

若隔离浏览器测试也出现相同时钟断言，保留失败记录，使用 `python -I -B -X utf8 scripts/isolated_regression.py --dual-ui --single-core-ui` 从新夹具开始验证。此选项仅在 Windows 限制双版本临时测试进程及其子进程，其他固定检查维持原调度。不得自动重放已写入的合成测试步骤。

若 DuckDB 1.5.4 间歇报告负数转无符号整数的 `InternalException`，先保留原查询和失败日志。可在隔离副本的内存库反复执行 `SELECT row_number() OVER (PARTITION BY range) FROM range(2)`，对照临时进程限核前后的结果并检查高精度时钟是否倒退。[执行器等待计时](https://github.com/duckdb/duckdb/blob/v1.5.4/src/parallel/executor.cpp#L472-L491)有相同的转换路径。仅凭错误文本无法判定原因。限核诊断不代替完整回归，不自动重试 SQL 或提交。

### 双版本检查

涉及查询、权限、校验、保存和导出的改动应优先修改共用模块，并在两版验证同一合成输入的结果。界面布局和辅助操作可分别演进。Studio 专有页面和样式放在 `frontend/src/studio/`，样式以根元素的 `data-bi-ui` 属性限定范围。新板块接入时补齐下方浏览器用例，检查两版从入口到返回原资产的路径。

在同一份构建上执行以下检查。前两项也由[部署脚本](../runbooks/server.md#双版本发布与回滚)在交换目录前运行，最后一项在部署后校验文件集合和字节一致性。

```powershell
node scripts/regression_frontend_interfaces.mjs
node scripts/regression_frontend_bundle_budget.mjs
node scripts/regression_frontend_deploy_freshness.mjs
```

常规验收使用自动准备的临时实例。需要查看截图时加 `-Keep`。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_isolated_regression.ps1 -Scope visual -Keep
```

`scripts/check_dual_ui.py` 由隔离入口调用，在副本准备两份模板资产与合成七表，启动临时回环服务并在结束时关闭。检查初始主题、偏好切换与恢复、键盘操作，以及 1980 × 1080 下两个标签页的六个板块、字段检查按需触发、未保存组件标题和路由往返。经典版登记跟进，新版读取并结束。两版核对店铺、商品、主播、原单和趋势。分别预演当前配置和指定经验版本，核对导出的范围、状态及敏感字段排除。截图位于副本内的 `tmp/dual-ui-*/`。

同一入口还会自动调用 `scripts/check_daily_workflow.py` 进行[跨日合成回归](data-trust.md#跨日合成回归和性能基线)。使用独立空白沙盒和临时服务，交替运行两版界面，覆盖从首次导入到再次复核及方法复用的流程。另在两版分别从空白沙盒演练缺列返回、多表中断续做、门店覆盖对照、结案查找和手建财务交付。实测观察与脚本用时分开。

手动复查已有合成实例时，用 `UI_AUDIT_URL` 指定 `http://127.0.0.1:<五位临时端口>`，运行 `node scripts/visual-check-interfaces.mjs --synthetic`。此方式不执行内部夹具的保存操作。可用 `PLAYWRIGHT_PACKAGE` 和 `UI_AUDIT_BROWSER` 指定本机依赖和浏览器。正式服务仅检查入口和静态资源。

### 数据、安全和跨域回归

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_regression_checks.ps1
```

从项目根调用完整回归会转入 [run_isolated_regression.ps1](../../scripts/run_isolated_regression.ps1)。也可直接运行该入口并以 `-Python` 指定与受控依赖匹配的解释器。[scripts/isolated_regression.py](../../scripts/isolated_regression.py) 在 `tmp/reg-*` 复制清单内的源码、合成样本和受控依赖，建立临时 Git 索引及空白工作区。源码目录的工作区、凭据、已部署页面和 Git 索引均不作为夹具。测试 Python 进程只允许连接临时回环服务，拒绝 8765。新源码加入前需核对副本清单，检查日志和本地差异，临时索引不能替代发布检查。

默认保留同名日志和 `reg-*.receipt.json` 回执，`-Keep` 保留副本，`-PrepareOnly` 只准备副本。定向排障使用副本内的合成数据和隔离环境。新增用例入口见[经营分析开发与验收](data-trust.md)。

CodingAgent-only 存储迁移入口的操作门禁和回执合同见 [本地备份与恢复](../runbooks/backup-restore.md#codingagent-only-存储迁移维护)。回归只能对 `tmp/` 中的双键工作区执行，不得把正式沙盒作为迁移验收夹具。

## 浏览器与视觉

布局、主题、响应式、弹窗、筛选或 AI 交互变化时，启动只含合成数据的独立实例。下面的 `$fixtureUrl` 必须是该实例实际分配的回环 URL，先核实端口和副本，再串行执行。通用和主题检查必须显式指定地址，以免访问 8765。AI 动作检查会拒绝 8765，要求目标看板已有保存版本。

```powershell
$env:UI_AUDIT_URL = $env:UX_AGENT_FLOW_URL = $fixtureUrl
node scripts\visual-check.mjs
node scripts\visual-check-themes.mjs
$env:UX_AI_ASSISTANT_DASHBOARD = $fixtureDashboardKey
$env:UX_AGENT_TABLE = $fixtureTableKey
$env:UX_AGENT_METRIC = $fixtureNumericField
node scripts\ai-assistant-action-ux-check.mjs
```

三个检查共用合成夹具的首个用户工作区和主沙盒，主题状态不可并行修改。通用视觉检查需要至少两个可编辑组件，其中未选中的组件至少有一个能水平移动 24 个 CSS 像素。双版本隔离验收通过经典版复制并保存组件，再从新版核对副本。AI 动作检查还需显式允许 AI 管理的合成看板，使用 `UX_AI_ASSISTANT_DASHBOARD`、`UX_AGENT_TABLE`、`UX_AGENT_METRIC` 指定目标。使用离线环境，关闭外部调用。用户指出具体页面、视口或交互时必须复现对应场景，不能只依赖通用截图。键盘和读屏边界见 [NVDA 清单](nvda.md)。

视口验收使用 CSS px。正式矩阵至少包含 `1920×1080`、`1080×1920` 两个设计基准，`1280×720`、`720×1280` 两个逻辑底线，以及 `600×400`、`400×600`、`390×844` 三个兼容缩放场景；另用 719/720/721 短边检查边界连续性。浏览器页面缩放为 100% 时，应用缩放公式为 `scale=min(1,min(width,height)/720)`，逻辑宽高为 CSS 视口宽高除以 scale。用户主动放大页面或视觉视口时，应用必须把该放大倍率计入底线判断，不能用反向 `scale()` 抵消文本和控件放大效果。

低于 720 的验收必须成对比较排版：`600×400` 对应 `1080×720`，`400×600` 对应 `720×1080`。除无物理横向溢出外，还要用真实坐标点击导航、Dialog、SideSheet 和下拉层，确认 Portal、命中测试、拖拽与焦点返回均处于同一缩放坐标系，不使用强制点击掩盖错误。导航和控件获得焦点后，缩放画布仍应贴合视口。拖动向可用空间较大的一侧进行，并按方向核实实际位移及回程。原位松手后全部组件应保留原布局，悬停提示不得撑宽页面。深浅主题及悬停对比度在颜色过渡结束后采样。

需要定向验收时：

```powershell
node scripts\accessibility-keyboard-check.mjs
python scripts\benchmark_large_data.py --sizes 100000,500000,1000000
python scripts\benchmark_large_data.py --mode xlsx --xlsx-target-mb 30 --xlsx-format xlsx --storage-engines duckdb --request-timeout-seconds 900
python scripts\benchmark_large_data.py --mode xlsx --xlsx-rows 1000 --xlsx-format xlsm --storage-engines duckdb
```

基准在 `tmp/` 生成合成数据，回执默认保存在 `tmp/performance/`。产品 API 使用临时端口和独立空库。Excel 基准只有显式提供 `--xlsx-rows` 或 `--xlsx-target-mb` 才会运行。表头计入单工作表 1,048,576 行上限，因此最多生成 1,048,575 行数据。`--xlsx-target-mb` 使用小型校准夹具估算近似压缩后大小，回执记录实际源文件大小、吞吐、导入峰值内存、临时空间、数据库大小和数据核对结果。Excel 工作簿的生产解析只接受受控固定版本的 fastexcel/pyarrow 运行依赖。`xlsm` 命令只验证不含宏的 OOXML 扩展名兼容合同，不伪造 VBA 项目。

## 收尾与发布

正式补丁需要与当前混合工作树隔离验证时，先建立只含源码与文档的显式清单，再运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify_clean_patch.ps1 -ManifestPath .\tmp\formal-patch.txt -RetainEnvironment
```

该入口在 `tmp/clean-patch` 创建独立 worktree 与 index，只应用清单中的文件，复制受控依赖并验证本地模块完整性、Python 编译、入口导入和前端生产构建。不得用 `git status` 自动推导正式补丁。保留环境时也不复制业务库或源文件夹中的工作簿。补丁工作树含隔离回归入口和前端构建脚本时，回执会列出完整双版本合成回归命令。缺少这些脚本时仅完成基础检查。核对结果后使用回执中的清理命令移除临时工作树。此流程不发布、不重启服务。

跨前后端收口后，在项目根运行全量隔离检查。将命令输出中的回执文件名填入 `$receipt`，无需带目录。常规开发到此结束。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_quality_checks.ps1
```

回执绑定受检源码、受控依赖清单、Python 和 Node 版本、平台、构建产物及完成日志。执行中途源文件变化会使本轮失效。回执只作本地一致性校验，发布仍须有对应批次的明确授权。只有日志完整、当前来源未变的完整回归才能复用。仅检查可运行第一行，第二行会发布并重启本仓库服务。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_quality_checks.ps1 -Receipt $receipt
powershell -ExecutionPolicy Bypass -File .\scripts\run_quality_checks.ps1 -Publish -Receipt $receipt
```

发布前重新构建当前工作树，要求本次包与双版本验收包逐字节一致。静态包交换与恢复见[双版本发布与回滚](../runbooks/server.md#双版本发布与回滚)。验证独立合成实例的完整主题矩阵时另用 `-Synthetic -Url $fixtureUrl`。此模式会在临时沙盒切换并恢复主题，不能与发布合用。

正式稳定版另用下列入口。默认要求已获授权的完整恢复演练，没有演练授权时明确指定 `-SkipRestoreDrill`。下方命令跳过演练，仍会发布。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\release_check.ps1 -Publish -Receipt $receipt -SkipRestoreDrill
```

发布检查会以 `--require-git-snapshot` 重跑文档引用回归；Markdown 本地链接的目标必须已经进入 Git index，避免只提交旧文件删除和新索引、漏掉新文档或 Skill 资源。日常文档检查仍读取当前工作树，便于编辑过程中及时发现断链。

工作区有预期未提交改动时可用 `-SkipGitCleanCheck`，但仍需审查完整差异；该参数不会绕过文档 Git 快照检查。高风险操作前按 [备份恢复](../runbooks/backup-restore.md) 确认范围。

## 运行态通过标准

- `HEAD /` 与 `GET /` 返回 200；`/next`、`/next/` 及其子路径不重定向、不回退到根页面，返回 404。
- 在隔离合成实例上验证 `/api/dashboard-data` 与 `/api/system-status` 返回 200，系统状态 `ok=true`。
- 8765 只有一个属于当前 ABCD 仓库的监听进程。
- 前端已部署到唯一部署目录 `dashboard/`，浏览器控制台没有与本轮改动有关的 warning/error。
