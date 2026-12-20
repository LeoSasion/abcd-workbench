"""受控 CLI 的参数和帮助，按业务分组，按原顺序注册命令。"""
from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from pathlib import Path

from connector_sync import FILE_CONNECTOR_TYPE, VALID_CONNECTOR_STATUSES, VALID_CONNECTOR_TYPES
from dashboard_widget_config import VALID_RELATIONSHIP_WIDGET_TYPES, VALID_WIDGET_AGGREGATIONS, VALID_WIDGET_TYPES
from llm_client import DEEPSEEK_BASE_URL, DEFAULT_DEEPSEEK_REASONING_EFFORT
from llm_config_registry import (
    DEEPSEEK_API_KEY_ENV_NAMES,
    DEEPSEEK_MODEL_IDS,
    DEFAULT_DEEPSEEK_MODEL,
    LEGACY_DEEPSEEK_MATCH_MODEL,
)
from relationship_tools import VALID_RELATION_AGGREGATIONS, VALID_RELATION_JOIN_TYPES


VALID_AGGREGATIONS = {"count", "count-distinct", "sum", "avg", "min", "max"}
DASHBOARD_FILTER_OPERATORS = {"contains", "equals", "in", "between", "notEquals", "gt", "gte", "lt", "lte", "empty", "notEmpty"}
VALID_COLOR_PALETTES = {"default", "fresh", "warm", "contrast", "mono"}
VALID_BAR_ORIENTATIONS = {"vertical", "horizontal"}
VALID_PIE_SHAPES = {"donut", "pie"}
VALID_SORT_BY = {"metric", "dimension"}
VALID_RANKING_MODES = {"standard", "ranked"}
VALID_CONNECTOR_IMPORT_MODES = {"auto", "create", "merge", "append", "replace"}


def _widget_identity(command: argparse.ArgumentParser) -> None:
    command.add_argument("--id", default="", help="自定义组件 ID")
    command.add_argument("--title", default="", help="组件标题")
    command.add_argument("--subtitle", default=None, help="组件副标题")


def _sort_arguments(command: argparse.ArgumentParser) -> None:
    command.add_argument("--sort-by", default="metric", choices=sorted(VALID_SORT_BY), help="排序依据：metric 按指标值，dimension 按维度名")
    command.add_argument("--sort-direction", default="desc", choices=["asc", "desc"], help="排序方向")


def _widget_format(command: argparse.ArgumentParser) -> None:
    command.add_argument("--top-n", type=int, default=12, help="图表最多展示多少组")
    command.add_argument("--value-format", default="auto", choices=["auto", "plain", "compact", "currency", "percent"], help="数值格式")
    command.add_argument("--decimal-places", type=int, default=2, help="小数位")
    command.add_argument("--table-column-limit", type=int, default=6, help="明细表默认列数")


def _widget_appearance(command: argparse.ArgumentParser) -> None:
    command.add_argument("--hide-legend", action="store_true", help="隐藏图例")
    command.add_argument("--hide-axis", action="store_true", help="隐藏坐标轴")
    command.add_argument("--show-data-label", action="store_true", help="显示数据标签")
    command.add_argument("--ranking-mode", default="standard", choices=sorted(VALID_RANKING_MODES), help="柱状图展示模式")
    command.add_argument("--x-axis-title", default="", help="X 轴标题")
    command.add_argument("--y-axis-title", default="", help="Y 轴标题")
    command.add_argument("--legend-title", default="", help="图例名称")
    command.add_argument("--color-palette", default="default", choices=sorted(VALID_COLOR_PALETTES), help="图表配色")
    command.add_argument("--bar-orientation", default="vertical", choices=sorted(VALID_BAR_ORIENTATIONS), help="柱状图方向")
    command.add_argument("--no-line-smooth", action="store_true", help="关闭折线平滑")
    command.add_argument("--area-fill", action="store_true", help="折线图显示面积填充")
    command.add_argument("--pie-shape", default="donut", choices=sorted(VALID_PIE_SHAPES), help="饼图形态")


def _relationship_source(command: argparse.ArgumentParser) -> None:
    command.add_argument("--relationship", default="", help="已保存的关系 ID")
    command.add_argument("--left-table", default="", help="左侧数据表、模块键或前端名称")
    command.add_argument("--right-table", default="", help="右侧数据表、模块键或前端名称")
    command.add_argument("--map", action="append", default=[], help="字段映射，格式 左字段:右字段；同名字段可只写字段名")
    command.add_argument("--relation-filter", action="append", default=[], help="关系级右表限定，格式 right:字段:操作符:值")
    command.add_argument("--pre-aggregate", action="append", default=[], help="右表按复合键处理字段，格式 字段:聚合方式；非数值字段仅支持 none 且要求唯一匹配")
    command.add_argument("--join-type", default="left", choices=sorted(VALID_RELATION_JOIN_TYPES), help="关系类型")


def _audit_key(command: argparse.ArgumentParser, *, help_text: str | None = "审计幂等键；重试时复用") -> None:
    command.add_argument(
        "--request-key",
        "--request-id",
        dest="request_key",
        default="",
        help=help_text,
    )


def _add_system(subparsers: argparse._SubParsersAction) -> None:
    ask = subparsers.add_parser("ask", help="把自然语言需求转换为安全 CLI 操作建议，不直接写入数据")
    ask.add_argument("prompt", nargs=argparse.REMAINDER, help="自然语言需求")

    subparsers.add_parser("status", help="巡检当前数据源、视图、仪表盘、导入任务和配置健康")

    system_events_cmd = subparsers.add_parser("system-events", help="查看最近系统运行事件")
    system_events_cmd.add_argument("--limit", type=int, default=50)

    audit_events_cmd = subparsers.add_parser("audit-events", help="查看当前沙盒的操作审计记录")
    audit_events_cmd.add_argument("--limit", type=int, default=100)


