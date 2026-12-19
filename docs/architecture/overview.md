# 系统架构与改动入口

## 入口和依赖方向

Classic 和 Studio 在同一个 React 应用里运行。浏览器通过 HTTP 调用 [dashboard_server.py](../../dashboard_server.py)。本地命令从 [bi_cli.py](../../bi_cli.py) 进入。两个 Python 入口分别负责接收参数、确定调用者和工作区、安排事务并返回结果。共享的业务模块接收明确的参数或连接，不导入这两个入口。

| 要改的行为 | 从哪里读起 | 回归重点 |
| --- | --- | --- |
| 切换 Classic 和 Studio | [InterfaceMode.tsx](../../frontend/src/InterfaceMode.tsx) 读取当前标签页的 `ui`。两版共享 [App.tsx](../../frontend/src/App.tsx) 组织的工作区和仪表盘草稿 | [双版浏览器检查](../../scripts/visual-check-interfaces.mjs)覆盖版本切换与草稿 |
| 本机 HTTP 连接与请求体 | [local_http.py](../../local_http.py) 处理本机来源、连接上限、超时与请求体。每次请求重置缓存，JSON 在分发前解析一次。服务端声明上传路由和媒体类型，负责工作区上下文、角色和响应头 | [请求作用域回归](../../scripts/regression_workspace_request_scope.py)检查异常后的清理，[HTTP 角色回归](../../scripts/regression_workspace_http_roles.py)检查来源、上传、错误码和连接复用 |
| 解析工作区、打开业务库 | [工作区注册表](../../workspace_registry.py)解析归属和路径，[数据库连接](../../workspace_database.py)按存储描述符打开业务库。注册表、连接和请求必须指向同一对工作区键 | [工作区回归](../../scripts/regression_workspace_registry.py)核对路径、隔离和恢复，[HTTP 角色回归](../../scripts/regression_workspace_http_roles.py)核对权限 |
| 诊断关系和跨表组件 | [relationship_tools.py](../../relationship_tools.py) 的 `RelationshipConfigCheck` 检查两张表、连接类型、映射和关系合同。CLI 和[系统体检](../../system_status_service.py)分别决定诊断级别、解码顺序和查询缓存范围 | [复合关系回归](../../scripts/regression_relationship_composite_scope.py)核对错误和警告及其顺序 |
| 本机抖音登录桥接 | [douyin_bridge.py](../../douyin_bridge.py) 根据显式双键区分浏览器配置和请求，核验响应归属。HTTP 入口保留所有者检查和写入审计。CLI 在联系桥接前核对目标数据库归属 | 工作区与 HTTP 角色回归使用模拟桥接，覆盖错配、拒绝访问和回执脱敏 |
| 达人同步与差异确认 | [talent_sync_service.py](../../talent_sync_service.py) 接收双键与当前连接，处理表同步、昵称写入、差异确认和回执。在线查询留在 HTTP 入口，确认时复核已捕获的值 | [工作区回归](../../scripts/regression_workspace_registry.py)覆盖双键错配、重复提交、数据变化和审计失败回滚 |

## 仪表盘创建、复制与筛选

- HTTP 与 CLI 用 [dashboard_pages.py](../../dashboard_pages.py) 创建初始配置，用 [bi_metadata.py](../../bi_metadata.py) 统一创建来源和可管理标记。两个入口各自处理名称、键冲突、授权和请求回放。复制时，页面模块为组件生成新键，并同步改写布局和筛选引用。
- [dashboard_filters.py](../../dashboard_filters.py) 按启用组件和关系两侧的数据源判断筛选状态。CLI 解析用户指定的表名，在展示副本上展开滚动日期。清理时按 ID 修改原配置，保留其余规则的原值和扩展字段。
- [dashboard_widget_config.py](../../dashboard_widget_config.py) 负责组件的字段选择、标题、布局、推荐与改绑规则。CLI 在当前命令内按需读取字段和表名，执行写入、版本记录和审计。提交完成后再刷新派生数据。
- [存储与审计回归](../../scripts/regression_product_hardening.py)覆盖复制引用、滚动日期、指定表清理和审计回滚。[组件命令回归](../../scripts/regression_agent_widget_idempotency.py)核对重复请求和单次推荐中的字段读取次数。

## 从编辑组件到保存仪表盘

1. [组件操作](../../frontend/src/useDashboardWidgetActions.ts)把新增、编辑、复制、粘贴和删除应用到[当前草稿](../../frontend/src/useDashboardDraft.ts)。工具栏复制和键盘粘贴共享插入位置与选中逻辑，各自决定副本内容。
2. [dashboardApi.ts](../../frontend/src/dashboardApi.ts) 将保存请求发往 `POST /api/dashboard-modules`。服务端 `DashboardHandler.save_dashboard_modules` 检查角色、请求和追加操作的确认标识。
3. [dashboard_save.py](../../dashboard_save.py) 将组件、布局和筛选整理为待保存配置。处理器使用当前连接校验原始滚动筛选、规范化关系并核对分析结果。需要校验 WebAgent 授权时，用对账后的行和已保存状态计算拟写入快照，交回处理器验证。
4. 处理器协调审计和事务，[dashboard_schema.py](../../dashboard_schema.py) 负责读写存储行。修改保存格式时，同时检查普通保存、追加和重复提交。对应测试见[仪表盘编辑回归](../../scripts/dashboard_edit_checks.py)和[前端草稿请求回归](../../scripts/regression_frontend_dashboard_requests.mjs)。

## 相关边界

工作区认证与生命周期见[工作区模型](workspaces.md)。Agent 权限见[三层 Agent 体系](agent-system.md)。异步任务状态与回执见[统一任务运行时](operation-runtime.md)。开发和验收命令见[质量检查](../quality/checks.md)，发布操作见[服务手册](../runbooks/server.md)。
