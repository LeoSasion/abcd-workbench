# 分析验证流程

用于业务结论或分析图表，按问题选取必要证据，不机械执行全部查询。

- 作用域或数据上下文不明确时，用 `status`、`list-tables` 和相关表的 `inspect-table` 核实双工作区、字段、粒度与新鲜度。
- 使用既有指标、附加字段或关系时，分别通过 `list-metrics`、`list-calculated-fields`、`list-relationships` 检查相关定义；简单单表查询不要求遍历全部资产。
- 跨表分析先做单表对账，并预览相关关系，核对复合键、空键、重复键、未匹配、膨胀率及金额差额。
- 结论必须明确所需的时间字段、状态、分子/分母、金额组成、聚合、单位和空值处理。区分已验证事实、推断和无法直接对账的部分。

当前有效领域包由产品设置解析；需要领域判断时使用产品返回的已验证 WebAgent 资源，不根据表名猜测或静默切换包。

通过受控命令查询，参数以对应 `--help` 为准；受保护工作区每次仍需全局 `--auth-password-stdin`：

```powershell
python bi_cli.py --workspace <workspace-key> --json query-table --table <table-key> --mode detail --limit 100 --offset 0
python bi_cli.py --workspace <workspace-key> --json query --table <table-key> --group <dimension> --measure <measure> --agg sum
python bi_cli.py --workspace <workspace-key> --json ask "<analysis request>"
```

聚合意图包括 `count`、`count-distinct`、`sum`、`avg`、`min`、`max`。`ask` 使用受控本地 Scheduler；歧义匹配和建议文本不能直接执行，仍需结构化确认与回执。