def _add_workspaces(subparsers: argparse._SubParsersAction) -> None:
    list_user_workspaces_cmd = subparsers.add_parser("list-user-workspaces", help="列出用户工作区；不显示密码哈希")
    list_user_workspaces_cmd.add_argument(
        "--status", choices=["active", "archived", "all"], default="active", help="按生命周期状态过滤"
    )

    rename_user_workspace_cmd = subparsers.add_parser("rename-user-workspace", help="修改用户工作区显示名；默认只预览")
    rename_user_workspace_cmd.add_argument("user_workspace", help="用户工作区键")
    rename_user_workspace_cmd.add_argument("--name", required=True, help="新的显示名")
    rename_user_workspace_cmd.add_argument("--yes", action="store_true", help="确认改名")
    _audit_key(rename_user_workspace_cmd, help_text=None)

    archive_user_workspace_cmd = subparsers.add_parser(
        "archive-user-workspace",
        help="归档用户工作区及其全部沙盒；默认只预览",
    )
    archive_user_workspace_cmd.add_argument("user_workspace", help="用户工作区键")
    archive_user_workspace_cmd.add_argument("--yes", action="store_true", help="确认归档")
    _audit_key(archive_user_workspace_cmd, help_text=None)
    archive_user_workspace_cmd.add_argument(
        "--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数"
    )

    restore_user_workspace_cmd = subparsers.add_parser(
        "restore-user-workspace",
        help="恢复回收站中的用户工作区；默认只预览",
    )
    restore_user_workspace_cmd.add_argument("user_workspace", help="用户工作区键")
    restore_user_workspace_cmd.add_argument("--yes", action="store_true", help="确认恢复")
    _audit_key(restore_user_workspace_cmd, help_text=None)
    restore_user_workspace_cmd.add_argument(
        "--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数"
    )

    list_workspace_members_cmd = subparsers.add_parser("list-workspace-members", help="列出用户工作区成员和角色")
    list_workspace_members_cmd.add_argument("user_workspace")

    set_workspace_member_cmd = subparsers.add_parser("set-workspace-member", help="新增或更新用户工作区成员角色")
    set_workspace_member_cmd.add_argument("user_workspace")
    set_workspace_member_cmd.add_argument("member")
    set_workspace_member_cmd.add_argument("--name", required=True)
    set_workspace_member_cmd.add_argument("--role", choices=["owner", "editor", "viewer"], required=True)
    set_workspace_member_cmd.add_argument("--disabled", action="store_true")
    set_workspace_member_cmd.add_argument("--password-stdin", action="store_true", help="从标准输入读取一行成员独立密码")
    set_workspace_member_cmd.add_argument("--yes", action="store_true")
    _audit_key(set_workspace_member_cmd, help_text=None)

    create_user_workspace_cmd = subparsers.add_parser("create-user-workspace", help="创建用户工作区及其首个沙盒工作区")
    create_user_workspace_cmd.add_argument("--name", required=True, help="负责人、部门或公司名称")
    create_user_workspace_cmd.add_argument("--source-workspace", default="", help="用于复制数据库结构的源工作区；默认使用当前默认工作区")
    create_password_group = create_user_workspace_cmd.add_mutually_exclusive_group()
    create_password_group.add_argument("--password-stdin", action="store_true", help="从标准输入读取一行新工作区密码")
    create_password_group.add_argument("--no-password", action="store_true", help="明确确认创建无密码用户工作区")
    _audit_key(create_user_workspace_cmd, help_text=None)

    list_workspaces_cmd = subparsers.add_parser("list-workspaces", help="列出指定用户工作区下的工作区及健康摘要")
    list_workspaces_cmd.add_argument("--user-workspace", default="", help="只列出该用户工作区的内容")
    list_workspaces_cmd.add_argument(
        "--status", choices=["active", "archived", "all"], default="all", help="按生命周期状态过滤"
    )

    rename_workspace_cmd = subparsers.add_parser("rename-workspace", help="修改沙盒工作区显示名；默认只预览")
    rename_workspace_cmd.add_argument("workspace", help="工作区键")
    rename_workspace_cmd.add_argument("--name", required=True, help="新的显示名")
    rename_workspace_cmd.add_argument("--yes", action="store_true", help="确认改名")
    _audit_key(rename_workspace_cmd, help_text=None)

    create_workspace_cmd = subparsers.add_parser("create-workspace", help="创建空白工作区或复制现有工作区")
    create_workspace_cmd.add_argument("--name", required=True, help="工作区名称")
    create_workspace_cmd.add_argument("--mode", choices=["blank", "clone"], default="clone", help="空白创建或复制源工作区")
    create_workspace_cmd.add_argument("--source-workspace", default="", help="提供结构或复制内容的源工作区键；默认使用所属用户的默认工作区")
    create_workspace_cmd.add_argument("--user-workspace", default="", help="目标用户工作区；必须与源数据环境属于同一父级")
    create_workspace_cmd.add_argument("--yes", action="store_true", help="确认创建")
    create_workspace_cmd.add_argument("--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数")
    _audit_key(create_workspace_cmd, help_text=None)

    archive_workspace_cmd = subparsers.add_parser("archive-workspace", help="归档工作区；默认只预览")
    archive_workspace_cmd.add_argument("workspace", help="工作区键")
    archive_workspace_cmd.add_argument("--yes", action="store_true", help="确认归档")
    _audit_key(archive_workspace_cmd, help_text=None)
    archive_workspace_cmd.add_argument("--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数")

    restore_workspace_cmd = subparsers.add_parser("restore-workspace", help="恢复回收站中的工作区；默认只预览")
    restore_workspace_cmd.add_argument("workspace", help="工作区键")
    restore_workspace_cmd.add_argument("--yes", action="store_true", help="确认恢复")
    _audit_key(restore_workspace_cmd, help_text=None)
    restore_workspace_cmd.add_argument("--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数")

    delete_workspace_cmd = subparsers.add_parser("delete-workspace", help="彻底删除回收站中的工作区；默认只预览")
    delete_workspace_cmd.add_argument("workspace", help="工作区键")
    delete_workspace_cmd.add_argument("--yes", action="store_true", help="确认永久删除数据库和全部配置")
    delete_workspace_cmd.add_argument(
        "--confirm-name",
        default="",
        metavar="CURRENT_FULL_NAME",
        help="永久删除时再次输入对象当前完整名称；必须与 --yes 同时使用并完全一致",
    )
    _audit_key(delete_workspace_cmd, help_text=None)
    delete_workspace_cmd.add_argument("--timeout-seconds", type=float, default=900, help="等待在线服务终态的秒数")

    list_snapshots_cmd = subparsers.add_parser("list-workspace-snapshots", help="列出一个沙盒的恢复点")
    list_snapshots_cmd.add_argument("workspace", help="工作区键")
    list_snapshots_cmd.add_argument(
        "--status", choices=["ready", "invalid", "missing", "all"], default="all", help="按校验状态过滤"
    )

    verify_snapshot_cmd = subparsers.add_parser("verify-workspace-snapshot", help="完整校验一个沙盒恢复点")
    verify_snapshot_cmd.add_argument("workspace", help="源工作区键")
    verify_snapshot_cmd.add_argument("snapshot", help="恢复点键")

    create_snapshot_cmd = subparsers.add_parser("create-workspace-snapshot", help="创建手动恢复点；默认只预览")
    create_snapshot_cmd.add_argument("workspace", help="源工作区键")
    create_snapshot_cmd.add_argument("--label", default="", help="恢复点标签")
    create_snapshot_cmd.add_argument("--yes", action="store_true", help="确认创建并完整校验")
    _audit_key(create_snapshot_cmd, help_text=None)


