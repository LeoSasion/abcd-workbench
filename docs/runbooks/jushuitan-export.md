# 聚水潭导出采集（暂停）

状态：暂停，2026-08-27 核对。聚水潭网页自动采集及其直接脚本入口均未恢复；这与 [产品总纲](../product/scope.md#不在当前范围) 中 ERP、API、database connector 执行器保持暂停的边界一致。

## 当前行为

- 网页端的配置、dry-run 和启动入口 fail-closed，不会创建运行目录或启动浏览器。
- 直接执行 `scripts/jushuitan_export_automation.mjs` 只允许查看 `--help`；其他调用在读取配置、创建目录或加载 Playwright 前返回 `JUSHUITAN_EXECUTOR_PAUSED`。
- 旧的全局 `tmp/jushuitan/`、`exports/jushuitan/` 与浏览器 profile 不构成工作区隔离边界，不得作为可运行入口或跨工作区复用。

## 暂停期间

用户自行从已授权系统手工导出的 CSV 或 Excel 工作簿，只能作为普通本地文件走标准预检和导入流程；见 [CLI 导入与 connector](../reference/cli/imports.md)。不得把账号、密码、验证码、Cookie、短信内容、浏览器登录态、业务导出、截图或回执提交到 Git。

## 恢复条件

只有用户明确恢复该方向后才能重新开发。恢复前必须先完成 `userWorkspaceKey` 与 `workspaceKey` 双重隔离，包括配置、浏览器 profile、运行状态、日志、导出和回执；同时保留 owner 权限、明确确认、审计、路径安全以及不绕过验证码、二次验证、权限或风控的约束。恢复后的事实再同步到本手册和 [产品路线图](../product/roadmap.md)。
