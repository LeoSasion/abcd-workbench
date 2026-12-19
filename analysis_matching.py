from __future__ import annotations

import re
import sqlite3
from functools import cache, partial
from typing import Any

from bi_metadata import list_metrics, list_semantics, load_navigation
from calculated_fields import calculated_field_names, list_calculated_fields
from dashboard_schema import read_dashboard_config_catalog_rows
from field_profiles import FieldValueProfileSampler, RequestValueProfiles
from semantic_query_planner import resolve_field_bindings
from semantic_vocabulary import semantic_keywords
from stored_json import decode_json_or_default
from sqlite_helpers import quote_identifier, table_data_columns, table_count, table_exists
from table_query_tools import build_table_query as build_generic_table_query
from workspace_schema import DASHBOARD_CONFIG_TABLE, TABLE_FIELD_TABLE


def is_identifier_column(column: str) -> bool:
    normalized = column.strip().lower()
    if not normalized:
        return False
    keywords = (*semantic_keywords("identifier"), *semantic_keywords("uniqueIdentifier"), *semantic_keywords("relationshipCandidate"))
    return any(keyword.lower() in normalized for keyword in keywords)


def is_business_dimension_id(column: str) -> bool:
    normalized = column.strip().lower()
    return any(keyword.lower() in normalized for keyword in semantic_keywords("businessIdentifier"))


def is_media_or_blob_column(column: str) -> bool:
    normalized = column.strip().lower()
    return any(keyword in normalized for keyword in ["图片", "图像", "image", "url", "链接", "封面"])


def is_metric_named_column(column: str) -> bool:
    normalized = column.strip().lower()
    keywords = (*semantic_keywords("amount"), *semantic_keywords("quantity"), *semantic_keywords("ratio"))
    return any(keyword.lower() in normalized for keyword in keywords)


def configured_field_types(connection: sqlite3.Connection, table_key: str) -> dict[str, str]:
    if not table_exists(connection, TABLE_FIELD_TABLE):
        return {}
    rows = connection.execute(
        f"""
        SELECT "字段名", "字段类型"
        FROM {quote_identifier(TABLE_FIELD_TABLE)}
        WHERE "数据表键" = ?
        """,
        (table_key,),
    ).fetchall()
    return {row["字段名"]: row["字段类型"] for row in rows}


def sample_numeric_columns(connection: sqlite3.Connection, table_key: str, columns: list[str]) -> set[str]:
    if not columns:
        return set()
    column_sql = ", ".join(quote_identifier(column) for column in columns)
    rows = connection.execute(f"SELECT {column_sql} FROM {quote_identifier(table_key)} LIMIT 80").fetchall()
    numeric_columns = set()
    for column in columns:
        sampled = 0
        numeric = 0
        for row in rows:
            value = row[column]
            if value is None or str(value).strip() == "":
                continue
            sampled += 1
            try:
                float(str(value).replace(",", "").strip())
                numeric += 1
            except ValueError:
                pass
        if sampled and numeric / sampled >= 0.75:
            numeric_columns.add(column)
    return numeric_columns


def _numeric_columns_for_table(connection: sqlite3.Connection, table_key: str, columns: list[str]) -> set[str]:
    field_types = configured_field_types(connection, table_key)
    configured = {column for column, field_type in field_types.items() if field_type == "number" and column in columns}
    return configured or sample_numeric_columns(connection, table_key, columns)


def _rank_measure_columns(columns: list[str], numeric_columns: set[str], calculated: list[str]) -> list[str]:
    preferred = (*semantic_keywords("amount"), *semantic_keywords("quantity"), *semantic_keywords("ratio"))
    candidates = [column for column in columns if column in numeric_columns and not is_identifier_column(column)]

    def score(column: str) -> tuple[int, int]:
        matched = next((index for index, keyword in enumerate(preferred) if keyword in column), len(preferred))
        return matched, columns.index(column)

    ordered = [field for field in calculated if field not in candidates]
    ordered.extend(sorted(candidates, key=score))
    return ordered


def infer_measure_columns(connection: sqlite3.Connection, table_key: str, columns: list[str]) -> list[str]:
    numeric_columns = _numeric_columns_for_table(connection, table_key, columns)
    return _rank_measure_columns(columns, numeric_columns, calculated_field_names(connection, table_key))


def infer_dimension_columns(columns: list[str]) -> list[str]:
    preferred = (*semantic_keywords("time"), *semantic_keywords("dimension"), *semantic_keywords("status"))
    matched = [column for column in columns if any(keyword in column for keyword in preferred)]
    return matched or [column for column in columns if not is_identifier_column(column)] or columns


def _rank_dimension_columns(columns: list[str], numeric_columns: set[str]) -> list[str]:
    preferred = ["流量", "体裁", "达人", "商品", "场景", "状态", "类型", "方向", "账户", "名称", "月份", "日期", "时间"]
    candidates = [
        column
        for column in columns
        if not is_media_or_blob_column(column)
        and (
            not is_metric_named_column(column)
            or is_date_like_column(column)
        )
        and (
            column not in numeric_columns
            or is_date_like_column(column)
            or is_business_dimension_id(column)
        )
        and (
            not is_identifier_column(column)
            or is_business_dimension_id(column)
        )
    ]

    def score(column: str) -> tuple[int, int, int]:
        matched = next((index for index, keyword in enumerate(preferred) if keyword in column), len(preferred))
        id_penalty = 1 if is_business_dimension_id(column) else 0
        return matched, id_penalty, columns.index(column)

    return sorted(candidates, key=score) or infer_dimension_columns(columns)