def _add_sources(subparsers: argparse._SubParsersAction) -> None:
    douyin_auth = subparsers.add_parser("douyin-auth", help="抖音登录桥接：启动电脑端本地浏览器、提取二维码图片资源")
    douyin_auth.add_argument("--keyword", default="", help="打开抖音登录页时使用的上下文关键词")
    douyin_auth.add_argument("--status", action="store_true", help="只查看当前桥接状态")
    douyin_auth.add_argument("--show-qr", action="store_true", help="切换到二维码登录并保存二维码图片")
    douyin_auth.add_argument("--phone", default="", help="备用：把手机号转发到本机官方抖音登录页，不保存")
    douyin_auth.add_argument("--sms-code", default="", help="备用：把短信验证码转发到本机官方抖音登录页，不保存")
    douyin_auth.add_argument("--qr-output", default="", help="二维码图片输出路径，默认 tmp/douyin_auth_qr.png")
    douyin_auth.add_argument("--no-interactive", action="store_true", help="兼容旧脚本参数；不会主动询问手机号和验证码")

    subparsers.add_parser("list-tables", help="列出前端导航中的数据表")

    rename_source = subparsers.add_parser("rename-source", help="重命名左侧数据源显示名，不改物理表和业务明细")
    rename_source.add_argument("source", help="数据源名称、moduleKey 或 table_xx")
    rename_source.add_argument("--name", required=True, help="新的数据源显示名")
    _audit_key(rename_source)

    delete_source = subparsers.add_parser("delete-source", help="预检或删除数据源物理表及相关配置；默认只预检")
    delete_source.add_argument("source", help="数据源名称、moduleKey 或 table_xx")
    delete_source.add_argument("--yes", action="store_true", help="确认删除；不加时只输出影响预检")
    _audit_key(delete_source)

    inspect_table = subparsers.add_parser("inspect-table", help="查看数据表字段、视图和导入策略")
    inspect_table.add_argument("table", help="表名、模块键或 table_xx")

    set_field_config = subparsers.add_parser("set-field-config", help="修改单个字段的显示名、默认显示、筛选和排序配置")
    set_field_config.add_argument("table", help="表名、模块键或 table_xx")
    set_field_config.add_argument("--field", required=True, help="字段名")
    set_field_config.add_argument("--label", default=None, help="显示名；不传则保留原值")
    set_field_config.add_argument("--visible", action="store_true", help="设为默认显示")
    set_field_config.add_argument("--hidden", action="store_true", help="设为默认隐藏")
    set_field_config.add_argument("--filterable", action="store_true", help="允许作为筛选字段")
    set_field_config.add_argument("--not-filterable", action="store_true", help="不作为筛选字段候选")
    set_field_config.add_argument("--sortable", action="store_true", help="允许排序")
    set_field_config.add_argument("--not-sortable", action="store_true", help="不作为排序字段")
    set_field_config.add_argument("--width", type=int, default=None, help="预览宽度，80-520")
    _audit_key(set_field_config)


def _add_semantics(subparsers: argparse._SubParsersAction) -> None:
    infer_semantics = subparsers.add_parser("infer-semantics", help="按字段名、类型和样本值推断字段语义；默认只预览")
    infer_semantics.add_argument("--table", default="", help="只推断某张数据源；默认全部数据源")
    infer_semantics.add_argument("--yes", action="store_true", help="写入字段语义配置")
    infer_semantics.add_argument("--overwrite-manual", action="store_true", help="覆盖人工设置的字段语义")
    _audit_key(infer_semantics)

    list_semantics_cmd = subparsers.add_parser("list-semantics", help="列出字段语义配置")
    list_semantics_cmd.add_argument("--table", default="", help="只列出某张数据源")

    set_semantic = subparsers.add_parser("set-semantic", help="人工设置单个字段的语义角色和分析用途")
    set_semantic.add_argument("table")
    set_semantic.add_argument("field")
    set_semantic.add_argument("--role", required=True, choices=["time", "measure", "dimension", "identifier", "status", "text"])
    set_semantic.add_argument("--tag", action="append", default=[], help="语义标签，可重复或逗号分隔")
    set_semantic.add_argument("--usage", action="append", default=[], help="分析用途，如 groupable,aggregatable,joinable,uniqueKeyCandidate；no- 前缀表示关闭")
    set_semantic.add_argument("--confidence", type=float, default=1.0)
    set_semantic.add_argument("--note", default="")
    _audit_key(set_semantic)

    infer_metrics = subparsers.add_parser("infer-metrics", help="根据字段语义推断常用指标；默认只预览")
    infer_metrics.add_argument("--table", default="", help="只推断某张数据源；默认全部数据源")
    infer_metrics.add_argument("--yes", action="store_true", help="写入指标定义")
    _audit_key(infer_metrics)

    list_metrics_cmd = subparsers.add_parser("list-metrics", help="列出已保存的指标口径")
    list_metrics_cmd.add_argument("--table", default="", help="只列出某张数据源")
    list_metrics_cmd.add_argument("--all", action="store_true", help="包含已停用指标")

    list_calculated = subparsers.add_parser("list-calculated-fields", help="列出附加字段；附加字段不属于源文件物理字段")
    list_calculated.add_argument("--table", default="", help="只列出某张数据源")
    list_calculated.add_argument("--all", action="store_true", help="包含已停用附加字段")

    add_calculated = subparsers.add_parser("add-calculated-field", help="新增或更新附加字段；不修改源表物理列")
    add_calculated.add_argument("--id", default="", help="附加字段键；更新时传入")
    add_calculated.add_argument("--table", required=True, help="目标数据表")
    add_calculated.add_argument("--name", required=True, help="附加字段名称")
    add_calculated.add_argument("--label", default="", help="显示名")
    add_calculated.add_argument("--formula", required=True, help="逐行计算公式")
    add_calculated.add_argument("--value-type", default="number", choices=["number", "text", "date", "boolean"])
    add_calculated.add_argument("--value-format", default="auto", choices=["auto", "number", "currency", "percent"])
    add_calculated.add_argument("--origin", default="manual", choices=["manual", "agent"])
    add_calculated.add_argument("--agent-managed", action="store_true")
    add_calculated.add_argument("--disabled", action="store_true")
    _audit_key(add_calculated)

    prune_ai = subparsers.add_parser("prune-ai-metadata", help="清理已删除数据源残留的字段语义和指标定义；默认只预览")
    prune_ai.add_argument("--yes", action="store_true", help="确认删除无效 AI 元数据")
    _audit_key(prune_ai)

    add_metric = subparsers.add_parser("add-metric", help="新增或更新一个指标口径")
    add_metric.add_argument("--id", default="", help="指标键；不传则自动生成")
    add_metric.add_argument("--name", required=True)
    add_metric.add_argument("--table", required=True)
    add_metric.add_argument("--field", default="")
    add_metric.add_argument("--agg", default="count", choices=["count", "count-distinct", "sum", "avg", "min", "max"])
    add_metric.add_argument("--time-field", default="")
    add_metric.add_argument("--filter", action="append", default=[], help="字段:操作符:值，可重复")
    add_metric.add_argument("--value-format", default="number", choices=["number", "currency", "percent"])
    add_metric.add_argument("--description", default="")
    _audit_key(add_metric)

    query_metric = subparsers.add_parser("query-metric", help="按已保存指标执行安全聚合查询")
    query_metric.add_argument("metric")
    query_metric.add_argument("--group", action="append", default=[], help="分组字段，时间字段可写 字段:month:别名")
    query_metric.add_argument("--time-grain", default="", choices=["", "day", "month", "quarter", "year"])
    query_metric.add_argument("--filter", action="append", default=[], help="字段:操作符:值，可重复")
    query_metric.add_argument("--sort", default="")
    query_metric.add_argument("--limit", type=int, default=100)


