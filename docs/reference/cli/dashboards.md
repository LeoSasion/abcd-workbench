# CLI：仪表盘、组件、筛选与视图

更新时间：2026-08-26

返回 [CLI 集成与维护参考](integration.md)。所有数据源平等；非文本组件必须显式绑定表、保存视图或关系。

以下示例都显式选择目标沙盒。若其所属用户工作区受密码保护，每次调用还必须在子命令前加入全局 `--auth-password-stdin`，并通过 stdin 提供正确密码；完整规则见 [工作区与认证](workspaces.md)。

## 看板

```powershell
python bi_cli.py --workspace <workspace-key> --json list-dashboards
python bi_cli.py --workspace <workspace-key> --json list-dashboards --dashboard <dashboard-key>
python bi_cli.py --workspace <workspace-key> --json add-dashboard --id weekly_sales --name "周度销售看板"
python bi_cli.py --workspace <workspace-key> --json copy-dashboard <source> --id weekly_sales_copy --name "周度销售副本"
python bi_cli.py --workspace <workspace-key> --json rename-dashboard weekly_sales --name "周度销售复盘"
python bi_cli.py --workspace <workspace-key> --json retarget-dashboard-widgets weekly_sales --table <table-key>
python bi_cli.py --workspace <workspace-key> --json remove-dashboard weekly_sales --yes
```

- 新建看板为空白页；复制保留组件、布局、筛选和每个组件的数据源。
- `retarget-dashboard-widgets` 是显式批量迁移，只处理普通表组件，跳过文本、关系和保存视图组件。
- 删除看板不删除数据源。`--origin agent --agent-managed` 只记录来源和可管理性，不绕过确认。

版本恢复默认预览，并在执行前保存当前快照：

```powershell
python bi_cli.py --workspace <workspace-key> --json dashboard-versions --dashboard <dashboard-key> --limit 20
python bi_cli.py --workspace <workspace-key> --json restore-dashboard-version --dashboard <dashboard-key> --version-id <id>
python bi_cli.py --workspace <workspace-key> --json restore-dashboard-version --dashboard <dashboard-key> --version-id <id> --yes
```

## 组件

推荐先预览再执行：

```powershell
python bi_cli.py --workspace <workspace-key> --json recommend-widgets --table <table-key> --limit 8
python bi_cli.py --workspace <workspace-key> --json add-recommended-widgets --dashboard <dashboard-key> --table <table-key> --limit 4
python bi_cli.py --workspace <workspace-key> --json add-recommended-widgets --dashboard <dashboard-key> --table <table-key> --limit 4 --yes
```

新增、修改、复制和删除：

```powershell
python bi_cli.py --workspace <workspace-key> --json add-widget --dashboard <dashboard-key> --type metric --table <table-key> --title "金额合计" --measure <amount-field> --agg sum --value-format currency
python bi_cli.py --workspace <workspace-key> --json add-widget --dashboard <dashboard-key> --type bar --table <table-key> --title "分类金额" --dimension <category-field> --measure <amount-field> --agg sum --sort-by metric --sort-direction desc --top-n 10
python bi_cli.py --workspace <workspace-key> --json add-widget --dashboard <dashboard-key> --type table --view <view-key> --title "筛选明细"
python bi_cli.py --workspace <workspace-key> --json set-widget <widget-id> --title "新标题" --top-n 10 --value-format currency
python bi_cli.py --workspace <workspace-key> --json set-widget <widget-id> --filter <field>:=:<value>
python bi_cli.py --workspace <workspace-key> --json set-widget <widget-id> --clear-filters
python bi_cli.py --workspace <workspace-key> --json copy-widget <widget-id> --dashboard <target-dashboard> --clear-filters
python bi_cli.py --workspace <workspace-key> --json remove-widget <widget-id> --yes
```

图表类型、字段要求和降级规则以 [图表能力注册表](../../../config/chart_capabilities.json) 为准。常用配置包括排序、Top N、数值格式、轴与图例标题、横竖方向、折线平滑/面积、饼/环形和交互开关。组件局部筛选、保存视图筛选与仪表盘筛选规则叠加；文本组件不查询数据。

## 筛选规则

网页保存的[滚动日期](../../product/scope.md#经营看板和日常复盘)在 `list-filters` 中带有 `rollingDays`，`value` 显示当前有效日期。复制看板和单独启停规则会保留滚动设置。显式修改筛选值会改为固定区间。更换来源、字段或运算符时需一并指定新值。

```powershell
python bi_cli.py --workspace <workspace-key> --json list-filters --dashboard <dashboard-key>
python bi_cli.py --workspace <workspace-key> --json add-filter --dashboard <dashboard-key> --table <table-key> --field <field> --operator equals --value <value>
python bi_cli.py --workspace <workspace-key> --json set-filter <filter-id> --dashboard <dashboard-key> --operator in --value <value-a>,<value-b>
python bi_cli.py --workspace <workspace-key> --json remove-filter <filter-id> --dashboard <dashboard-key> --yes
python bi_cli.py --workspace <workspace-key> --json remove-stale-filters --dashboard <dashboard-key> --yes
python bi_cli.py --workspace <workspace-key> --json clear-filters --dashboard <dashboard-key> --scope applicable --yes
```

`list-filters` 区分 applicable、stale 和 disabled。每条规则绑定 `sourceTableKey`；筛选字段既可以是物理字段，也可以是该数据表中已启用的附加字段。`add-filter` 的 `--table` 用来指定来源数据表，同名字段同时存在于多表且未指定来源时会拒绝，避免跨表误筛。

为 `list-filters`、`remove-stale-filters` 或 `clear-filters --scope applicable|stale` 显式传入 `--table` 时，只有已绑定该表的规则进入 applicable/stale 判定；其他表的规则和未绑定 `sourceTableKey` 的旧规则仍保留在完整 `filters` 列表中，但不会被该表作用域的清理误删。不传 `--table` 时使用当前看板组件的全部数据源，仍无法唯一解析来源的启用规则归为 stale。

网页的筛选中心和画布交互筛选器共用这些规则，并支持自动作用于兼容组件或只作用于选定组件。支持 `contains`、`equals`、`in`、`between`、`notEquals`、`gt/gte/lt/lte`、`empty/notEmpty`。

## 保存视图

```powershell
python bi_cli.py --workspace <workspace-key> --json list-views --table <table-key>
python bi_cli.py --workspace <workspace-key> --json copy-view <view-key> --name "复盘视图" --tag "常用筛选"
```

保存视图记录单表字段、筛选、排序和搜索状态。网页通过 `/api/table-query` 后端分页读取；导出使用完整视图口径，不只导出当前页。删除视图只删除配置，不删除源数据。

## 网页约定

- 编辑态的组件、属性、布局和筛选先进入草稿，保存后才持久化。
- 切换页面、刷新或打开其他资产时，未保存草稿必须先确认。
- 预览态禁用拖拽缩放，保留刷新、导出、筛选、双击联动和下钻。
- 普通图表单击选择、双击数据点联动；交互筛选器单击筛选，范围筛选在点击“应用范围”后生效。
- 人工和 AI 创建的组件在编辑态具有相同能力，来源标签只显示在看板元信息中。
