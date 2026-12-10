from __future__ import annotations

import json
import sqlite3
from typing import Any

from bi_metadata import (
    list_metrics,
    list_semantics,
    load_llm_private_config,
)
from calculated_fields import list_calculated_fields
from formula_engine import ast_dependencies, parse_and_validate_formula
from llm_client import chat_completion, parse_json_content
from sqlite_helpers import table_columns


def suggest_metric_formula(
    connection: sqlite3.Connection,
    prompt: str,
    table_key: str,
) -> dict[str, Any]:
    llm_config = load_llm_private_config(connection)
    if not llm_config.get("apiKey"):
        raise ValueError("本地 LLM 尚未配置，无法生成公式草案")
    raw_fields = [field for field in table_columns(connection, table_key) if field != "id"]
    calc_fields = list_calculated_fields(connection, table_key, enabled_only=True)
    calc_names = [field["name"] for field in calc_fields]
    analysis_fields = set(raw_fields) | set(calc_names)
    metrics = list_metrics(connection, table_key, enabled_only=True)[:24]
    semantics = list_semantics(connection, table_key)
    measure_fields = [
        str(item.get("field") or "")
        for item in semantics
        if str(item.get("role") or "") == "measure" and str(item.get("field") or "") in analysis_fields
    ]
    formula_examples = []
    if raw_fields:
        formula_examples.append({
            "request": f"统计{raw_fields[0]}的非空记录数",
            "formulaText": f"COUNT([{raw_fields[0]}])",
        })
    if len(measure_fields) >= 2:
        formula_examples.append({
            "request": f"计算{measure_fields[0]}占{measure_fields[1]}的比例",
            "formulaText": f"SAFE_DIVIDE(SUM([{measure_fields[0]}]),SUM([{measure_fields[1]}]))",
        })
    elif measure_fields:
        formula_examples.append({
            "request": f"计算{measure_fields[0]}合计",
            "formulaText": f"SUM([{measure_fields[0]}])",
        })
    messages = [
        {
            "role": "system",
            "content": (
                "你是本地 BI 系统的看板公式助手。"
                "只根据用户需求和给定字段生成一个临时公式计算，不要执行写入。"
                "公式语法接近 Excel，但字段必须用 [字段名] 引用。"
                "支持函数：SUM、AVG、MIN、MAX、COUNT、COUNT_DISTINCT、IF、ABS、ROUND、COALESCE、SAFE_DIVIDE、CONCAT。"
                "看板聚合公式必须包含 SUM/AVG/COUNT 等聚合函数。"
                "只能使用给定字段，不要编造字段名，不要输出 SQL。"
                "输出严格 JSON："
                '{"metricName":"短指标名","formulaText":"公式",'
                '"explanation":"一句话说明","warnings":["风险"]}。'
            ),
        },
        {
            "role": "user",
            "content": json.dumps({
                "userRequest": prompt,
                "tableKey": table_key,
                "rawFields": raw_fields,
                "calculatedFields": calc_names,
                "existingMetrics": [
                    {
                        "name": metric.get("name"),
                        "field": metric.get("field"),
                        "aggregation": metric.get("aggregation"),
                        "metricType": metric.get("metricType"),
                    }
                    for metric in metrics
                ],
                "examples": formula_examples,
            }, ensure_ascii=False),
        },
    ]
    llm_result = chat_completion(
        llm_config,
        messages,
        max_tokens=1200,
        temperature=0.1,
        timeout=75,
    )
    parsed = parse_json_content(str(llm_result.get("content") or ""))
    if not isinstance(parsed, dict):
        raise ValueError("LLM 返回格式异常")
    formula_text = str(parsed.get("formulaText") or "").strip()
    metric_name = str(parsed.get("metricName") or "自定义公式").strip() or "自定义公式"
    if not formula_text:
        raise ValueError("LLM 未返回公式")
    formula_ast = parse_and_validate_formula(formula_text, mode="aggregate", available_fields=analysis_fields)
    return {
        "scope": "metric",
        "tableKey": table_key,
        "metricName": metric_name[:80],
        "formulaText": formula_text,
        "formulaAst": formula_ast,
        "dependencies": {"fields": ast_dependencies(formula_ast)},
        "explanation": str(parsed.get("explanation") or ""),
        "warnings": parsed.get("warnings") if isinstance(parsed.get("warnings"), list) else [],
        "llm": {
            "provider": llm_result.get("provider"),
            "model": llm_result.get("model"),
            "usage": llm_result.get("usage", {}),
        },
    }