def _add_models(subparsers: argparse._SubParsersAction) -> None:
    llm_config = subparsers.add_parser("llm-config", help="查看、保存或测试全局 DeepSeek V4 配置")
    llm_config.add_argument("--set", action="store_true", help="保存全局 DeepSeek V4 配置")
    llm_config.add_argument("--test", action="store_true", help="测试当前全局模型连接；可与 --set 同时使用")
    llm_config.add_argument("--api-key", default="", help="API key；不会输出到结果中")
    llm_config.add_argument("--api-key-env", default=DEEPSEEK_API_KEY_ENV_NAMES[0], help="从环境变量读取 API key")
    llm_config.add_argument("--base-url", default=DEEPSEEK_BASE_URL)
    llm_config.add_argument("--model", default=DEFAULT_DEEPSEEK_MODEL)
    llm_config.add_argument("--match-model", default=LEGACY_DEEPSEEK_MATCH_MODEL)
    llm_config.add_argument("--model-variant", choices=tuple(DEEPSEEK_MODEL_IDS), default="", help="全局 DeepSeek V4 模型版本")
    llm_config.add_argument("--reasoning-effort", default=DEFAULT_DEEPSEEK_REASONING_EFFORT)
    llm_config.add_argument("--no-thinking", action="store_true")
    llm_config.add_argument("--request-key", "--request-id", dest="request_key", default="", help="审计幂等键；重试时复用")

    recommend_indexes_cmd = subparsers.add_parser("recommend-indexes", help="根据字段语义推荐 DuckDB ART 等值索引")
    recommend_indexes_cmd.add_argument("--table", default="", help="只推荐某张数据源")
    recommend_indexes_cmd.add_argument("--limit", type=int, default=30)
    _audit_key(recommend_indexes_cmd)

    create_index = subparsers.add_parser("create-index", help="为指定表字段创建推荐索引")
    create_index.add_argument("table")
    create_index.add_argument("field")
    create_index.add_argument("--dry-run", action="store_true", help="只校验并显示计划，不创建索引")
    create_index.add_argument("--yes", action="store_true")
    _audit_key(create_index)

    recommend_relations = subparsers.add_parser("recommend-relationships", help="根据字段语义和样本值推荐可保存的数据源关系")
    recommend_relations.add_argument("--limit", type=int, default=30)


def _add_views(subparsers: argparse._SubParsersAction) -> None:
    list_views = subparsers.add_parser("list-views", help="列出保存的表格视图")
    list_views.add_argument("--table", default="", help="只查看某张数据表的视图")

    copy_view = subparsers.add_parser("copy-view", help="复制一个保存视图及其字段、筛选、排序和搜索配置")
    copy_view.add_argument("view", help="源视图键或唯一视图名称")
    copy_view.add_argument("--name", default="", help="新视图名称，默认 源视图 - 副本")
    copy_view.add_argument("--tag", default=None, help="新视图副标题；不传则沿用源视图")
    copy_view.add_argument("--origin", default="manual", choices=["manual", "agent"], help="新视图来源标记")
    copy_view.add_argument("--agent-managed", action="store_true", help="允许受控 AI 动作后续管理这个新视图")
    _audit_key(copy_view)


def _add_dashboards(subparsers: argparse._SubParsersAction) -> None:
    list_dashboards = subparsers.add_parser("list-dashboards", help="列出仪表盘和组件")
    list_dashboards.add_argument("--dashboard", default="", help="只列出指定仪表盘 ID 或唯一名称")

    dashboard_versions_cmd = subparsers.add_parser("dashboard-versions", help="查看看板版本历史")
    dashboard_versions_cmd.add_argument("--dashboard", required=True)
    dashboard_versions_cmd.add_argument("--limit", type=int, default=50)

    restore_dashboard_version_cmd = subparsers.add_parser("restore-dashboard-version", help="恢复看板历史版本并保留当前快照")
    restore_dashboard_version_cmd.add_argument("--dashboard", required=True)
    restore_dashboard_version_cmd.add_argument("--version-id", type=int, required=True)
    restore_dashboard_version_cmd.add_argument("--actor", default="local-owner")
    restore_dashboard_version_cmd.add_argument("--yes", action="store_true")
    _audit_key(restore_dashboard_version_cmd)

    add_dashboard = subparsers.add_parser("add-dashboard", help="新增一个仪表盘页面")
    add_dashboard.add_argument("--id", default="", help="自定义仪表盘 ID")
    add_dashboard.add_argument("--name", required=True, help="仪表盘名称")
    add_dashboard.add_argument("--origin", default="manual", choices=["manual", "agent"], help="仪表盘来源标记")
    add_dashboard.add_argument("--agent-managed", action="store_true", help="允许受控 AI 动作后续管理这个仪表盘")
    _audit_key(add_dashboard)

    copy_dashboard = subparsers.add_parser("copy-dashboard", help="复制仪表盘页面、组件、布局和筛选")
    copy_dashboard.add_argument("dashboard_id", help="源仪表盘 ID")
    copy_dashboard.add_argument("--id", default="", help="自定义新仪表盘 ID")
    copy_dashboard.add_argument("--name", required=True, help="新仪表盘名称")
    copy_dashboard.add_argument("--origin", default="manual", choices=["manual", "agent"], help="新仪表盘来源标记")
    copy_dashboard.add_argument("--agent-managed", action="store_true", help="允许受控 AI 动作后续管理这个新仪表盘")
    _audit_key(copy_dashboard)

    rename_dashboard = subparsers.add_parser("rename-dashboard", help="重命名仪表盘页面")
    rename_dashboard.add_argument("dashboard_id", help="仪表盘 ID")
    rename_dashboard.add_argument("--name", required=True, help="新名称")
    _audit_key(rename_dashboard)

    retarget_dashboard_widgets = subparsers.add_parser("retarget-dashboard-widgets", help="将普通表组件批量改用指定数据源")
    retarget_dashboard_widgets.add_argument("dashboard_id", help="仪表盘 ID")
    retarget_dashboard_widgets.add_argument("--table", required=True, help="目标数据源表；跳过文本、跨表关系和保存视图组件")
    _audit_key(retarget_dashboard_widgets)

    remove_dashboard = subparsers.add_parser("remove-dashboard", help="删除仪表盘页面及其组件")
    remove_dashboard.add_argument("dashboard_id", help="仪表盘 ID")
    remove_dashboard.add_argument("--yes", action="store_true", help="确认删除")
    _audit_key(remove_dashboard)


