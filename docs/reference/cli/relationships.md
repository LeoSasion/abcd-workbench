# CLI：语义层与关系建模

更新时间：2026-12-12

返回 [CLI 集成与维护参考](integration.md)。关系配置不改写原始表；跨表分析必须能追溯到字段映射、过滤、预聚合和验证结果。

以下示例都显式选择目标沙盒。若其所属用户工作区受密码保护，每次调用还必须在子命令前加入全局 `--auth-password-stdin`，并通过 stdin 提供正确密码；完整规则见 [工作区与认证](workspaces.md)。

## 语义

```powershell
python bi_cli.py --workspace <workspace-key> --json infer-semantics
python bi_cli.py --workspace <workspace-key> --json infer-semantics --table <table-key> --yes
python bi_cli.py --workspace <workspace-key> --json list-semantics --table <table-key>
python bi_cli.py --workspace <workspace-key> --json set-semantic <table-key> <field> --role measure --usage aggregatable --tag amount
```

LLM 只负责匹配和解释；本地编译器、查询器和白名单执行器决定最终口径与动作。全局模型配置与凭据边界见 [CLI 集成与维护参考](integration.md#全局模型配置)。

## 推荐、保存与预览

```powershell
python bi_cli.py --workspace <workspace-key> --json recommend-relationships --limit 20
python bi_cli.py --workspace <workspace-key> --json list-relationships
python bi_cli.py --workspace <workspace-key> --json preview-relationship --left-table <left-table> --right-table <right-table> --map <left-field>:<right-field>
python bi_cli.py --workspace <workspace-key> add-relationship --name <name> --left-table <left-table> --right-table <right-table> --map <left-field>:<right-field> --join-type left
```

推荐只是候选。`list-relationships` 返回 `usedByWidgets`；修改或删除被引用关系前先检查影响范围。

复合关系重复传入 `--map`，全部字段按 AND 匹配，空复合键不互相连接。右表限定在预聚合前执行，预聚合按完整复合键压缩右表：

```powershell
python bi_cli.py --workspace <workspace-key> add-relationship `
  --name "订单退款关系" `
  --left-table <orders-table> `
  --right-table <aftersales-table> `
  --map "主订单编号:订单号" `
  --map "商品ID:商品ID" `
  --map "商家编码:商家编码" `
  --relation-filter "right:售后状态:contains:退款成功" `
  --pre-aggregate "退商品金额（元）:sum" `
  --pre-aggregate "退运费金额（元）:sum" `
  --pre-aggregate "退税费金额（元）:sum" `
  --join-type left
```

关系预览至少检查：联合匹配率、左右空键、左右复合键重复、未匹配左表行、关联前后膨胀率和声明指标对账差额。匹配率高不能替代金额对账；膨胀率异常或差额不为 0 时不能沉淀跨表指标。

`sum`、`count`、`avg`、`min`、`max` 只接受字段配置和语义均允许、且非空样本可安全转换的数值字段。文本、日期、标识、状态、维度、混合或明确标记为不可聚合的字段必须使用 `none`；CLI、HTTP 保存、预览和运行时查询都会拒绝非法组合，避免把不可转换文本静默计为 `0`。

给左表补充右表原值时，使用 `none` 表示“不计算（唯一匹配）”：

```powershell
python bi_cli.py --workspace <workspace-key> preview-relationship `
  --left-table <left-table> `
  --right-table <right-table> `
  --map <left-key>:<right-key> `
  --pre-aggregate "<right-field>:none" `
  --join-type lookup
```

该模式只要求实际匹配到左表的右侧复合键唯一。左表键可重复，右表行数可多于左表，未匹配的右表键也可重复；若任一左表行会匹配多条右表记录，预览不会通过，关系查询和明细补字段也会在运行时拒绝，不能静默选取其中一条。

数据刷新后会自动重验保存关系；历史可用 `relationship-validation-history` 查看。

## 查询与组件

```powershell
python bi_cli.py --workspace <workspace-key> --json query-relationship --relationship <relation-key> --group left:<dimension> --measure right:<measure> --agg sum --limit 10
python bi_cli.py --workspace <workspace-key> --json query-relationship --relationship <relation-key> --group left:<dimension> --agg match-rate --minimum-group-count 10 --sort-by metric --sort-direction desc --limit 10
python bi_cli.py --workspace <workspace-key> add-relationship-widget --dashboard <dashboard-key> --type bar --relationship <relation-key> --group left:<dimension> --measure right:<measure> --agg sum
```

筛选写作 `left:字段:操作符:值` 或 `right:字段:操作符:值`。`--minimum-group-count` 在聚合后、排序和 Top N 前排除样本不足分组，不等同于行筛选。

`match-rate` 逐组返回 `匹配行数` 和 `分母行数`。`sqlShape.denominatorScope` 为 `all-left` 或 `post-join-filtered-left`，`rightFilterAfterJoin` 标记是否在关联后筛选了右表。来源限定、查询筛选和金额重复归因的区别见[关联建模](../../product/relationship-modeling.md#金额对账与匹配率)。预览对账中的 `duplicateAttributionGroups`、`duplicateAttributionTotal` 分别记录重复归因的组数与不相抵的影响金额。查询报错时保留原定义，按同一范围重新验证。

关系组件保存全部映射、关系过滤、预聚合、字段来源和聚合。存在同签名关系时绑定 `relationKey`；历史组件可先预览再回填：

```powershell
python bi_cli.py --workspace <workspace-key> --json link-relationship-widgets
python bi_cli.py --workspace <workspace-key> --json link-relationship-widgets --yes
```

## 删除与索引

```powershell
python bi_cli.py --workspace <workspace-key> remove-relationship <relation-key> --yes
python bi_cli.py --workspace <workspace-key> --json recommend-indexes --limit 20
python bi_cli.py --workspace <workspace-key> create-index <table-key> <field> --yes
```

被组件引用的关系默认拒绝删除；只有用户确认保留组件独立配置时才使用 `--force`。索引不改变业务值，但会增加导入写入成本，应基于真实筛选、排序、关联或基准结果创建。
