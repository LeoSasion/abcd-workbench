# 业务分析工具与数据路径说明

仅在用户要求 CodingAgent 得出业务数据分析结论时读取；代码审查、文档编辑和合成夹具测试不触发本流程。

读取业务数据前，简要说明拟用的插件或独立 Skill、具体 Skill、执行工具、数据访问路径，以及是否走 CLIAgent。区分插件与插件内的 Skill，例如 `Data Analytics` 与 `data-analytics:product-business-analysis`。

切换关键工具或数据路径时先说明变化；最终按实际执行情况报告来源和验证限制，不必重复完整声明。以下格式可按任务合并为一句话：

```text
分析框架：<插件或独立 Skill>
具体 Skills：<实际路由的 Skill，无则写“无”>
执行工具：<连接器、Python/SQL、电子表格、脚本或其他工具>
数据路径：<数据源及受控访问路径>
CLIAgent：<是/否>
```