def _add_filters(subparsers: argparse._SubParsersAction) -> None:
    list_filters = subparsers.add_parser("list-filters", help="列出仪表盘筛选规则")
    list_filters.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    list_filters.add_argument("--table", default="", help="只分类绑定指定数据表的 applicable/stale 规则；不传时使用当前看板组件的数据源集合")

    add_filter = subparsers.add_parser("add-filter", help="新增仪表盘筛选规则")
    add_filter.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    add_filter.add_argument("--table", default="", help="筛选字段所属数据源；同名字段跨表时必须明确指定")
    add_filter.add_argument("--id", default="", help="自定义筛选器 ID")
    add_filter.add_argument("--field", required=True, help="筛选字段")
    add_filter.add_argument("--operator", default="contains", choices=sorted(DASHBOARD_FILTER_OPERATORS), help="筛选操作符")
    add_filter.add_argument("--value", default="", help="筛选值。in 用逗号分隔，between 用 起始,结束")
    add_filter.add_argument("--disabled", action="store_true", help="新增后先禁用")
    _audit_key(add_filter)

    set_filter = subparsers.add_parser("set-filter", help="修改仪表盘筛选规则")
    set_filter.add_argument("filter_id", help="筛选器 ID")
    set_filter.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    set_filter.add_argument("--table", default="", help="筛选字段所属数据源；改字段或消除同名歧义时使用")
    set_filter.add_argument("--field", default=None, help="筛选字段")
    set_filter.add_argument("--operator", default=None, help="筛选操作符")
    set_filter.add_argument("--value", default=None, help="筛选值。in 用逗号分隔，between 用 起始,结束")
    set_filter.add_argument("--enable", action="store_true", help="启用筛选器")
    set_filter.add_argument("--disable", action="store_true", help="禁用筛选器")
    _audit_key(set_filter)

    remove_filter = subparsers.add_parser("remove-filter", help="删除仪表盘筛选规则")
    remove_filter.add_argument("filter_id", help="筛选器 ID")
    remove_filter.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    remove_filter.add_argument("--yes", action="store_true", help="确认删除")
    _audit_key(remove_filter)

    remove_stale_filters = subparsers.add_parser("remove-stale-filters", help="清除判定范围内已经失效的仪表盘筛选规则")
    remove_stale_filters.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    remove_stale_filters.add_argument("--table", default="", help="只清除绑定指定数据表且已失效的规则；不传时使用当前看板组件的数据源集合")
    remove_stale_filters.add_argument("--yes", action="store_true", help="确认清除失效筛选")
    _audit_key(remove_stale_filters)

    clear_filters = subparsers.add_parser("clear-filters", help="批量清空仪表盘全局筛选")
    clear_filters.add_argument("--dashboard", default="default", help="仪表盘 ID，默认 default")
    clear_filters.add_argument("--scope", default="applicable", choices=["applicable", "stale", "all", "disabled"], help="清空范围：当前数据源有效筛选、失效筛选、全部筛选或禁用筛选")
    clear_filters.add_argument("--table", default="", help="applicable/stale 只处理绑定指定数据表的规则；不传时使用当前看板组件的数据源集合")
    clear_filters.add_argument("--yes", action="store_true", help="确认清空筛选")
    _audit_key(clear_filters)


def _add_relationship_catalog(subparsers: argparse._SubParsersAction) -> None:
    subparsers.add_parser("list-relationships", help="列出数据源之间的字段关系")

    relation_history_cmd = subparsers.add_parser("relationship-validation-history", help="查看关系验证历史")
    relation_history_cmd.add_argument("--relationship", default="")
    relation_history_cmd.add_argument("--limit", type=int, default=50)

    link_relation_widgets = subparsers.add_parser("link-relationship-widgets", help="把历史跨表组件按字段签名绑定到已保存关系")
    link_relation_widgets.add_argument("--relationship", default="", help="只绑定指定关系 ID 的匹配组件")
    link_relation_widgets.add_argument("--dashboard", default="", help="只扫描指定仪表盘 ID 或名称")
    link_relation_widgets.add_argument("--include-disabled", action="store_true", help="允许绑定到禁用关系；默认只使用启用关系")
    link_relation_widgets.add_argument("--yes", action="store_true", help="确认写入组件 relationKey；不传时只预览")
    _audit_key(link_relation_widgets)


def _add_connectors(subparsers: argparse._SubParsersAction) -> None:
    list_connectors = subparsers.add_parser("list-connectors", help="列出外部数据连接器配置")
    list_connectors.add_argument("--type", choices=sorted(VALID_CONNECTOR_TYPES), default="", help="按连接器类型过滤")
    list_connectors.add_argument("--status", choices=sorted(VALID_CONNECTOR_STATUSES), default="", help="按状态过滤")

    save_connector = subparsers.add_parser("save-connector", help="新增或更新外部数据连接器配置")
    save_connector.add_argument("--id", default="", help="连接器 ID；不传则根据名称生成")
    save_connector.add_argument("--name", required=True, help="连接器名称")
    save_connector.add_argument("--type", default=FILE_CONNECTOR_TYPE, metavar="file", help="连接器类型；当前仅 file 可保存")
    save_connector.add_argument("--provider", default="", help="提供方，例如 jushuitan")
    save_connector.add_argument("--status", default="draft", choices=sorted(VALID_CONNECTOR_STATUSES), help="状态")
    save_connector.add_argument("--config", default="{}", help="连接配置 JSON 对象，不建议写入明文密钥")
    save_connector.add_argument("--schedule", default="{}", help="同步方式 JSON；当前仅支持 {\"mode\":\"manual\"}")
    save_connector.add_argument("--endpoint", default="", help="CSV / XLSX / XLSM 文件路径，会写入 config.endpoint")
    save_connector.add_argument("--import-mode", default="", choices=["", *sorted(VALID_CONNECTOR_IMPORT_MODES)], help="文件同步导入方式")
    save_connector.add_argument("--table", default="", help="文件同步目标数据表，用于 merge/append/replace")
    save_connector.add_argument("--unique-field", action="append", default=[], help="文件同步唯一键字段，可重复")
    save_connector.add_argument(
        "--conflict-rule",
        default="",
        choices=["", "overwrite", "keepExisting", "fillEmpty", "abort"],
        help="文件同步重复处理策略",
    )
    save_connector.add_argument("--sort", type=int, default=None, help="排序")
    _audit_key(save_connector)

    remove_connector = subparsers.add_parser("remove-connector", help="删除外部数据连接器配置")
    remove_connector.add_argument("connector", help="连接器 ID 或名称")
    remove_connector.add_argument("--yes", action="store_true", help="确认删除")
    _audit_key(remove_connector)

    sync_connector = subparsers.add_parser("sync-connector", help="执行连接器同步；当前支持 file 文件连接器")
    sync_connector.add_argument("connector", help="连接器 ID 或名称")
    sync_connector.add_argument("--yes", action="store_true", help="确认同步会写入或更新数据表")
    _audit_key(sync_connector)


def _add_relationships(subparsers: argparse._SubParsersAction) -> None:
    add_relation = subparsers.add_parser("add-relationship", help="新增数据源关系配置")
    add_relation.add_argument("--id", default="", help="自定义关系 ID")
    add_relation.add_argument("--name", default="", help="关系名称")
    add_relation.add_argument("--left-table", required=True, help="左侧数据表、模块键或前端名称")
    add_relation.add_argument("--right-table", required=True, help="右侧数据表、模块键或前端名称")
    add_relation.add_argument("--map", action="append", default=[], help="字段映射，格式 左字段:右字段；同名字段可只写字段名")
    add_relation.add_argument("--relation-filter", action="append", default=[], help="关系级右表限定，格式 right:字段:操作符:值；在预聚合前执行")
    add_relation.add_argument("--pre-aggregate", action="append", default=[], help="右表按复合键处理字段，格式 字段:聚合方式；非数值字段仅支持 none（不计算、唯一匹配），默认 sum，可重复")
    add_relation.add_argument("--join-type", default="left", choices=sorted(VALID_RELATION_JOIN_TYPES), help="关系类型")
    add_relation.add_argument("--disabled", action="store_true", help="新增后先禁用")
    _audit_key(add_relation)

    remove_relation = subparsers.add_parser("remove-relationship", help="删除数据源关系配置")
    remove_relation.add_argument("relation_id", help="关系 ID")
    remove_relation.add_argument("--yes", action="store_true", help="确认删除")
    remove_relation.add_argument("--force", action="store_true", help="关系被看板组件使用时仍删除关系元数据，组件会保留独立跨表配置")
    _audit_key(remove_relation)

    preview_relation = subparsers.add_parser("preview-relationship", help="预览跨表关系匹配效果，不修改数据")
    _relationship_source(preview_relation)
    preview_relation.add_argument("--limit", type=int, default=20, help="样例行数，最大 200")

    query_relation = subparsers.add_parser("query-relationship", help="基于数据源关系执行安全跨表聚合查询")
    _relationship_source(query_relation)
    query_relation.add_argument("--group", action="append", default=[], help="分组字段，格式 left:字段 或 right:字段，可重复")
    query_relation.add_argument("--measure", default="", help="指标字段，格式 left:字段 或 right:字段；count 聚合可不填")
    query_relation.add_argument("--agg", default="count", choices=sorted(VALID_RELATION_AGGREGATIONS), help="聚合方式")
    query_relation.add_argument("--minimum-group-count", type=int, default=0, help="分组后最少样本数，0 表示不限制")
    query_relation.add_argument("--filter", action="append", default=[], help="筛选，格式 left:字段:操作符:值 或 字段:操作符:值，可重复")
    _sort_arguments(query_relation)
    query_relation.add_argument("--limit", type=int, default=50, help="最多返回行数，最大 10000")


