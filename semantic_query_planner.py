from __future__ import annotations

import re
from collections import deque
from typing import Any

from relationship_tools import is_finite_relationship_metric, relationship_reconciliation_issues


PLAN_SCHEMA = "abcd-semantic-query-plan/v1"


def normalize_semantic_text(value: Any) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(value or "").casefold())


def relationship_candidate_evidence(
    relevance_score: int,
    overlap_ratio: float,
    *,
    samples_available: bool,
) -> dict[str, Any]:
    """Keep name similarity useful without presenting it as join evidence."""
    relevance = max(0.0, min(1.0, float(relevance_score) / 150.0))
    overlap = max(0.0, min(1.0, float(overlap_ratio)))
    if not samples_available:
        return {
            "confidence": round(min(0.55, relevance * 0.55), 2),
            "evidenceStatus": "unverified",
            "autoPlannable": False,
            "requiresPreview": True,
        }
    if overlap <= 0:
        return {
            "confidence": round(min(0.18, relevance * 0.18), 2),
            "evidenceStatus": "no-overlap",
            "autoPlannable": False,
            "requiresPreview": True,
        }
    if overlap < 0.10:
        return {
            "confidence": round(min(0.35, 0.18 + overlap * 1.7), 2),
            "evidenceStatus": "weak-overlap",
            "autoPlannable": False,
            "requiresPreview": True,
        }
    if overlap < 0.30:
        return {
            "confidence": round(min(0.58, 0.35 + overlap * 0.75), 2),
            "evidenceStatus": "review-required",
            "autoPlannable": False,
            "requiresPreview": True,
        }
    confidence = min(0.96, 0.50 + overlap * 0.42 + relevance * 0.08)
    return {
        "confidence": round(confidence, 2),
        "evidenceStatus": "strong" if overlap >= 0.70 else "supported",
        "autoPlannable": False,
        "requiresPreview": True,
    }


def _candidate_mentions(prompt_text: str, candidate: dict[str, Any]) -> list[str]:
    mentions: list[str] = []
    for raw in [candidate.get("field"), *(candidate.get("metrics") or [])]:
        normalized = normalize_semantic_text(raw)
        aliases = [normalized]
        unitless = re.sub(r"(?:人民币|百分比|元|万元|亿元|个|件|次|人|天|小时)$", "", normalized)
        if len(unitless) >= 2 and unitless != normalized:
            aliases.append(unitless)
        quantity_alias = re.sub(r"数量$", "数", normalized)
        if len(quantity_alias) >= 2 and quantity_alias != normalized:
            aliases.append(quantity_alias)
        for alias in aliases:
            if len(alias) >= 2 and alias in prompt_text and alias not in mentions:
                mentions.append(alias)
    if not mentions:
        return []
    # Full field names and their unitless aliases identify the same binding.
    # Keep the most specific match so one field cannot create duplicate groups.
    return [max(mentions, key=lambda item: (len(item), item))]


