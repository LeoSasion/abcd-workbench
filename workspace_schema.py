"""Physical names shared by workspace schema owners and their consumers."""

NAV_TABLE = "应用导航"
TABLE_FIELD_TABLE = "表格字段配置"
TABLE_VIEW_TABLE = "表格视图"
DASHBOARD_CONFIG_TABLE = "仪表盘配置"
DASHBOARD_WIDGET_TABLE = "仪表盘模块"
IMPORT_POLICY_TABLE = "数据表导入策略"
LOCAL_SECRET_TABLE = "本地凭据"
CALCULATED_FIELD_TABLE = "计算字段"
METRIC_TABLE = "指标定义"
RELATION_TABLE = "数据源关系"
SEMANTIC_FIELD_TABLE = "字段语义配置"
TALENT_MAP_TABLE = "达人映射"

PRODUCT_METADATA_TABLES = frozenset({
    "WebAgent会话",
    "Agent运行",
    "Agent运行事件",
    "业务知识",
    "主题配色",
    DASHBOARD_WIDGET_TABLE,
    "仪表盘版本",
    DASHBOARD_CONFIG_TABLE,
    "关系验证历史",
    "字段画像缓存",
    "字段等价工作台",
    "服装经营复盘方案",
    "经营复盘方案历史",
    "经营复盘跟进",
    SEMANTIC_FIELD_TABLE,
    "导入任务日志",
    NAV_TABLE,
    METRIC_TABLE,
    "操作审计",
    RELATION_TABLE,
    IMPORT_POLICY_TABLE,
    "数据连接器",
    LOCAL_SECRET_TABLE,
    "用户偏好",
    TABLE_FIELD_TABLE,
    TABLE_VIEW_TABLE,
    CALCULATED_FIELD_TABLE,
    "运行事件",
})