def _add_configuration(subparsers: argparse._SubParsersAction) -> None:
    subparsers.add_parser("validate-config", help="校验导航、字段、视图、仪表盘配置引用")

    export = subparsers.add_parser("export-config", help="导出元数据配置，不导出业务明细数据")
    export.add_argument("output", type=Path, help="输出 JSON 文件")

    apply_config = subparsers.add_parser("apply-config", help="导入元数据配置，会覆盖配置表")
    apply_config.add_argument("input", type=Path, help="配置 JSON 文件")
    apply_config.add_argument("--yes", action="store_true", help="确认覆盖现有配置表")
    _audit_key(apply_config)

    preferences = subparsers.add_parser("preferences", help="查看或保存本机用户偏好；写入前默认只预览")
    preferences.add_argument("--require-delete-name", dest="require_delete_name", action=argparse.BooleanOptionalAction, default=None, help="删除资产时是否要求输入完整名称")
    preferences.add_argument("--auto-save-on-switch", dest="auto_save_on_switch", action=argparse.BooleanOptionalAction, default=None, help="切换模块/仪表盘前是否自动保存仪表盘草稿")
    preferences.add_argument("--agent-manage-ai-assets", dest="agent_manage_ai_assets", action=argparse.BooleanOptionalAction, default=None, help="是否允许受控 AI 动作管理 AI 创建资产")
    preferences.add_argument("--agent-manage-manual-assets", dest="agent_manage_manual_assets", action=argparse.BooleanOptionalAction, default=None, help="是否允许受控 AI 动作管理人工创建资产")
    preferences.add_argument("--theme", default="", help="选择主题配色键，例如 L1、L2、L3、L4、D1、D2")
    preferences.add_argument("--yes", action="store_true", help="确认保存偏好")
    preferences.add_argument("--request-key", "--request-id", dest="request_key", default="", help="审计幂等键；重试时复用")


def _add_queries(subparsers: argparse._SubParsersAction) -> None:
    query = subparsers.add_parser("query", help="执行安全的分组聚合查询")
    query.add_argument("--table", required=True, help="表名、模块键或 table_xx")
    query.add_argument("--group", action="append", default=[], help="分组字段，可重复")
    query.add_argument("--measure", default="", help="指标字段，count 聚合可不填")
    query.add_argument("--agg", default="count", choices=sorted(VALID_AGGREGATIONS), help="聚合方式")
    query.add_argument("--filter", action="append", default=[], help="筛选，格式 字段:操作符:值，可重复")
    query.add_argument("--sort", default="", help="排序，格式 字段:asc 或 字段:desc")
    query.add_argument("--limit", type=int, default=50, help="最多返回行数，最大 10000")

    query_table = subparsers.add_parser("query-table", help="通用表查询，支持明细分页和聚合，使用后端同一套查询逻辑")
    query_table.add_argument("--table", default="", help="表名、模块键或 table_xx；不传时必须指定 --view")
    query_table.add_argument("--view", default="", help="保存视图键或视图名称；会自动应用视图字段、筛选、排序和搜索")
    query_table.add_argument("--mode", default="detail", choices=["detail", "aggregate"], help="查询模式")
    query_table.add_argument("--column", action="append", default=[], help="明细字段，可重复；不传则返回前 50 个字段")
    query_table.add_argument("--group", action="append", default=[], help="聚合分组字段，可重复。支持 字段 或 字段:month:别名")
    query_table.add_argument("--measure", default="", help="汇总字段")
    query_table.add_argument("--agg", default="count", choices=sorted(VALID_AGGREGATIONS), help="聚合方式")
    query_table.add_argument("--metric-formula", default="", help="一次性公式计算，例如 SUM(IF([字段]>0,[金额],0))")
    query_table.add_argument("--metric-name", default="", help="一次性公式计算显示名")
    query_table.add_argument("--filter", action="append", default=[], help="筛选，格式 字段:操作符:值，可重复")
    query_table.add_argument("--sort", action="append", default=[], help="排序，格式 字段:asc 或 字段:desc，可重复")
    query_table.add_argument("--search", default=None, help="搜索词；不传时使用视图保存的搜索词")
    query_table.add_argument("--limit", type=int, default=100, help="最多返回行数，最大 10000")
    query_table.add_argument("--offset", type=int, default=0, help="明细分页起始行")