def _score_field_candidate(
    prompt_text: str,
    candidate: dict[str, Any],
    model_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    candidate_id = str(candidate.get("id") or "")
    model_item = model_by_id.get(candidate_id, {})
    mentions = _candidate_mentions(prompt_text, candidate)
    has_model_confidence = "confidence" in model_item
    model_confidence = max(0.0, min(1.0, float(model_item.get("confidence") or 0))) if has_model_confidence else 0.0
    if not mentions and not has_model_confidence:
        return None

    score = model_confidence * 0.52
    reasons: list[str] = []
    if has_model_confidence:
        reasons.append(f"模型候选 {model_confidence:.2f}")
    metric_names = {normalize_semantic_text(item) for item in candidate.get("metrics") or []}
    if mentions:
        score += 0.58
        reasons.append("问题明确提到字段")
    if metric_names & set(mentions):
        score += 0.08
        reasons.append("问题明确提到已定义指标")
    table_name = normalize_semantic_text(candidate.get("tableName"))
    if table_name and len(table_name) >= 2 and table_name in prompt_text:
        score += 0.18
        reasons.append("问题明确提到数据表")
    semantic_confidence = max(0.0, min(1.0, float(candidate.get("semanticConfidence") or 0)))
    if candidate.get("semanticSource") == "manual":
        score += 0.08 * semantic_confidence
        reasons.append("人工确认语义")
    role = str(candidate.get("role") or "")
    if role == "measure" and any(token in prompt_text for token in ("合计", "总额", "金额", "数量", "平均", "指标")):
        score += 0.05
    if role in {"dimension", "time", "status"} and any(token in prompt_text for token in ("按", "分组", "趋势", "分布")):
        score += 0.05
    return {
        "id": candidate_id,
        "tableKey": str(candidate.get("tableKey") or ""),
        "tableName": str(candidate.get("tableName") or ""),
        "field": str(candidate.get("field") or ""),
        "role": role,
        "score": round(score, 4),
        "mentions": mentions,
        "reasons": reasons,
    }


def resolve_field_bindings(
    prompt: str,
    field_pool: list[dict[str, Any]],
    model_candidates: list[dict[str, Any]] | None = None,
    *,
    preferred_table_key: str = "",
) -> dict[str, Any]:
    prompt_text = normalize_semantic_text(prompt)
    model_by_id = {
        str(item.get("id") or ""): item
        for item in (model_candidates or [])
        if isinstance(item, dict) and item.get("id")
    }
    scored = []
    for candidate in field_pool:
        item = _score_field_candidate(prompt_text, candidate, model_by_id)
        if item is None:
            continue
        if preferred_table_key and item["tableKey"] == preferred_table_key:
            item["score"] = round(item["score"] + 0.14, 4)
            item["reasons"] = [*item["reasons"], "当前分析已选定该数据表"]
        scored.append(item)
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in scored:
        keys = item["mentions"] or ["__model__"]
        for key in keys:
            groups.setdefault(key, []).append(item)

    bindings: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for mention, rows in groups.items():
        ranked = sorted(rows, key=lambda item: (-item["score"], item["tableName"], item["field"]))
        top = ranked[0]
        second = ranked[1] if len(ranked) > 1 else None
        gap = round(top["score"] - (second["score"] if second else 0), 4)
        duplicate_field_across_tables = bool(
            second
            and normalize_semantic_text(top["field"]) == normalize_semantic_text(second["field"])
            and top["tableKey"] != second["tableKey"]
            and top["tableKey"] != preferred_table_key
            and normalize_semantic_text(top["tableName"]) not in prompt_text
            and normalize_semantic_text(second["tableName"]) not in prompt_text
        )
        top_table_is_explicit = bool(
            second
            and (
                top["tableKey"] == preferred_table_key
                or (
                    normalize_semantic_text(top["tableName"]) in prompt_text
                    and normalize_semantic_text(second["tableName"]) not in prompt_text
                )
            )
        )
        status = "resolved"
        if top["score"] < 0.55:
            status = "low-confidence"
        elif second and ((gap < 0.12 and not top_table_is_explicit) or duplicate_field_across_tables):
            status = "ambiguous"
        payload = {
            "mention": "" if mention == "__model__" else mention,
            "status": status,
            "scoreGap": gap,
            "selected": top if status == "resolved" else None,
            "candidates": ranked[:5],
        }
        bindings.append(payload)
        if status != "resolved":
            unresolved.append(payload)

    if not bindings:
        overall_status = "missing"
    elif unresolved:
        overall_status = "needs-clarification"
    else:
        overall_status = "resolved"
    selected = [item["selected"] for item in bindings if item.get("selected")]
    return {
        "status": overall_status,
        "bindings": bindings,
        "selected": selected,
        "unresolved": unresolved,
    }


def _relationship_risk(relationship: dict[str, Any], direction: str) -> dict[str, Any]:
    validation = relationship.get("validation") if isinstance(relationship.get("validation"), dict) else {}
    metrics = validation.get("metrics") if isinstance(validation.get("metrics"), dict) else {}
    issues = [str(item) for item in validation.get("issues") or []]
    inflation = metrics.get("rowInflationRate", metrics.get("rowExpansion", 1))
    risks: list[str] = []
    if validation.get("status") != "validated":
        risks.append("relationship-not-validated")
    if not is_finite_relationship_metric(inflation):
        inflation = None
        risks.append("invalid-row-inflation")
    elif inflation > 1:
        risks.append("row-inflation")
    if metrics.get("passthroughDuplicateMatchedKeyGroups"):
        risks.append("passthrough-duplicate-matches")
    if any(metrics.get(key) == 0 for key in ("leftRows", "matchedLeftRows")):
        risks.append("no-matched-rows")
    if issues:
        risks.append("validation-issues")
    if relationship_reconciliation_issues(metrics):
        risks.append("metric-reconciliation-failed")
    join_type = str(relationship.get("joinType") or "left")
    if direction == "reverse" and join_type not in {"inner"}:
        risks.append("reverse-join-direction")
    return {
        "safe": not risks,
        "risks": risks,
        "rowInflationRate": inflation,
        "validationStatus": str(validation.get("status") or "missing"),
        "validationIssues": issues[:5],
    }


def _relationship_graph(relationships: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    graph: dict[str, list[dict[str, Any]]] = {}
    for relationship in relationships:
        if not relationship.get("enabled", True):
            continue
        left = str(relationship.get("leftTableKey") or "")
        right = str(relationship.get("rightTableKey") or "")
        if not left or not right:
            continue
        graph.setdefault(left, []).append({"target": right, "direction": "forward", "relationship": relationship})
        graph.setdefault(right, []).append({"target": left, "direction": "reverse", "relationship": relationship})
    return graph


def find_relationship_paths(
    relationships: list[dict[str, Any]],
    start_table: str,
    target_table: str,
    *,
    max_hops: int = 3,
    limit: int = 5,
) -> list[dict[str, Any]]:
    if not start_table or not target_table:
        return []
    if start_table == target_table:
        return [{"tables": [start_table], "hops": [], "safe": True, "risks": []}]
    graph = _relationship_graph(relationships)
    queue = deque([(start_table, [start_table], [])])
    paths: list[dict[str, Any]] = []
    while queue and len(paths) < limit:
        current, visited, hops = queue.popleft()
        if len(hops) >= max_hops:
            continue
        for edge in graph.get(current, []):
            target = edge["target"]
            if target in visited:
                continue
            relationship = edge["relationship"]
            risk = _relationship_risk(relationship, edge["direction"])
            hop = {
                "relationKey": str(relationship.get("relationKey") or ""),
                "fromTable": current,
                "toTable": target,
                "direction": edge["direction"],
                "joinType": str(relationship.get("joinType") or "left"),
                "fieldMappings": relationship.get("fieldMappings") or [],
                "risk": risk,
            }
            next_hops = [*hops, hop]
            next_visited = [*visited, target]
            if target == target_table:
                risks = [risk_item for item in next_hops for risk_item in item["risk"]["risks"]]
                paths.append({"tables": next_visited, "hops": next_hops, "safe": not risks, "risks": list(dict.fromkeys(risks))})
            else:
                queue.append((target, next_visited, next_hops))
    return sorted(paths, key=lambda item: (not item["safe"], len(item["hops"]), len(item["risks"])))


def build_semantic_query_plan(
    prompt: str,
    field_pool: list[dict[str, Any]],
    model_candidates: list[dict[str, Any]],
    relationships: list[dict[str, Any]],
    relationship_recommendations: list[dict[str, Any]],
    *,
    selected_table_key: str = "",
    explicit_bindings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if explicit_bindings:
        selected_bindings = [dict(item) for item in explicit_bindings if item.get("tableKey") and item.get("field")]
        field_resolution = {
            "status": "resolved",
            "bindings": [
                {
                    "mention": str(item.get("field") or ""),
                    "status": "resolved",
                    "scoreGap": 1,
                    "selected": item,
                    "candidates": [item],
                }
                for item in selected_bindings
            ],
            "selected": selected_bindings,
            "unresolved": [],
        }
    else:
        field_resolution = resolve_field_bindings(
            prompt,
            field_pool,
            model_candidates,
            preferred_table_key=selected_table_key,
        )
    resolved_tables = list(dict.fromkeys(
        str(item.get("tableKey") or "") for item in field_resolution["selected"] if item.get("tableKey")
    ))
    required_tables = list(dict.fromkeys([selected_table_key, *resolved_tables]))
    required_tables = [item for item in required_tables if item]
    root_table = selected_table_key or (required_tables[0] if required_tables else "")
    targets: list[dict[str, Any]] = []
    for target_table in required_tables:
        if not root_table or target_table == root_table:
            continue
        paths = find_relationship_paths(relationships, root_table, target_table)
        recommendation_gaps = [
            item for item in relationship_recommendations
            if {str(item.get("leftTableKey") or ""), str(item.get("rightTableKey") or "")} == {root_table, target_table}
        ][:3]
        targets.append({
            "targetTable": target_table,
            "paths": paths,
            "selectedPath": paths[0] if paths else None,
            "recommendationGaps": recommendation_gaps,
        })

    path_missing = any(not item["paths"] for item in targets)
    path_unsafe = any(item["selectedPath"] and not item["selectedPath"]["safe"] for item in targets)
    max_executable_hops = 1
    path_unsupported = any(
        item["selectedPath"]
        and len(item["selectedPath"].get("hops") or []) > max_executable_hops
        for item in targets
    )
    auto_executable = (
        field_resolution["status"] == "resolved"
        and not path_missing
        and not path_unsafe
        and not path_unsupported
    )
    if field_resolution["status"] != "resolved":
        status = "needs-clarification"
    elif path_missing:
        status = "needs-relationship"
    elif path_unsafe:
        status = "needs-validation"
    elif path_unsupported:
        status = "needs-executor"
    else:
        status = "ready"
    return {
        "schema": PLAN_SCHEMA,
        "status": status,
        "autoExecutable": auto_executable,
        "fieldResolution": field_resolution,
        "joinPlan": {
            "rootTable": root_table,
            "requiredTables": required_tables,
            "targets": targets,
            "maxHops": 3,
            "maxExecutableHops": max_executable_hops,
        },
        "executionBoundary": "validated saved relationships; table actions and one-hop relationship actions only",
    }
