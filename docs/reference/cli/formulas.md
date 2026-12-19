# CLI：指标、附加字段与公式计算

更新时间：2026-07-30

返回 [CLI 集成与维护参考](integration.md)。可复用口径保存在元数据层；组件自定义公式只属于当前组件。

以下示例都显式选择目标沙盒。若其所属用户工作区受密码保护，每次调用还必须在子命令前加入全局 `--auth-password-stdin`，并通过 stdin 提供正确密码；完整规则见 [工作区与认证](workspaces.md)。

## 指标

```powershell
python bi_cli.py --workspace <workspace-key> --json infer-metrics
python bi_cli.py --workspace <workspace-key> --json infer-metrics --yes
python bi_cli.py --workspace <workspace-key> --json list-metrics --table <table-key>
python bi_cli.py --workspace <workspace-key> --json add-metric --name <name> --table <table-key> --field <field> --agg sum --time-field <date-field> --value-format currency
python bi_cli.py --workspace <workspace-key> --json query-metric <metric-key> --time-grain month
```

删除数据源后若存在失效语义或指标，先预览再清理：

```powershell
python bi_cli.py --workspace <workspace-key> --json prune-ai-metadata
python bi_cli.py --workspace <workspace-key> --json prune-ai-metadata --yes
```

## 附加字段与公式计算

```powershell
python bi_cli.py --workspace <workspace-key> --json list-calculated-fields --table <table-key>
python bi_cli.py --workspace <workspace-key> --json add-calculated-field --table <table-key> --name 退款金额比例 --formula "SAFE_DIVIDE([退商品金额（元）],[应付金额（元）])" --value-type number --value-format percent --origin manual
```

附加字段不是源表物理列。`附加字段` 逐行计算并加入明细，可用于展示、筛选、排序和后续聚合；`公式计算` 先汇总再计算，用于比率和管理口径，只适合指标卡或支持公式口径的看板组件。保存前必须预览样例。

安全 DSL 支持字段引用、四则运算、比较、`IF`、`ABS`、`ROUND`、`COALESCE`、`CONCAT`、`SAFE_DIVIDE`；公式计算额外支持 `SUM`、`AVG`、`MIN`、`MAX`、`COUNT`、`COUNT_DISTINCT`。不接受任意 SQL。

组件“自定义公式”通过 `metricFormulaText` 临时执行，不创建全局口径。稳定复用后再提升为附加字段或公式计算。被指标或组件引用的口径不能直接停用或删除。

## 比例与单位

- 比例内部统一使用 0-1：`20%`、`百分之二十` 和 `0.2` 等价。
- `退款比例 < 20%` 编译为 `SAFE_DIVIDE(...) < 0.2`，不能写 `< 20`。
- 比较前不为显示精度执行 `ROUND`；先按原始值筛选，显示阶段再控制小数位。
- 直接用原表文本字段与数字字面量做 `=` 或 `!=` 比较时，普通十进制文本按有效数字匹配。例如 `[金额] = 1.2` 可匹配 `001.20`。编号需要保留前导零时使用带引号的文本，例如 `[编号] = "001"`。数值运算中的空白按缺失值处理，需补零时显式写 `COALESCE([金额], 0)`。
- 依据 `currency/count/ratio/percent/date/duration/text/identifier/unknown` 量纲判断字段，不能只看名称关键词。