def _add_widgets(subparsers: argparse._SubParsersAction) -> None:
    recommend_widgets = subparsers.add_parser("recommend-widgets", help="根据字段结构推荐可创建的仪表盘组件")
    recommend_widgets.add_argument("--table", default="", help="明确指定数据源表；与 --all 二选一")
    recommend_widgets.add_argument("--all", action="store_true", help="为全部数据源分别生成推荐")
    recommend_widgets.add_argument("--limit", type=int, default=10, help="最多返回多少条推荐")

    add_recommended_widgets = subparsers.add_parser("add-recommended-widgets", help="按推荐结果批量新增仪表盘组件")
    add_recommended_widgets.add_argument("--dashboard", default="default", help="目标仪表盘 ID 或名称")
    add_recommended_widgets.add_argument("--table", required=True, help="推荐组件使用的数据源")
    add_recommended_widgets.add_argument("--limit", type=int, default=4, help="最多新增多少个推荐组件")
    add_recommended_widgets.add_argument("--id-prefix", default="rec", help="批量生成组件 ID 前缀")
    add_recommended_widgets.add_argument("--allow-duplicates", action="store_true", help="允许新增同类型、同标题、同数据源的重复组件")
    add_recommended_widgets.add_argument("--yes", action="store_true", help="确认写入 SQL；不传时只预览计划")
    _audit_key(add_recommended_widgets)

    subparsers.add_parser("refresh-data", help="检查 DuckDB 当前数据和配置可通过 /api/dashboard-data 读取")

    add_widget = subparsers.add_parser("add-widget", help="新增一个仪表盘组件")
    add_widget.add_argument("--dashboard", default="default", help="目标仪表盘 ID")
    add_widget.add_argument("--type", required=True, choices=sorted(VALID_WIDGET_TYPES), help="组件类型")
    add_widget.add_argument("--table", default="", help="数据源表；除文本组件外必须明确指定")
    add_widget.add_argument("--view", default="", help="保存视图键或视图名称；传入后组件会复用该视图的字段、筛选、排序和搜索")
    _widget_identity(add_widget)
    add_widget.add_argument("--text-content", default="", help="文本组件正文")
    add_widget.add_argument("--dimension", default="", help="维度字段")
    add_widget.add_argument("--secondary-dimension", default="", help="堆叠、热力或矩形树图的系列/层级维度字段")
    add_widget.add_argument("--measure", default="", help="指标字段")
    add_widget.add_argument("--secondary-measure", default="", help="散点图第二指标字段")
    add_widget.add_argument("--agg", default="", help="聚合方式：count/sum/avg/max/min")
    add_widget.add_argument("--secondary-agg", default="sum", choices=sorted(VALID_WIDGET_AGGREGATIONS), help="散点图第二指标聚合方式")
    add_widget.add_argument("--histogram-bins", type=int, default=12, help="直方图分箱数量，2 至 50")
    add_widget.add_argument("--metric-formula", default="", help="组件内一次性公式计算，不写入全局口径定义")
    add_widget.add_argument("--metric-name", default="", help="组件内一次性公式计算显示名")
    add_widget.add_argument("--metric-formula-prompt", default="", help="生成该公式的自然语言来源，便于审计")
    add_widget.add_argument("--filter", action="append", default=[], help="组件内部筛选，格式 字段:操作符:值，可重复；只影响当前组件")
    _sort_arguments(add_widget)
    add_widget.add_argument("--time-grain", default=None, choices=["", "day", "month", "quarter", "year"], help="折线时间粒度；不传时日期折线默认按月")
    _widget_format(add_widget)
    add_widget.add_argument("--slicer-display", default="list", choices=["list", "dropdown", "range"], help="切片器展示方式")
    add_widget.add_argument("--slicer-multi-select", action="store_true", help="切片器允许多选")
    add_widget.add_argument("--no-slicer-search", action="store_true", help="关闭切片器搜索")
    _widget_appearance(add_widget)
    add_widget.add_argument("--no-cross-filter", action="store_true", help="关闭图表联动筛选")
    add_widget.add_argument("--no-drill-down", action="store_true", help="关闭明细下钻")
    add_widget.add_argument("--global-filter-target", action="store_true", help="允许全局筛选器影响该组件")
    add_widget.add_argument("--allow-duplicates", action="store_true", help="显式允许新增语义口径相同的重复组件")
    _audit_key(add_widget)

    add_relation_widget = subparsers.add_parser("add-relationship-widget", help="新增一个跨表关系仪表盘组件")
    add_relation_widget.add_argument("--dashboard", default="default", help="目标仪表盘 ID")
    add_relation_widget.add_argument("--type", default="bar", choices=sorted(VALID_RELATIONSHIP_WIDGET_TYPES), help="组件类型")
    add_relation_widget.add_argument("--relationship", default="", help="使用已保存的数据源关系 ID")
    add_relation_widget.add_argument("--left-table", default="", help="左侧数据源表")
    add_relation_widget.add_argument("--right-table", default="", help="右侧数据源表")
    add_relation_widget.add_argument("--map", action="append", default=[], help="关联字段映射，格式 左字段:右字段；同名字段可写 字段名")
    add_relation_widget.add_argument("--relation-filter", action="append", default=[], help="关系级右表限定，格式 right:字段:操作符:值")
    add_relation_widget.add_argument("--pre-aggregate", action="append", default=[], help="右表按复合键处理字段，格式 字段:聚合方式；非数值字段仅支持 none 且要求唯一匹配")
    add_relation_widget.add_argument("--join-type", default="left", choices=sorted(VALID_RELATION_JOIN_TYPES), help="关系类型")
    add_relation_widget.add_argument("--group", action="append", default=[], help="分组字段，格式 left:字段 或 right:字段，可重复")
    add_relation_widget.add_argument("--measure", default="", help="指标字段，格式 left:字段 或 right:字段；count 可不填")
    add_relation_widget.add_argument("--agg", default="sum", choices=sorted(VALID_RELATION_AGGREGATIONS), help="聚合方式")
    add_relation_widget.add_argument("--minimum-group-count", type=int, default=0, help="分组后最少样本数，0 表示不限制")
    _widget_identity(add_relation_widget)
    _sort_arguments(add_relation_widget)
    _widget_format(add_relation_widget)
    _widget_appearance(add_relation_widget)
    _audit_key(add_relation_widget)

    set_widget = subparsers.add_parser("set-widget", help="修改一个默认仪表盘组件")
    set_widget.add_argument("widget_id", help="组件 ID")
    set_widget.add_argument("--table", default="", help="数据源表")
    set_widget.add_argument("--view", default="", help="保存视图键或视图名称；传入后组件会复用该视图的字段、筛选、排序和搜索")
    set_widget.add_argument("--title", default=None, help="组件标题")
    set_widget.add_argument("--subtitle", default=None, help="组件副标题")
    set_widget.add_argument("--text-content", default=None, help="文本组件正文")
    set_widget.add_argument("--dimension", default=None, help="维度字段，传空字符串可清空")
    set_widget.add_argument("--secondary-dimension", default=None, help="系列/层级维度字段，传空字符串可清空")
    set_widget.add_argument("--measure", default=None, help="指标字段，传空字符串可清空")
    set_widget.add_argument("--secondary-measure", default=None, help="散点图第二指标字段，传空字符串可清空")
    set_widget.add_argument("--agg", default=None, help="聚合方式；关系组件额外支持 match-rate")
    set_widget.add_argument("--secondary-agg", default=None, choices=sorted(VALID_WIDGET_AGGREGATIONS), help="散点图第二指标聚合方式")
    set_widget.add_argument("--histogram-bins", type=int, default=None, help="直方图分箱数量，2 至 50")
    set_widget.add_argument("--filter", action="append", default=None, help="替换组件内部筛选，格式 字段:操作符:值，可重复；只影响当前组件")
    set_widget.add_argument("--clear-filters", action="store_true", help="清空组件内部筛选")
    set_widget.add_argument("--sort-by", default=None, choices=sorted(VALID_SORT_BY), help="排序依据：metric 按指标值，dimension 按维度名")
    set_widget.add_argument("--sort-direction", default=None, help="排序方向：asc/desc")
    set_widget.add_argument("--time-grain", default=None, choices=["", "day", "month", "quarter", "year"], help="折线时间粒度：day/month/quarter/year，空字符串表示原始值")
    set_widget.add_argument("--top-n", type=int, default=None, help="图表最多展示多少组")
    set_widget.add_argument("--value-format", default=None, help="数值格式：auto/plain/compact/currency/percent")
    set_widget.add_argument("--decimal-places", type=int, default=None, help="小数位")
    set_widget.add_argument("--color-palette", default=None, choices=sorted(VALID_COLOR_PALETTES), help="图表配色")
    set_widget.add_argument("--bar-orientation", default=None, choices=sorted(VALID_BAR_ORIENTATIONS), help="柱状图方向")
    set_widget.add_argument("--line-smooth", action="store_true", help="开启折线平滑")
    set_widget.add_argument("--no-line-smooth", action="store_true", help="关闭折线平滑")
    set_widget.add_argument("--area-fill", action="store_true", help="开启折线面积填充")
    set_widget.add_argument("--no-area-fill", action="store_true", help="关闭折线面积填充")
    set_widget.add_argument("--pie-shape", default=None, choices=sorted(VALID_PIE_SHAPES), help="饼图形态")
    set_widget.add_argument("--ranking-mode", default=None, choices=sorted(VALID_RANKING_MODES), help="柱状图展示模式")
    set_widget.add_argument("--x-axis-title", default=None, help="X 轴标题，传空字符串可清空")
    set_widget.add_argument("--y-axis-title", default=None, help="Y 轴标题，传空字符串可清空")
    set_widget.add_argument("--legend-title", default=None, help="图例名称，传空字符串可清空")
    set_widget.add_argument("--cross-filter", action="store_true", help="开启图表双击联动筛选")
    set_widget.add_argument("--no-cross-filter", action="store_true", help="关闭图表双击联动筛选")
    _audit_key(set_widget)

    copy_widget = subparsers.add_parser("copy-widget", help="复制一个仪表盘组件，可选择是否保留局部筛选")
    copy_widget.add_argument("widget_id", help="源组件 ID")
    copy_widget.add_argument("--dashboard", default="", help="目标仪表盘 ID；不传则复制到源组件所在仪表盘")
    copy_widget.add_argument("--id", default="", help="自定义新组件 ID")
    copy_widget.add_argument("--title", default=None, help="新组件标题；不传则使用 源标题 - 副本")
    copy_widget.add_argument("--keep-filters", action="store_true", help="保留源组件局部筛选；默认就是保留")
    copy_widget.add_argument("--clear-filters", action="store_true", help="清空源组件局部筛选后复制")
    _audit_key(copy_widget)

    remove_widget = subparsers.add_parser("remove-widget", help="删除一个默认仪表盘组件")
    remove_widget.add_argument("widget_id", help="组件 ID")
    remove_widget.add_argument("--yes", action="store_true", help="确认删除")
    _audit_key(remove_widget)