def infer_table_field_roles(
    connection: sqlite3.Connection,
    table_key: str,
    columns: list[str],
    *,
    calculated_columns: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    numeric_columns = _numeric_columns_for_table(connection, table_key, columns)
    if calculated_columns is None:
        calculated_columns = calculated_field_names(connection, table_key)
    return _rank_measure_columns(columns, numeric_columns, calculated_columns), _rank_dimension_columns(columns, numeric_columns)


def is_date_like_column(column: str) -> bool:
    normalized = column.strip().lower()
    return any(keyword in normalized for keyword in ["日期", "时间", "月份", "date", "time", "created", "updated"])




def text_has_any(text: str, keywords: list[str]) -> bool:
    lowered = text.lower()
    return any(keyword.lower() in lowered for keyword in keywords)


def prompt_prefers_dimension_distribution(text: str) -> bool:
    return text_has_any(text, ["分布", "占比", "比例", "构成", "饼图", "饼状图", "环形图"])


def requested_chart_widget_type(text: str) -> str:
    if text_has_any(text, ["堆叠图", "堆叠柱", "堆叠条形", "叠加柱"]):
        return "stacked-bar"
    if text_has_any(text, ["散点图", "相关性图", "相关关系"]):
        return "scatter"
    if text_has_any(text, ["热力图", "热度矩阵", "强弱矩阵"]):
        return "heatmap"
    if text_has_any(text, ["瀑布图", "增减贡献", "差额桥接", "贡献桥"]):
        return "waterfall"
    if text_has_any(text, ["矩形树图", "树状矩形", "树图"]):
        return "treemap"
    if text_has_any(text, ["直方图", "频数分布", "数值分布区间"]):
        return "histogram"
    if text_has_any(text, ["饼图", "饼状图", "环形图", "占比", "比例", "构成"]):
        return "pie"
    if text_has_any(text, ["折线图", "趋势图", "趋势", "按月", "月度"]):
        return "line"
    if text_has_any(text, ["柱状图", "柱形图", "条形图", "排行", "排名"]):
        return "bar"
    if text_has_any(text, ["图表", "分析图", "可视化", "分布"]):
        return "bar"
    return ""


def prompt_explicitly_mentions_measure(text: str) -> bool:
    return text_has_any(
        text,
        [
            "金额", "销售额", "收入", "费用", "成本", "GMV", "净额", "变化额", "差额", "余额",
            "退款金额", "应付", "实付", "赔付", "数量", "商品数", "件数",
        ],
    )


def compact_lookup_text(value: str) -> str:
    return re.sub(r"[\s_\\·:：,，。.;；、（）()\[\]【】-]+", "", str(value or "")).lower()


def dashboard_lookup_terms(text: str) -> list[str]:
    terms: list[str] = []
    patterns = [
        r"([\u4e00-\u9fffA-Za-z0-9_\- ]{1,24})(?:看板|仪表盘|分析图|图表)",
        r"(?:在|给|把|用)([\u4e00-\u9fffA-Za-z0-9_\- ]{1,16})(?:新增|增加|添加|创建|生成|做|制作)",
    ]
    stop_words = [
        "帮我",
        "请",
        "在",
        "给",
        "把",
        "当前",
        "这个",
        "那个",
        "看板",
        "仪表盘",
        "分析图",
        "图表",
        "新增",
        "增加",
        "添加",
        "创建",
        "生成",
        "制作",
        "做",
        "一个",
        "新的",
        "指标卡",
        "指标卡片",
        "指标",
        "卡片",
        "显示",
        "展示",
        "分析",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            candidate = match.group(1)
            for word in stop_words:
                if len(word) == 1:
                    candidate = re.sub(rf"^{re.escape(word)}+", " ", candidate)
                else:
                    candidate = candidate.replace(word, " ")
            for part in re.split(r"[\s,，。.;；、]+", candidate):
                normalized = compact_lookup_text(part)
                if len(normalized) >= 2 and normalized not in {"默认", "当前"}:
                    terms.append(normalized)
    unique_terms: list[str] = []
    for term in terms:
        if term not in unique_terms:
            unique_terms.append(term)
    return unique_terms


def explicit_dashboard_reference_terms(text: str) -> list[str]:
    terms: list[str] = []
    label_patterns = [
        r"(?:目标仪表盘|目标看板|目标|仪表盘|看板)\s*[:：]\s*([^；;，,。.\n]{1,30})",
    ]
    patterns = [
        r"(?:^|[，,。；;\s]|在|给|把|用|到)([\u4e00-\u9fffA-Za-z0-9_\- ]{1,64})(?:看板|仪表盘)",
        r"([\u4e00-\u9fffA-Za-z0-9_\-]{1,64})(?:看板|仪表盘)",
    ]
    stop_words = [
        "帮我",
        "请",
        "在",
        "给",
        "把",
        "用",
        "到",
        "目标",
        "当前",
        "这个",
        "那个",
        "看板",
        "仪表盘",
    ]
    generic_fragments = [
        "所有",
        "全部",
        "每张",
        "数据源",
        "数据表",
        "推荐",
        "适合",
        "新增",
        "增加",
        "添加",
        "创建",
        "生成",
        "制作",
        "做",
        "指标",
        "指标卡",
        "图表",
        "分析",
        "目标",
    ]
    def append_term(candidate: str, allow_generic: bool = False) -> None:
        for word in stop_words:
            if len(word) == 1:
                candidate = re.sub(rf"^\s*{re.escape(word)}+", " ", candidate)
            else:
                candidate = candidate.replace(word, " ")
        normalized = compact_lookup_text(candidate)
        if len(normalized) < 2 or normalized == "当前":
            return
        if re.fullmatch(r"第[零一二两三四五六七八九十\d]+(?:个|张)?", normalized):
            return
        meaningful = normalized
        for fragment in generic_fragments:
            meaningful = meaningful.replace(fragment, "")
        if not allow_generic and len(meaningful) < 2:
            return
        if normalized not in terms:
            terms.append(normalized)

    chinese_digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

    def parse_ordinal(raw: str) -> int:
        if raw.isdigit():
            return int(raw)
        if raw == "十":
            return 10
        if "十" in raw:
            left, right = raw.split("十", 1)
            tens = chinese_digits.get(left, 1) if left else 1
            ones = chinese_digits.get(right, 0) if right else 0
            return tens * 10 + ones
        return chinese_digits.get(raw, 0)

    for match in re.finditer(r"(?:看板|仪表盘)\s*(0*\d{1,3})(?!\d)", text):
        ordinal_term = compact_lookup_text(f"看板{match.group(1)}")
        if ordinal_term not in terms:
            terms.append(ordinal_term)
    for match in re.finditer(r"第\s*([零一二两三四五六七八九十\d]{1,4})\s*(?:个|张)?\s*(?:看板|仪表盘)", text):
        ordinal = parse_ordinal(match.group(1))
        if ordinal > 0:
            ordinal_term = compact_lookup_text(f"看板{ordinal}")
            if ordinal_term not in terms:
                terms.append(ordinal_term)
    for pattern in label_patterns:
        for match in re.finditer(pattern, text):
            append_term(match.group(1), allow_generic=True)
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            append_term(match.group(1))
    return terms


def dashboard_item_matches_terms(item: dict[str, Any], terms: list[str]) -> bool:
    if not terms:
        return True
    compact_values = [
        compact_lookup_text(str(item.get("key") or "")),
        compact_lookup_text(str(item.get("name") or "")),
    ]
    return any(
        term and any(term in value or value == term for value in compact_values)
        for term in terms
    )


def constrain_dashboard_context_to_explicit_terms(
    dashboard_context: dict[str, Any],
    terms: list[str],
) -> bool:
    if not terms:
        return False
    dashboards = [item for item in dashboard_context.get("dashboards", []) if isinstance(item, dict)]
    candidates = [
        item
        for item in dashboards
        if dashboard_item_matches_terms(item, terms)
    ]
    if not candidates:
        ordinal = next(
            (
                int(match.group(1))
                for term in terms
                if (match := re.fullmatch(r"(?:看板|仪表盘)0*(\d{1,3})", term))
            ),
            0,
        )
        if 1 <= ordinal <= len(dashboards):
            candidates = [dashboards[ordinal - 1]]
    dashboard_context["matchedDashboards"] = candidates
    if len(candidates) == 1:
        dashboard_context["selectedDashboard"] = candidates[0]
        dashboard_context["selectionConfidence"] = "explicit"
        return False
    if len(candidates) > 1:
        dashboard_context["selectedDashboard"] = {}
        dashboard_context["selectionConfidence"] = "ambiguous"
        return False
    dashboard_context["selectedDashboard"] = {}
    dashboard_context["selectionConfidence"] = "missing"
    return True


def extract_file_reference(text: str) -> str:
    match = re.search(r"([^\s\"'<>]+?\.(?:csv|xls|xlsx|xlsm|xlsb))", text, flags=re.IGNORECASE)
    return match.group(1) if match else ""


def extract_import_search_keyword(text: str, selected_table: dict[str, Any] | None = None) -> str:
    cleaned = text
    selected_table = selected_table or {}
    for ref in (selected_table.get("name"), selected_table.get("moduleKey"), selected_table.get("tableKey")):
        if ref:
            cleaned = cleaned.replace(str(ref), " ")
    for token in [
        "查一下",
        "查看",
        "筛选",
        "搜索",
        "查询",
        "最近",
        "导入历史",
        "导入任务",
        "导入日志",
        "导入",
        "任务",
        "日志",
        "历史",
        "失败原因",
        "失败",
        "原因",
        "相关",
        "有关",
        "里面",
        "里",
        "中",
        "表",
        "的",
    ]:
        cleaned = cleaned.replace(token, " ")
    parts = [part.strip(" ，。,.、:：;；'\"<>[]()（）") for part in re.split(r"\s+", cleaned)]
    parts = [part for part in parts if part]
    return parts[0] if len(parts) == 1 else ""


def _existing_table_modules(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    exists = cache(partial(table_exists, connection))
    return [
        module
        for module in load_navigation(connection)
        if module["type"] == "table" and module["tableKey"] and exists(module["tableKey"])
    ]


def table_reference_context(connection: sqlite3.Connection, text: str) -> dict[str, Any]:
    tables = _existing_table_modules(connection)
    rows_for = cache(partial(table_count, connection))
    columns_for = cache(lambda table_key: len(table_data_columns(connection, table_key)))

    matched = []
    for module in tables:
        references = [module["name"], module["moduleKey"], module["tableKey"]]
        if any(ref and ref in text for ref in references):
            matched.append(module)
    default_table = tables[0] if len(tables) == 1 else {}
    selected = matched[0] if len(matched) == 1 else default_table
    return {
        "tables": [
            {
                "name": module["name"],
                "tableKey": module["tableKey"],
                "moduleKey": module["moduleKey"],
                "rows": rows_for(module["tableKey"]),
                "columns": columns_for(module["tableKey"]),
            }
            for module in tables
        ],
        "matchedTables": [
            {
                "name": module["name"],
                "tableKey": module["tableKey"],
                "moduleKey": module["moduleKey"],
            }
            for module in matched
        ],
        "selectedTable": (
            {
                "name": selected["name"],
                "tableKey": selected["tableKey"],
                "moduleKey": selected["moduleKey"],
            }
            if selected
            else {}
        ),
        "selectionConfidence": "explicit" if len(matched) == 1 else "only-table" if default_table else "missing" if not matched else "ambiguous",
    }


def table_reference_item_by_key(connection: sqlite3.Connection, table_key: str) -> dict[str, Any]:
    if not table_key or not table_exists(connection, table_key):
        return {}
    module = next(
        (
            item
            for item in load_navigation(connection)
            if item["type"] == "table" and item["tableKey"] == table_key
        ),
        {},
    )
    return {
        "name": str(module.get("name") or table_key),
        "tableKey": table_key,
        "moduleKey": str(module.get("moduleKey") or table_key),
        "rows": table_count(connection, table_key),
        "columns": len(table_data_columns(connection, table_key)),
    }


def dashboard_reference_context(connection: sqlite3.Connection, text: str) -> dict[str, Any]:
    compact_text = compact_lookup_text(text)
    fuzzy_terms = dashboard_lookup_terms(text)
    rows = read_dashboard_config_catalog_rows(connection) if table_exists(connection, DASHBOARD_CONFIG_TABLE) else []
    dashboards = []
    matched = []
    fuzzy_scored: list[tuple[int, dict[str, Any]]] = []
    for row in rows:
        state = decode_json_or_default(row["配置JSON"], {})
        if not isinstance(state, dict):
            state = {}
        key = str(row["配置键"])
        name = str(state.get("name") or ("默认仪表盘" if key == "default" else key))
        item = {
            "key": key,
            "name": name,
        }
        dashboards.append(item)
        references = [key, name]
        compact_references = [compact_lookup_text(reference) for reference in references if reference]
        if key == "default":
            references.extend(["默认", "默认仪表盘"])
            compact_references.extend(["默认", "默认仪表盘"])
        if any(reference and reference in text for reference in references) or any(
            reference and reference in compact_text
            for reference in compact_references
        ):
            matched.append(item)
        score = 0
        normalized_name = compact_lookup_text(name)
        normalized_key = compact_lookup_text(key)
        for term in fuzzy_terms:
            if term and term in normalized_name:
                score += 100 + min(len(term), 12)
            elif term and term in normalized_key:
                score += 70 + min(len(term), 12)
        if score:
            fuzzy_scored.append((score, item))
    if matched:
        candidate_items = matched
        confidence = "explicit" if len(matched) == 1 else "ambiguous"
    else:
        max_score = max((score for score, _ in fuzzy_scored), default=0)
        candidate_items = [item for score, item in fuzzy_scored if score == max_score] if max_score else []
        confidence = "fuzzy" if len(candidate_items) == 1 else "missing" if not candidate_items else "ambiguous"
    selected = candidate_items[0] if len(candidate_items) == 1 else {}
    return {
        "dashboards": dashboards,
        "matchedDashboards": candidate_items,
        "selectedDashboard": selected,
        "selectionConfidence": confidence,
    }


def extract_dashboard_copy_name(text: str, source_name: str = "") -> str:
    patterns = [
        r"(?:作为|另存为|命名为|叫|名称为)\s*([^，。,.\s]+(?:看板|仪表盘|复盘|分析)?)",
        r"复制.+?(?:成|为)\s*([^，。,.\s]+(?:看板|仪表盘|复盘|分析)?)",
        r"(?:做一个|做个|创建一个|新建一个)\s*([^，。,.\s]+(?:看板|仪表盘|复盘|分析)?)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            name = match.group(1).strip()
            if name:
                return name
    return f"{source_name or '仪表盘'} - 副本"


def extract_rename_name(text: str, fallback: str = "") -> str:
    patterns = [
        r"(?:重命名为|改名为|命名为|名称改为|名字改为|叫做|叫)\s*([^，。,.\s]+)",
        r"(?:改成|改为)\s*([^，。,.\s]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            name = match.group(1).strip()
            if name:
                return name
    return fallback


def table_field_context(connection: sqlite3.Connection, table_key: str, text: str) -> dict[str, Any]:
    if not table_key:
        return {"columns": [], "referencedFields": [], "dimension": "", "measure": "", "dateField": "", "filters": []}
    columns = table_data_columns(connection, table_key)
    calculated = calculated_field_names(connection, table_key)
    analysis_columns = [*columns, *[field for field in calculated if field not in columns]]
    referenced = [column for column in sorted(analysis_columns, key=len, reverse=True) if column and column in text]
    measures, dimensions = infer_table_field_roles(connection, table_key, columns, calculated_columns=calculated)
    measures = list(dict.fromkeys([
        *[field for field in referenced if field in measures],
        *measures,
    ]))
    dimensions = list(dict.fromkeys([
        *[field for field in referenced if field in dimensions],
        *dimensions,
    ]))
    date_fields = [column for column in dimensions if is_date_like_column(column)]
    measure = next((field for field in referenced if field in measures), measures[0] if measures else "")
    dimension = next((field for field in referenced if field in dimensions and field != measure), "")
    if not dimension:
        dimension = next((field for field in dimensions if field != measure), "")
    date_field = next((field for field in referenced if field in date_fields), date_fields[0] if date_fields else "")
    return {
        "columns": analysis_columns,
        "referencedFields": referenced,
        "dimension": dimension,
        "measure": measure,
        "dateField": date_field,
        "measures": measures[:max(10, len([field for field in referenced if field in measures]))],
        "dimensions": dimensions[:max(12, len([field for field in referenced if field in dimensions]))],
        "filters": [],
    }


def normalize_match_text(value: str) -> str:
    return compact_lookup_text(value)




def table_field_candidate_label(table_name: str, field: str) -> str:
    clean_name = str(table_name or "").strip() or "数据源"
    if not clean_name.endswith(("表", "单", "明细")):
        clean_name = f"{clean_name}表"
    return f"{clean_name}-{field}"


def metric_field_search_terms(prompt: str) -> list[str]:
    normalized_prompt = normalize_match_text(prompt)
    terms: list[str] = []
    for quoted in re.findall(r"[“\"']([^”\"']{1,24})[”\"']", prompt):
        normalized = normalize_match_text(quoted)
        if len(normalized) >= 2:
            terms.append(normalized)
    known_terms = (*semantic_keywords("amount"), *semantic_keywords("quantity"), *semantic_keywords("ratio"))
    for term in known_terms:
        normalized = normalize_match_text(term)
        if normalized and normalized in normalized_prompt:
            terms.append(normalized)
    unique_terms: list[str] = []
    for term in terms:
        if term not in unique_terms:
            unique_terms.append(term)
    return unique_terms


def _field_candidate_readers(connection: sqlite3.Connection):
    columns_for = cache(partial(table_data_columns, connection))
    calculated_for = cache(partial(list_calculated_fields, connection, enabled_only=True))

    @cache
    def measures_for(table_key: str) -> set[str]:
        return set(infer_measure_columns(connection, table_key, columns_for(table_key)))

    return columns_for, measures_for, calculated_for


def match_field_candidates(connection: sqlite3.Connection, prompt: str, limit: int = 12, *,
                           only_table: str = "") -> list[dict[str, Any]]:
    terms = metric_field_search_terms(prompt)
    if not terms:
        return []
    modules = _existing_table_modules(connection)
    columns_for, measures_for, calculated_for = _field_candidate_readers(connection)
    metrics_for = cache(partial(list_metrics, connection, enabled_only=True))
    if only_table:
        modules = [m for m in modules if m["tableKey"] == only_table]
    scored: dict[tuple[str, str], tuple[int, dict[str, Any]]] = {}

    def add_candidate(
        *,
        table_key: str,
        table_name: str,
        field: str,
        metric_name: str = "",
        aggregation: str = "sum",
        value_format: str = "auto",
        source: str = "field",
        base_score: int = 0,
    ) -> None:
        if not field:
            return
        normalized_field = normalize_match_text(field)
        normalized_metric = normalize_match_text(metric_name)
        normalized_prompt = normalize_match_text(prompt)
        score = 0
        matched = False
        for term in terms:
            if term and term in normalized_field:
                score += 100 + min(len(term), 16)
                matched = True
            if term and normalized_metric and term in normalized_metric:
                score += 130 + min(len(term), 16)
                matched = True
            if term == "收入" and any(keyword in normalized_field for keyword in ("收入", "营收", "应结", "实付", "成交", "销售额", "gmv")):
                score += 20
                matched = True
        if not matched:
            return
        if normalized_field and normalized_field in normalized_prompt:
            score += 500 + min(len(normalized_field), 32)
        elif normalized_metric and normalized_metric in normalized_prompt:
            score += 400 + min(len(normalized_metric), 32)
        score += base_score
        key = (table_key, field)
        candidate = {
            "id": f"{table_key}:{field}",
            "label": table_field_candidate_label(table_name, field),
            "tableKey": table_key,
            "tableName": table_name,
            "field": field,
            "metricName": metric_name,
            "aggregation": aggregation or "sum",
            "valueFormat": value_format or "auto",
            "source": source,
            "score": score,
        }
        previous = scored.get(key)
        if not previous or score > previous[0]:
            scored[key] = (score, candidate)

    for module in modules:
        table_key = str(module["tableKey"])
        table_name = str(module.get("name") or table_key)
        for metric in metrics_for(table_key):
            field = str(metric.get("field") or "")
            if not field:
                continue
            fmt = metric.get("format") if isinstance(metric.get("format"), dict) else {}
            add_candidate(
                table_key=table_key,
                table_name=table_name,
                field=field,
                metric_name=str(metric.get("name") or ""),
                aggregation=str(metric.get("aggregation") or "sum"),
                value_format="currency" if str(fmt.get("type") or "") == "currency" else "auto",
                source="metric",
                base_score=10,
            )
        columns = columns_for(table_key)
        measure_set = measures_for(table_key)
        for field in columns:
            add_candidate(
                table_key=table_key,
                table_name=table_name,
                field=field,
                aggregation="sum" if field in measure_set else "count",
                value_format="auto",
                source="field",
                base_score=4 if field in measure_set else 0,
            )
        raw_column_set = set(columns)
        for calculated in calculated_for(table_key):
            field = str(calculated.get("name") or "")
            if not field or field in raw_column_set:
                continue
            value_type = str(calculated.get("valueType") or "number").lower()
            fmt = calculated.get("format") if isinstance(calculated.get("format"), dict) else {}
            format_type = str(fmt.get("type") or "").lower()
            add_candidate(
                table_key=table_key,
                table_name=table_name,
                field=field,
                aggregation="sum" if value_type == "number" else "count",
                value_format=format_type if format_type in {"currency", "percent"} else "auto",
                source="calculated",
                base_score=8 if value_type == "number" else 2,
            )

    return [
        candidate
        for _, candidate in sorted(scored.values(), key=lambda item: (-item[0], str(item[1]["label"])))[:limit]
    ]


def semantic_field_candidate_pool(
    connection: sqlite3.Connection,
    *,
    only_table: str = "",
    with_values: bool = True,
    profiles_for_request: RequestValueProfiles | None = None,
    value_profiles: FieldValueProfileSampler | None = None,
) -> list[dict[str, Any]]:
    value_profiles = value_profiles or FieldValueProfileSampler(connection)
    modules = _existing_table_modules(connection)
    columns_for, measures_for, calculated_for = _field_candidate_readers(connection)
    if only_table:
        modules = [m for m in modules if m["tableKey"] == only_table]
    semantic_by_key = {
        (str(item.get("tableKey") or ""), str(item.get("field") or "")): item
        for item in list_semantics(connection)
    }
    metrics_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for metric in list_metrics(connection, enabled_only=True):
        key = (str(metric.get("tableKey") or ""), str(metric.get("field") or ""))
        if key[0] and key[1]:
            metrics_by_key.setdefault(key, []).append(metric)
    items: list[dict[str, Any]] = []
    for module in modules:
        table_key = str(module["tableKey"])
        table_name = str(module.get("name") or table_key)
        columns = columns_for(table_key)
        profiles = []
        if with_values:
            profiles = (profiles_for_request.read(table_key, columns) if profiles_for_request is not None
                        else value_profiles.sample(table_key, columns))
        value_profile_by_field = {p["field"]: p for p in profiles if p.get("groupable")}
        measure_set = measures_for(table_key)
        for field in columns:
            semantic = semantic_by_key.get((table_key, field), {})
            field_metrics = metrics_by_key.get((table_key, field), [])
            metric_names = [str(metric.get("name") or "") for metric in field_metrics if metric.get("name")]
            fmt = next(
                (
                    metric.get("format")
                    for metric in field_metrics
                    if isinstance(metric.get("format"), dict) and metric.get("format")
                ),
                {},
            )
            items.append(
                {
                    "id": f"{table_key}:{field}",
                    "label": table_field_candidate_label(table_name, field),
                    "tableKey": table_key,
                    "tableName": table_name,
                    "field": field,
                    "role": str(semantic.get("role") or ("measure" if field in measure_set else "")),
                    "tags": semantic.get("tags", []) if isinstance(semantic.get("tags"), list) else [],
                    "semanticConfidence": float(semantic.get("confidence") or 0),
                    "semanticSource": str(semantic.get("source") or "auto"),
                    "metrics": metric_names[:4],
                    "aggregation": str(field_metrics[0].get("aggregation") or "sum") if field_metrics else ("sum" if field in measure_set else "count"),
                    "valueFormat": "currency" if isinstance(fmt, dict) and str(fmt.get("type") or "") == "currency" else "auto",
                    "source": "metric" if field_metrics else "field",
                    "valueProfile": value_profile_by_field.get(field, {}),
                }
            )
        raw_column_set = set(columns)
        for calculated in calculated_for(table_key):
            field = str(calculated.get("name") or "")
            if not field or field in raw_column_set:
                continue
            field_metrics = metrics_by_key.get((table_key, field), [])
            metric_names = [str(metric.get("name") or "") for metric in field_metrics if metric.get("name")]
            value_type = str(calculated.get("valueType") or "number").lower()
            fmt = calculated.get("format") if isinstance(calculated.get("format"), dict) else {}
            metric_fmt = next(
                (
                    metric.get("format")
                    for metric in field_metrics
                    if isinstance(metric.get("format"), dict) and metric.get("format")
                ),
                {},
            )
            items.append(
                {
                    "id": f"{table_key}:{field}",
                    "label": table_field_candidate_label(table_name, field),
                    "tableKey": table_key,
                    "tableName": table_name,
                    "field": field,
                    "role": "measure" if value_type == "number" else "dimension",
                    "tags": ["calculated", str(calculated.get("formulaType") or "")],
                    "metrics": metric_names[:4],
                    "aggregation": str(field_metrics[0].get("aggregation") or "sum") if field_metrics else ("sum" if value_type == "number" else "count"),
                    "valueFormat": (
                        "currency"
                        if (
                            isinstance(metric_fmt, dict)
                            and str(metric_fmt.get("type") or "") == "currency"
                        )
                        or str(fmt.get("type") or "") == "currency"
                        else "auto"
                    ),
                    "source": "calculated",
                }
            )
    return items


def coherent_prompt_field_table(
    prompt: str,
    field_pool: list[dict[str, Any]],
    model_candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Prefer one table that covers the requested dimension and measure together."""
    initial = resolve_field_bindings(prompt, field_pool, model_candidates or [])
    evidence_by_table: dict[str, dict[str, Any]] = {}
    for binding in initial.get("bindings", []):
        mention = str(binding.get("mention") or "")
        if not mention:
            continue
        for candidate in binding.get("candidates", []):
            table_key = str(candidate.get("tableKey") or "")
            if not table_key or float(candidate.get("score") or 0) < 0.55:
                continue
            evidence = evidence_by_table.setdefault(
                table_key,
                {"mentions": set(), "roles": set()},
            )
            evidence["mentions"].add(mention)
            evidence["roles"].add(str(candidate.get("role") or ""))
    ranked: list[tuple[int, int, str]] = []
    for table_key, evidence in evidence_by_table.items():
        roles = evidence["roles"]
        has_measure = "measure" in roles
        has_grouping = any(role != "measure" for role in roles)
        ranked.append((len(evidence["mentions"]), int(has_measure and has_grouping), table_key))
    ranked.sort(key=lambda item: (-item[0], -item[1], item[2]))
    if not ranked or ranked[0][0] < 2 or ranked[0][1] != 1:
        return {}
    if len(ranked) > 1 and ranked[0][:2] == ranked[1][:2]:
        return {}
    table_key = ranked[0][2]
    resolved = resolve_field_bindings(
        prompt,
        field_pool,
        model_candidates or [],
        preferred_table_key=table_key,
    )
    selected = [
        item
        for item in resolved.get("selected", [])
        if str(item.get("tableKey") or "") == table_key and item.get("mentions")
    ]
    selected = list({str(item.get("id") or ""): item for item in selected}.values())
    grouping_segments = [
        normalize_match_text(segment)
        for segment in re.findall(r"(?:按|以)([^，。；;]{1,32}?)(?:分组|汇总|排行|排名)", prompt, flags=re.IGNORECASE)
    ]
    selected.sort(key=lambda item: (
        0
        if any(normalize_match_text(item.get("field")) in segment for segment in grouping_segments)
        else 2
        if str(item.get("role") or "") == "measure"
        else 1,
        str(item.get("field") or ""),
    ))
    selected_roles = {str(item.get("role") or "") for item in selected}
    if "measure" not in selected_roles or not any(role != "measure" for role in selected_roles):
        return {}
    return {
        "tableKey": table_key,
        "selected": selected,
        "fieldResolution": resolved,
        "mentionCount": ranked[0][0],
    }




def confidence_number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, number))


def normalize_business_scope_candidates(
    raw_items: Any,
    fields_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows = raw_items if isinstance(raw_items, list) else []
    candidates: list[dict[str, Any]] = []
    signatures: set[tuple[tuple[str, str, str], ...]] = set()
    operator_aliases = {"=": "equals", "eq": "equals", "equals": "equals", "contains": "contains"}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        filters: list[dict[str, Any]] = []
        table_key = ""
        for raw_filter in row.get("filters", []) if isinstance(row.get("filters"), list) else []:
            if not isinstance(raw_filter, dict):
                continue
            field_id = str(raw_filter.get("fieldId") or "").strip()
            field = fields_by_id.get(field_id)
            operator = operator_aliases.get(str(raw_filter.get("operator") or "equals").strip().lower(), "")
            value = str(raw_filter.get("value") or "").strip()
            if not field or not operator or not value:
                continue
            current_table_key = str(field.get("tableKey") or "")
            if table_key and current_table_key != table_key:
                filters = []
                break
            profile = field.get("valueProfile") if isinstance(field.get("valueProfile"), dict) else {}
            option = next(
                (
                    item for item in profile.get("values", [])
                    if isinstance(item, dict) and str(item.get("value") or "").strip() == value
                ),
                None,
            )
            if not option:
                continue
            table_key = current_table_key
            filters.append({
                "fieldId": field_id,
                "tableKey": current_table_key,
                "field": str(field.get("field") or ""),
                "operator": operator,
                "value": value,
                "profileCount": int(option.get("count") or 0),
            })
        signature = tuple(sorted((item["fieldId"], item["operator"], item["value"]) for item in filters))
        confidence = confidence_number(row.get("confidence"), 0.5)
        if not filters or not table_key or confidence < 0.45 or signature in signatures:
            continue
        signatures.add(signature)
        label = str(row.get("label") or "").strip() or " 且 ".join(
            f"{item['field']}={'包含' if item['operator'] == 'contains' else ''}{item['value']}" for item in filters
        )
        candidates.append({
            "key": str(row.get("key") or f"scope-{index + 1}").strip(),
            "label": label[:80],
            "tableKey": table_key,
            "combinator": "AND",
            "filters": filters,
            "confidence": confidence,
            "reason": str(row.get("reason") or "").strip()[:240],
        })
    return sorted(candidates, key=lambda item: (-float(item["confidence"]), len(item["filters"]), item["label"]))[:3]


def add_business_scope_evidence(
    connection: sqlite3.Connection,
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    for candidate in candidates:
        try:
            query = build_generic_table_query(connection, str(candidate["tableKey"]), {
                "mode": "aggregate",
                "aggregation": "count",
                "filters": candidate["filters"],
            })
            candidate["matchedRows"] = int(query.get("filteredRows") or 0)
        except (ValueError, sqlite3.Error):
            candidate["matchedRows"] = None
    return candidates


def derive_business_scope_alternatives(
    candidates: list[dict[str, Any]],
    categorical_patterns: list[dict[str, Any]],
    fields_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Derive an equivalent status combination from verified categorical joint rows."""
    output = list(candidates)
    signatures = {
        tuple(sorted((str(rule.get("fieldId") or ""), str(rule.get("operator") or ""), str(rule.get("value") or "")) for rule in candidate.get("filters", [])))
        for candidate in candidates
    }
    for candidate in candidates:
        filters = candidate.get("filters") if isinstance(candidate.get("filters"), list) else []
        if len(filters) != 1 or not text_has_any(str(filters[0].get("field") or ""), ["类型", "分类", "类别"]):
            continue
        direct_filter = filters[0]
        table_key = str(candidate.get("tableKey") or "")
        pattern = next(
            (item for item in categorical_patterns if str(item.get("tableKey") or "") == table_key and direct_filter["field"] in item.get("fields", [])),
            None,
        )
        if not pattern:
            continue
        matching_rows = [
            row for row in pattern.get("rows", [])
            if isinstance(row, dict) and str(row.get(direct_filter["field"]) or "") == str(direct_filter["value"])
        ]
        if not matching_rows or sum(int(row.get("记录数") or 0) for row in matching_rows) != candidate.get("matchedRows"):
            continue
        alternative_filters: list[dict[str, Any]] = []
        for field_name in pattern.get("fields", []):
            if field_name == direct_filter["field"]:
                continue
            values = {str(row.get(field_name) or "").strip() for row in matching_rows if str(row.get(field_name) or "").strip()}
            field_id = f"{table_key}:{field_name}"
            field = fields_by_id.get(field_id)
            if len(values) != 1 or not field:
                continue
            value = values.pop()
            profile = field.get("valueProfile") if isinstance(field.get("valueProfile"), dict) else {}
            profile_value = next((item for item in profile.get("values", []) if str(item.get("value") or "") == value), {})
            alternative_filters.append({
                "fieldId": field_id,
                "tableKey": table_key,
                "field": field_name,
                "operator": "equals",
                "value": value,
                "profileCount": int(profile_value.get("count") or 0),
            })
        signature = tuple(sorted((rule["fieldId"], rule["operator"], rule["value"]) for rule in alternative_filters))
        if len(alternative_filters) < 2 or signature in signatures:
            continue
        signatures.add(signature)
        label = re.sub(r"（[^（）]{0,40}）$", "", str(candidate.get("label") or "业务口径"))
        output.append({
            "key": f"{candidate.get('key') or 'scope'}-status-combination",
            "label": f"{label}（状态组合）",
            "tableKey": table_key,
            "combinator": "AND",
            "filters": alternative_filters,
            "confidence": max(0.45, float(candidate.get("confidence") or 0.5) - 0.07),
            "reason": (
                "真实联合分布显示，" + " 且 ".join(f"{rule['field']}={rule['value']}" for rule in alternative_filters)
                + f" 同样覆盖 {int(candidate.get('matchedRows') or 0):,} 行，可作为可解释的状态组合备选。"
            )[:240],
        })
    return output


def refine_business_scope_candidates(
    connection: sqlite3.Connection,
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Prefer a direct business category when it explains the same verified rows."""
    refined: list[dict[str, Any]] = []
    for candidate in candidates:
        filters = candidate.get("filters") if isinstance(candidate.get("filters"), list) else []
        matched_rows = candidate.get("matchedRows")
        direct_filter = next(
            (
                rule for rule in filters
                if isinstance(rule, dict)
                and text_has_any(str(rule.get("field") or ""), ["类型", "分类", "类别"])
            ),
            None,
        )
        if direct_filter and len(filters) == 1 and int(matched_rows or 0) > 0:
            candidate = {
                **candidate,
                "confidence": max(float(candidate.get("confidence") or 0), 0.92),
                "reason": (
                    f"分类字段“{direct_filter.get('field')}”直接命中 {int(matched_rows):,} 行；"
                    "真实联合分布显示这些记录同时满足相关状态条件，因此作为字段更少的首选。"
                ),
            }
        if direct_filter and len(filters) > 1 and matched_rows is not None:
            try:
                query = build_generic_table_query(connection, str(candidate["tableKey"]), {
                    "mode": "aggregate",
                    "aggregation": "count",
                    "filters": [direct_filter],
                })
                direct_rows = int(query.get("filteredRows") or 0)
            except (ValueError, sqlite3.Error):
                direct_rows = -1
            if direct_rows == matched_rows:
                candidate = {
                    **candidate,
                    "filters": [direct_filter],
                    "confidence": max(float(candidate.get("confidence") or 0), 0.92),
                    "reason": (
                        f"{candidate.get('reason') or ''} 样本校验显示该分类字段单独命中相同的 {direct_rows:,} 行，"
                        "因此作为更精简的推荐口径。"
                    ).strip()[:240],
                }
        refined.append(candidate)

    direct_rows = {
        int(candidate.get("matchedRows") or 0)
        for candidate in refined
        if len(candidate.get("filters") or []) == 1
        and text_has_any(str((candidate.get("filters") or [{}])[0].get("field") or ""), ["类型", "分类", "类别"])
        and int(candidate.get("matchedRows") or 0) > 0
    }
    refined = [
        {
            **candidate,
            "confidence": 0.85,
            "reason": f"真实联合分布与直接分类口径均命中 {int(candidate.get('matchedRows') or 0):,} 行；条件更多，因此保留为可解释备选。",
        }
        if len(candidate.get("filters") or []) > 1 and int(candidate.get("matchedRows") or 0) in direct_rows
        else candidate
        for candidate in refined
    ]

    deduplicated: dict[tuple[tuple[str, str, str], ...], dict[str, Any]] = {}
    for candidate in refined:
        signature = tuple(sorted(
            (str(rule.get("fieldId") or ""), str(rule.get("operator") or ""), str(rule.get("value") or ""))
            for rule in candidate.get("filters", [])
            if isinstance(rule, dict)
        ))
        current = deduplicated.get(signature)
        if not current or float(candidate.get("confidence") or 0) > float(current.get("confidence") or 0):
            deduplicated[signature] = candidate

    def rank(candidate: dict[str, Any]) -> tuple[int, float, int, str]:
        filters = candidate.get("filters") if isinstance(candidate.get("filters"), list) else []
        direct_category = len(filters) == 1 and text_has_any(
            str(filters[0].get("field") or ""), ["类型", "分类", "类别"]
        )
        return (-int(direct_category), -float(candidate.get("confidence") or 0), len(filters), str(candidate.get("label") or ""))

    return sorted(deduplicated.values(), key=rank)[:3]


def normalize_semantic_metric_requests(
    raw_items: Any,
    fields_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows = raw_items if isinstance(raw_items, list) else []
    requests: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    valid_aggregations = {"count", "count-distinct", "sum", "avg", "min", "max"}
    for row in rows:
        if not isinstance(row, dict):
            continue
        aggregation = str(row.get("aggregation") or "").strip().lower().replace("_", "-")
        field_id = str(row.get("fieldId") or "").strip()
        field = fields_by_id.get(field_id) if field_id else None
        if aggregation not in valid_aggregations or (aggregation != "count" and not field):
            continue
        title = str(row.get("title") or "").strip()[:80]
        if not title:
            continue
        field_name = str((field or {}).get("field") or "")
        signature = (title, field_name, aggregation)
        if signature in seen:
            continue
        seen.add(signature)
        value_format = str(row.get("valueFormat") or (field or {}).get("valueFormat") or "auto").strip()
        if value_format not in {"auto", "plain", "currency", "percent"}:
            value_format = "auto"
        requests.append({
            "title": title,
            "fieldId": field_id,
            "tableKey": str((field or {}).get("tableKey") or ""),
            "field": field_name,
            "aggregation": aggregation,
            "valueFormat": value_format,
            "decimalPlaces": 2 if value_format == "currency" else 0,
            "confidence": confidence_number(row.get("confidence"), 0.5),
            "reason": str(row.get("reason") or "").strip()[:240],
        })
    return requests[:6]


def confirmed_business_scope_from_prompt(
    prompt: str,
    field_pool: list[dict[str, Any]],
    selected_table_key: str = "",
) -> dict[str, Any]:
    if "业务口径确认：" not in prompt:
        return {}
    segment = prompt.rsplit("业务口径确认：", 1)[1].split("；", 1)[0].strip()
    groups = re.findall(r"（([^（）]+)）", segment)
    expression = next((item for item in reversed(groups) if "=" in item or "等于" in item or "包含" in item), "")
    if not expression:
        return {}
    fields_by_name = {
        str(item.get("field") or ""): item
        for item in field_pool
        if item.get("field") and item.get("tableKey")
        and (not selected_table_key or str(item.get("tableKey") or "") == selected_table_key)
    }
    filters: list[dict[str, Any]] = []
    table_key = ""
    for clause in re.split(r"\s+AND\s+", expression, flags=re.IGNORECASE):
        field_name = next((name for name in sorted(fields_by_name, key=len, reverse=True) if clause.startswith(name)), "")
        field = fields_by_name.get(field_name)
        if not field:
            return {}
        tail = clause[len(field_name):].strip()
        operator = "contains" if tail.startswith("包含") else "equals"
        value = re.sub(r"^(?:包含|等于|=)\s*", "", tail).strip()
        current_table_key = str(field.get("tableKey") or "")
        profile = field.get("valueProfile") if isinstance(field.get("valueProfile"), dict) else {}
        profile_value = next((item for item in profile.get("values", []) if str(item.get("value") or "") == value), None)
        if not value or not profile_value or (table_key and current_table_key != table_key):
            return {}
        table_key = current_table_key
        filters.append({
            "fieldId": str(field.get("id") or f"{table_key}:{field_name}"),
            "tableKey": table_key,
            "field": field_name,
            "operator": operator,
            "value": value,
            "profileCount": int(profile_value.get("count") or 0),
        })
    if not filters:
        return {}
    return {
        "key": "confirmed-business-scope",
        "label": segment[:segment.rfind("（")].strip() or "用户确认口径",
        "tableKey": table_key,
        "combinator": "AND",
        "filters": filters,
        "confidence": 1.0,
        "reason": "用户已在匹配对象阶段明确选择该业务口径。",
    }


def semantic_categorical_patterns(
    connection: sqlite3.Connection,
    table_context: dict[str, Any],
    dashboard_context: dict[str, Any],
    field_pool: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    selected_table_key = str((table_context.get("selectedTable") or {}).get("tableKey") or "")
    table_keys = [selected_table_key] if selected_table_key else []
    if not table_keys:
        table_keys = [str(item.get("tableKey") or "") for item in table_context.get("tables", [])[:2]]
    patterns: list[dict[str, Any]] = []
    for table_key in table_keys:
        categorical_fields = [
            str(item.get("field") or "")
            for item in field_pool
            if str(item.get("tableKey") or "") == table_key
            and text_has_any(str(item.get("field") or ""), ["状态", "类型", "方式", "阶段", "结果"])
            and 1 < int((item.get("valueProfile") or {}).get("distinctCount") or 0) <= 20
        ][:3]
        if len(categorical_fields) < 2:
            continue
        try:
            query = build_generic_table_query(connection, table_key, {
                "mode": "aggregate",
                "groupFields": [{"field": field} for field in categorical_fields],
                "aggregation": "count",
                "limit": 12,
            })
        except (ValueError, sqlite3.Error):
            continue
        patterns.append({
            "tableKey": table_key,
            "fields": categorical_fields,
            "rows": query.get("rows", []),
        })
    return patterns