def _add_imports(subparsers: argparse._SubParsersAction) -> None:
    set_policy = subparsers.add_parser("set-import-policy", help="设置某张表的唯一键和重复处理策略")
    set_policy.add_argument("table", help="表名、模块键或 table_xx")
    set_policy.add_argument("--unique-field", action="append", default=[], help="唯一键字段，可重复")
    set_policy.add_argument(
        "--conflict-rule",
        default="overwrite",
        choices=["overwrite", "keepExisting", "fillEmpty", "abort"],
        help="重复数据处理策略",
    )
    _audit_key(set_policy)

    preview_import = subparsers.add_parser("preview-import", help="预检导入文件，检查字段和已有表匹配情况")
    preview_import.add_argument("file", type=Path, help="CSV 或 Excel 工作簿（XLS/XLSX/XLSM/XLSB）")
    preview_import.add_argument(
        "--mode",
        default="",
        choices=["", "create", "merge", "append", "replace"],
        help="预演模式；未指定时，无 --table 为 create，有 --table 为 merge",
    )
    preview_import.add_argument("--table", default="", help="按指定目标表和当前规则重新预估合并结果")
    preview_import.add_argument("--unique-field", action="append", default=[], help="当前规则的唯一键字段，可重复")
    preview_import.add_argument(
        "--conflict-rule",
        default=None,
        choices=["overwrite", "keepExisting", "fillEmpty", "abort"],
        help="当前规则的重复数据处理策略",
    )
    _audit_key(preview_import)

    list_import_jobs_cmd = subparsers.add_parser("list-import-jobs", help="查看最近导入任务和失败日志")
    list_import_jobs_cmd.add_argument("--limit", type=int, default=50, help="最多返回多少条任务")
    list_import_jobs_cmd.add_argument("--status", choices=["success", "failed"], default="", help="按任务状态过滤")
    list_import_jobs_cmd.add_argument("--table", default="", help="按数据表过滤")
    list_import_jobs_cmd.add_argument("--search", default="", help="按文件名、表名、来源、错误原因、唯一键等关键词过滤")
    lookup = list_import_jobs_cmd.add_mutually_exclusive_group()
    lookup.add_argument("--persistent-job", help="按持久任务键只读核对原 CLI 导入进度")
    lookup.add_argument("--import-request-key", help="按首次预演或直接导入的请求键只读核对进度")

    remove_import_job_cmd = subparsers.add_parser("remove-import-job", help="删除一条导入任务日志，不删除业务数据")
    remove_import_job_cmd.add_argument("job_key", help="导入任务键，例如 import_xxxxx")
    remove_import_job_cmd.add_argument("--yes", action="store_true", help="确认删除这条日志")
    _audit_key(remove_import_job_cmd)

    import_file = subparsers.add_parser("import-file", help="通过 CLI 导入 CSV 或 Excel 工作簿")
    import_file.add_argument("file", nargs="?", type=Path, help="CSV 或 Excel 工作簿（XLS/XLSX/XLSM/XLSB）；提交预演任务时省略")
    import_file.add_argument(
        "--mode",
        default="create",
        choices=["create", "merge", "append", "replace"],
        help="导入模式，默认新建表",
    )
    import_file.add_argument("--table", default="", help="merge/append/replace 的目标表")
    import_file.add_argument("--preview-job", default="", help="提交 preview-import 返回的持久任务键，不再读取源文件")
    import_file.add_argument("--plan-digest", default="", help="提交预演任务时必须逐字匹配的计划摘要")
    import_file.add_argument(
        "--confirm-replace-schema",
        action="store_true",
        help="显式确认 replace 将采用预演报告中的新字段结构；仅与 --preview-job 一起使用",
    )
    import_file.add_argument("--unique-field", action="append", default=[], help="唯一键字段，可重复")
    import_file.add_argument(
        "--conflict-rule",
        default=None,
        choices=["overwrite", "keepExisting", "fillEmpty", "abort"],
        help="重复数据处理策略",
    )
    _audit_key(import_file)


def build_cli_parser(
    default_db: Path, handlers: Mapping[str, Callable[[argparse.Namespace], None]],
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ABCD 的受控 CLI 入口")
    parser.add_argument(
        "--db",
        type=Path,
        default=default_db,
        help="DuckDB 业务库路径；自定义路径仅用于开发者控制的 tmp/ .duckdb 副本",
    )
    parser.add_argument("--workspace", default="", help="按工作区键选择隔离数据库；不能与自定义 --db 同时使用")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果，方便 CLIAgent 或外部 harness 读取")
    parser.add_argument(
        "--auth-password-stdin",
        action="store_true",
        help="从标准输入读取一行现有用户工作区密码；必须写在子命令之前",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    _add_system(subparsers)
    _add_workspaces(subparsers)
    _add_sources(subparsers)
    _add_semantics(subparsers)
    _add_models(subparsers)
    _add_views(subparsers)
    _add_dashboards(subparsers)
    _add_filters(subparsers)
    _add_relationship_catalog(subparsers)
    _add_connectors(subparsers)
    _add_relationships(subparsers)
    _add_configuration(subparsers)
    _add_queries(subparsers)
    _add_widgets(subparsers)
    _add_imports(subparsers)

    unmatched = handlers.keys() ^ subparsers.choices.keys()
    if unmatched:
        raise RuntimeError(f"CLI 命令与处理函数不匹配：{sorted(unmatched)}")
    for name, command in subparsers.choices.items():
        command.set_defaults(func=handlers[name])
    return parser
