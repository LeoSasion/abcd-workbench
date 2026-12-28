"""Sibling sandbox templates. Only server-read definitions may enter the compiler."""
import hmac
import json
import time
from datetime import datetime

from bi_metadata import get_table_modules, list_semantics
from field_equivalence import kind_of, grain_of
from calculated_fields import (list_calculated_fields, upsert_expression_calculated_field, has_talent_map_table,
                               normalize_calculated_field_key, ensure_calculated_field_table, TALENT_NICKNAME_LOOKUP_FORMULA,
                               SIGNED_AMOUNT_FORMULA, SIGNED_AMOUNT_DIRECTION_FIELD, SIGNED_AMOUNT_SOURCE_FIELD)
from dashboard_schema import validate_rolling_filters
from equivalence_templates import bundle, validate_rules
from field_equivalence_actions import ReviewChanged, signed_review
from field_equivalence_store import EquivalenceStore, TABLE, digest
from formula_engine import ast_dependencies, ast_to_sql, parse_and_validate_formula, parse_formula
from product_hardening import record_dashboard_version, record_relationship_validation
from relationship_tools import (RELATIONSHIP_REFERENCE_TABLES, build_relationship_preview, load_relationships,
                                relationship_contract_error, relationship_validation_issues)
from sqlite_helpers import quote_identifier, table_columns, table_exists
from table_query_tools import detail_field_sources
from trade_reconciliation import LINK, settlement_hits, settlement_link
from workspace_database import duckdb_identifier_key
from workspace_schema import (
    CALCULATED_FIELD_TABLE,
    DASHBOARD_CONFIG_TABLE,
    DASHBOARD_WIDGET_TABLE,
    RELATION_TABLE,
    TABLE_VIEW_TABLE,
    TALENT_MAP_TABLE,
)


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def assets(db):
    tables = {}
    for item in get_table_modules(db):
        table = item["tableKey"]
        tables[table] = {**item, "columns": [c for c in table_columns(db, table) if c != "id"]}
    views = [dict(r) for r in db.execute(
        f'SELECT "视图键","视图名称","数据表键","配置JSON","标签名","排序" FROM "{TABLE_VIEW_TABLE}" ORDER BY "id"')]
    boards = [dict(r) for r in db.execute(
        f'SELECT "配置键","配置JSON" FROM "{DASHBOARD_CONFIG_TABLE}" ORDER BY "id"')]
    widgets = [dict(r) for r in db.execute(
        f'SELECT "仪表盘键","标题","模块键","图表类型","数据源键","配置JSON","排序","启用" FROM "{DASHBOARD_WIDGET_TABLE}" ORDER BY "id"')]
    relations = load_relationships(db)
    references = {r["rightTableKey"] for r in relations} & RELATIONSHIP_REFERENCE_TABLES
    return dict(tables=tables, views=views, boards=boards, widgets=widgets,
                referenceColumns={key: table_columns(db, key) for key in references},
                formulas=list_calculated_fields(db, enabled_only=False), relations=relations)


def revisions(db):
    return EquivalenceStore(db).get("business", "head", 0) if table_exists(db, TABLE) else 0


def read_source(db, version):
    if not version:
        return assets(db)
    if version < 1 or version > revisions(db):
        raise ValueError("经验包版本不存在")
    store = EquivalenceStore(db)
    record = store.get("experience", str(version))
    if not record or digest(record["model"]) != record["digest"]:
        raise ValueError("经验版本不可用，请重新发布")
    return record["model"]


def match_tables(source, target):
    # Refuse ties and many-to-one guesses. Labels break ties only on compatible structures.
    mapping, report = {}, []
    for key, src in source.items():
        cols = set(src["columns"])
        ranks = []
        for table, dest in target.items():
            shared = len(cols.intersection(dest["columns"]))
            fraction = 2*shared / max(1, len(cols) + len(dest["columns"]))
            if fraction >= .8 and shared:
                ranks.append((fraction, dest["name"] == src["name"], shared, table))
        ranks.sort(reverse=True)
        entry = dict(source=src["name"], columns=len(cols), target="", shared=0, reason="未找到对应表")
        if ranks:
            _, _, shared, table = ranks[0]
            if len(ranks) > 1 and ranks[0][:2] == ranks[1][:2]:
                entry.update(reason="有多个相似来源，请先区分表名")
            else:
                mapping[key] = table
                entry.update(target=target[table]["name"], shared=shared, reason="",
                             missing=sorted(cols.difference(target[table]["columns"])))
        report.append(entry)
    for key, dest in list(mapping.items()):
        if list(mapping.values()).count(dest) > 1:
            for duplicate in [k for k, v in mapping.items() if v == dest]:
                report[list(source).index(duplicate)].update(target="", reason="多张来源表指向同一目标")
                del mapping[duplicate]
    return mapping, report


def checked_relation(db, r, left, right):
    args = dict(join_type=r["joinType"], relation_filters=r["relationFilters"], pre_aggregation=r["preAggregation"])
    error = relationship_contract_error(db, left, right, r["fieldMappings"], talent_sync=r.get("talentSync"), **args)
    if error:
        raise ValueError(error)
    m = build_relationship_preview(db, left, right, r["fieldMappings"], sample_limit=1, **args)["metrics"]
    issues = relationship_validation_issues(m)
    return m, "；".join(issues)


def key_for(kind, *parts):
    return f"tpl_{kind}_{digest(parts)[:20]}"


def has_fields(fields, names):
    missing = {value for value in names if value and value not in fields}
    if missing:
        raise ValueError("缺少字段 " + "、".join(sorted(missing)))


def builtin_dependencies(field):
    deps = field.get("dependencies") or {}
    if field["formulaType"] == SIGNED_AMOUNT_FORMULA:
        return dict(directionField=deps.get("directionField") or SIGNED_AMOUNT_DIRECTION_FIELD,
                    amountField=deps.get("amountField") or SIGNED_AMOUNT_SOURCE_FIELD)
    if field["formulaType"] == TALENT_NICKNAME_LOOKUP_FORMULA:
        return dict(talentIdField=deps.get("talentIdField") or "达人ID")
    return {}


def detail_sources(model):
    # Match the detail query's actual field ownership, including join type and sort order.
    calculated = {}
    for field in model["formulas"]:
        if field["enabled"]:
            calculated.setdefault(field["tableKey"], []).append(field["name"])
    return detail_field_sources({
        "tableColumns": {k: t["columns"] for k, t in model["tables"].items()} | model.get("referenceColumns", {}),
        "calculatedFields": calculated, "config": {"relationships": model["relations"]},
    })


def check_formula(text, fields, mode):
    ast = parse_and_validate_formula(text, mode=mode, available_fields=fields)
    # Function arity is enforced by the compiler, after dependency resolution.
    ast_to_sql(ast, mode=mode, resolve_field=quote_identifier)


def ordered_formulas(formulas):
    # Editing retains the original id. A field can now depend on a later row.
    # Published recipes omit the AST, so derive ordering from the same text we validate.
    pending = []
    for field in formulas:
        table = field["tableKey"]
        deps = set()
        if field["enabled"] and field["formulaType"] == "expression":
            try:
                deps = {(table, name) for name in ast_dependencies(parse_formula(field["formulaText"]))}
            except ValueError:
                pass  # Let the normal validator report the invalid expression.
        pending.append(((table, field["name"]), deps, field))
    remaining = {key for key, _, _ in pending}
    while pending:
        deferred = []
        for key, deps, field in pending:
            if deps & remaining:
                deferred.append((key, deps, field))
            else:
                remaining.discard(key)
                yield field
        if len(deferred) == len(pending):
            # Cycles and their dependants still need individual rejection entries.
            yield from (field for _, _, field in deferred)
            break
        pending = deferred


def view_dependencies(cfg):
    # Older views store filters by field name, newer ones store a list of rules.
    filters = cfg.get("filters") or []
    if isinstance(filters, dict):
        fields = list(filters)
    elif isinstance(filters, list) and all(isinstance(rule, dict) for rule in filters):
        fields = [rule.get("field") for rule in filters]
    else:
        raise ValueError("视图筛选格式无法识别")
    group = cfg.get("group") or {}
    if not isinstance(group, dict):
        raise ValueError("视图分组格式无法识别")
    fields.append(group.get("key") or group.get("field"))
    return fields


def compile_board(board, source, mapping, available, target, ids):
    settings = json.loads(board["配置JSON"])
    name = settings.get("name") or board["配置键"]
    key = ids("board", board["配置键"])
    if any(item["配置键"] == key or json.loads(item["配置JSON"]).get("name") == name for item in target["boards"]):
        raise ValueError("目标已有同名或同来源看板")
    widget_ids = {w["模块键"]: ids("widget", w["模块键"]) for w in source["widgets"] if w["仪表盘键"] == board["配置键"]}
    if set(widget_ids.values()).intersection(w["模块键"] for w in target["widgets"]):
        raise ValueError("目标已有同来源组件")
    for rule in settings.get("filters", []):
        field = rule.get("field")
        ref = mapping.get(rule.get("sourceTableKey"))
        if not ref:
            raise ValueError("全局筛选来源不可用")
        has_fields(available[ref], [field])
        rule["sourceTableKey"] = ref
        if rule.get("sourceWidgetId"):
            if rule["sourceWidgetId"] not in widget_ids:
                raise ValueError("全局筛选来源组件不可用")
            rule["sourceWidgetId"] = widget_ids[rule["sourceWidgetId"]]
        if "targetWidgetIds" in rule:
            targets = rule["targetWidgetIds"]
            if not isinstance(targets, list) or any(w not in widget_ids for w in targets):
                raise ValueError("全局筛选目标组件不可用")
            rule["targetWidgetIds"] = [widget_ids[w] for w in targets]
    widgets = []
    for w in source["widgets"]:
        if w["仪表盘键"] != board["配置键"]:
            continue
        cfg = json.loads(w["配置JSON"])
        if str(cfg.get("schemaVersion")) != "1":
            raise ValueError("组件版本不支持，请先在来源看板重新保存")
        table = mapping.get(w["数据源键"])
        if w["图表类型"] == "text":
            table = ""
        else:
            if not table:
                raise ValueError("组件缺少对应表")
            if (cfg.get("dataMode", "table") != "table" or cfg.get("metricKey") or cfg.get("viewKey")
                    or cfg.get("relationship") or cfg.get("analysisDefinition") or cfg.get("pivot")):
                raise ValueError("含需重新绑定的跨表、视图或分析定义")
            fields = available[table]
            has_fields(fields, [cfg.get(n) for n in ("dimension", "secondaryDimension", "measure", "secondaryMeasure")]
                       + [rule.get("field") for rule in cfg.get("filters", [])])
            if cfg.get("metricFormulaText"):
                check_formula(cfg["metricFormulaText"], fields, "aggregate")
        wid = widget_ids[w["模块键"]]
        for prop in ("analysisReceipt", "analysisReceiptKey", "analysisSemanticKey", "analysisDefinitionDigest",
                     "metricFormulaDraftPrompt", "domainEnhancementSource"):
            cfg.pop(prop, None)
        if cfg.get("layout"):
            cfg["layout"]["i"] = wid
        widgets.append([key, wid, w["标题"], w["图表类型"], table, encode(cfg), w["启用"], w["排序"]])
    if not widgets:
        raise ValueError("空看板")
    return (key, settings, widgets)

def reproduction(source, report, *, experience=False):
    """Describe only the already validated plan. Existing names do not prove equality."""
    matches, entries = report["matches"], report["entries"]
    tables = [m for m in matches if m["target"]]
    missing = [m["source"] for m in matches if not m["target"]]
    columns = sum(len(m.get("missing", [])) for m in tables)
    rows = []
    for label, key in (("计算字段", "formulas"), ("关系", "relations"), ("视图", "views"), ("看板", "boards")):
        if experience and key in ("views", "boards"):
            continue
        items = [x for x in entries if x["kind"] == label]
        originals = [x for x in items if not x.get("alternative")]
        rows.append(dict(kind=label, total=len(source[key]),
                         complete=sum(not x["reason"] and not x.get("partial") for x in originals),
                         partial=sum(not x["reason"] and bool(x.get("partial")) for x in originals),
                         kept=sum(bool(x.get("kept")) for x in originals),
                         skipped=sum(bool(x["reason"]) and not x.get("kept") for x in originals),
                         alternatives=sum(not x["reason"] and bool(x.get("alternative")) for x in items)))
    return dict(
        scope="experience" if experience else "current",
        tables=len(matches), matched=len(tables), missing=missing, missingColumns=columns,
        rows=rows, components=None if experience else len(source["widgets"]),
        uncheckedFilters=sum(x.get("checkFilters", 0) for x in entries),
    )


def plan(db, source, intent, *, target=None):
    target = assets(db) if target is None else target
    publish = intent["mode"] == "publish"
    mapping, matches = match_tables(source["tables"], target["tables"])
    if publish:
        mapping = {k: k for k in target["tables"]}
    origin = intent["source"]
    def ids(kind, value):
        return key_for(kind, origin, intent.get("version", 0), value)

    entries = []
    def note(kind, name, reason="", detail="", **extra):
        entries.append(dict(kind=kind, name=name, reason=reason, detail=detail, **extra))

    formulas, relations, views, boards = [], [], [], []
    raw = {key: set(t["columns"]) for key, t in target["tables"].items()}
    # Only matching raw columns can stand in for a source column. An unrelated
    # target formula with the same name must not satisfy a missing dependency.
    available = {key: raw[key].intersection(source["tables"][src]["columns"]) for src, key in mapping.items()}
    occupied = {(f["tableKey"], f["name"]): f for f in target["formulas"]}
    field_keys = {f["fieldKey"] for f in target["formulas"]}
    projected = detail_sources(target) if not publish else {}
    claimed = {key: {duckdb_identifier_key(c) for c in ("id", *fields, *projected.get(key, {}))}
               for key, fields in raw.items()}
    for key, name in occupied:
        if key in claimed and not publish:
            claimed[key].add(duckdb_identifier_key(name))
    talent_ready = (not publish and has_talent_map_table(db)
                    and db.execute(f'SELECT 1 FROM "{TALENT_MAP_TABLE}" LIMIT 1').fetchone() is not None)
    for f in ordered_formulas(source["formulas"]):
        key = mapping.get(f["tableKey"])
        name = f["name"]
        lookup = f["formulaType"] == TALENT_NICKNAME_LOOKUP_FORMULA and talent_ready
        if not key or not f["enabled"] or not (lookup or f["formulaType"] in ("expression", SIGNED_AMOUNT_FORMULA)):
            note("计算字段", name, "依赖未提供的映射表、来源或停用公式")
            continue
        old = occupied.get((key, name)) if not publish else None
        deps = builtin_dependencies(f)
        field_key = normalize_calculated_field_key(key, name, "" if deps else f["formulaText"].strip())
        if not publish and not old and field_key in field_keys:
            note("计算字段", name, "字段键已被占用，保留目标定义", kept=True)
            continue
        try:
            if not old and duckdb_identifier_key(name) in claimed[key]:
                raise ValueError("与原始列、计算字段或关联补入字段同名")
            if deps:
                has_fields(raw[key], deps.values())
            else:
                check_formula(f["formulaText"], available[key], "row")
        except ValueError as exc:
            note("计算字段", name, str(exc), kept=bool(old))
            continue
        if old:
            if (old["enabled"] and old["formulaType"] == f["formulaType"] and old["formulaText"] == f["formulaText"]
                    and old["valueType"] == f.get("valueType", "text" if lookup else "number")
                    and builtin_dependencies(old) == deps):
                available[key].add(name)
            note("计算字段", name, "已有同名字段，保留目标定义", kept=True)
            continue
        formulas.append({**f, "tableKey": key, "fieldKey": field_key})
        field_keys.add(field_key)
        claimed[key].add(duckdb_identifier_key(name))
        available[key].add(name)
        note("计算字段", name, detail=target["tables"][key]["name"] + " · " + f["formulaText"])

    detail = {key: set(fields) for key, fields in available.items()}
    source_projection = detail_sources(source)
    for rel in source["relations"]:
        left, right = mapping.get(rel["leftTableKey"]), mapping.get(rel["rightTableKey"])
        name = rel["name"]
        if talent_ready and left and rel["rightTableKey"] == TALENT_MAP_TABLE and rel.get("talentSync"):
            right = TALENT_MAP_TABLE
        if not left or not right or not rel["enabled"] or (rel.get("talentSync") and right != TALENT_MAP_TABLE):
            note("关系", name, "缺少对应表、系统引用或关系停用")
            continue
        if publish and (rel.get("validation") or {}).get("status") != "validated":
            note("关系", name, "只发布已验证的关系")
            continue
        rule = {**rel, "leftTableKey": left, "rightTableKey": right, "relationKey": ids("rel", rel["relationKey"])}
        if not publish and any(x["name"] == name or x["relationKey"] == rule["relationKey"]
                               for x in target["relations"] + relations):
            note("关系", name, "目标已有同名或同来源关系", kept=True)
            continue
        try:
            metrics, reason = checked_relation(db, rule, left, right)
        except ValueError as exc:
            note("关系", name, str(exc))
            continue
        # Even an output shadowed in the source may become visible in the target
        # when its original owner was skipped, or take over an existing view.
        aggregation = rel.get("preAggregation") or {}
        outputs = []
        if rel["joinType"] in ("left", "lookup") and aggregation.get("enabled", True):
            outputs = [m["outputField"].strip() for m in aggregation.get("measures", [])]
        if not publish and any(duckdb_identifier_key(field) in claimed[left] for field in outputs):
            note("关系", name, "关联补入字段与目标现有字段同名，请先调整视图字段名")
            continue
        match = " ＋ ".join(f'{p["leftField"]} = {p["rightField"]}' for p in rule["fieldMappings"])
        note("关系", name, reason, match, rows=metrics["leftRows"], hits=metrics["matchedLeftRows"],
             joined=metrics["joinedRows"])
        if reason:
            if (not intent.get("repairSettlement") or publish or intent.get("version")
                    or rule["fieldMappings"] != [dict(leftField="商品ID", rightField="商品ID")]
                    or rule["relationFilters"] or rule["preAggregation"] or rule["joinType"] != "left"
                    or metrics["joinedRows"] <= metrics["leftRows"]
                    or not all(a in raw[left] and b in raw[right] for a,b in LINK[1:])):
                continue
            name = "资金 → 售后 · 交易核验"
            fields = [dict(leftField=a, rightField=b) for a,b in settlement_link(raw[left], raw[right])]
            if not fields:
                note("关系", name, "店铺编号或平台字段不足以建立唯一关系", alternative=True)
                continue
            if any(x["name"] == name or (x["leftTableKey"] == left and x["rightTableKey"] == right
                   and x["fieldMappings"] == fields) for x in target["relations"] + relations):
                note("关系", name, "目标已存在核验关系或同名关系", alternative=True, kept=True)
                continue
            rule = {**rule, "name": name, "fieldMappings": fields}
            metrics, reason = checked_relation(db, rule, left, right)
            if not reason and (not metrics["matchedLeftRows"] or metrics["rightDuplicateKeyGroups"]
                    or metrics["joinedRows"] != metrics["leftRows"]
                    or metrics["matchedLeftRows"] != settlement_hits(db, left, right)):
                reason = "没有安全命中，或存在重复售后单及无效交易键"
            note("关系", name, reason, "、".join(p["leftField"] for p in fields) + " 一致。多笔流水对应同一售后，退款须按单核算。",
                 rows=metrics["leftRows"], hits=metrics["matchedLeftRows"], joined=metrics["joinedRows"], partial=True, alternative=True)
            if reason:
                continue
        rule["metrics"] = metrics
        relations.append(rule)
        owners = source_projection.get(rel["leftTableKey"], {})
        detail[left].update(field for field in outputs if owners.get(field) == rel["relationKey"])
        claimed[left].update(duckdb_identifier_key(field) for field in outputs)

    if not publish:
        for v in source["views"]:
            key, name = mapping.get(v["数据表键"]), v["视图名称"]
            cfg = json.loads(v["配置JSON"])
            vid = ids("view", v["视图键"])
            if (not key or cfg.get("analysisType") == "pivot" or cfg.get("pivot")
                    or not isinstance(cfg.get("columns"), list)):
                note("视图", name, "缺少来源表或需要单独绑定透视配置")
                continue
            if any(x["视图键"] == vid or (x["数据表键"] == key and x["视图名称"] == name) for x in target["views"]):
                note("视图", name, "已有同名或同来源视图", kept=True)
                continue
            fields = detail[key]
            try:
                has_fields(fields, view_dependencies(cfg))
            except ValueError as exc:
                note("视图", name, str(exc))
                continue
            missing = [x for x in cfg["columns"] if x not in fields]
            cfg["columns"] = [x for x in cfg["columns"] if x in fields]
            if not cfg["columns"]:
                note("视图", name, "没有可用列")
                continue
            notices = ["未带入 " + "、".join(missing)] if missing else []
            sort = cfg.get("sort") or {}
            if (sort.get("field") or sort.get("key")) not in fields | {"", None}:
                cfg["sort"] = {}
                notices.append("原排序字段缺失")
            search = [cfg.pop(prop, None) for prop in ("search", "searchTerms", "searchColumns")]
            if any(search):
                notices.append("清除旧搜索条件")
            views.append([vid, target["tables"][key]["moduleKey"], name, v["标签名"], key, encode(cfg), v["排序"]])
            note("视图", name, detail=" · ".join(notices) or f'{len(cfg["columns"])} 列', partial=bool(notices))
        pending_dates = {(f["tableKey"], f["name"]) for f in formulas if f.get("valueType") == "date"}
        for b in source["boards"]:
            name = json.loads(b["配置JSON"]).get("name") or b["配置键"]
            try:
                board = compile_board(b, source, mapping, available, target, ids)
                # Newly planned date fields become visible to the database
                # validator only after installation, when all rules are rechecked.
                validate_rolling_filters(db, [r for r in board[1].get("filters", [])
                                              if (r.get("sourceTableKey"), r.get("field")) not in pending_dates])
            except ValueError as exc:
                note("看板", name, str(exc), kept=str(exc) == "目标已有同名或同来源看板")
                continue
            boards.append(board)
            filters = sorted({r["field"] for option in [board[1], *(json.loads(w[5]) for w in board[2])]
                              for r in option.get("filters", []) if r.get("field")})
            note("看板", name, checkFilters=len(filters),
                 detail=f"{len(board[2])} 个组件" + (" · 请核实筛选 " + "、".join(filters) if filters else ""))
    report = dict(matches=matches, entries=entries, counts=dict(formulas=len(formulas), relations=len(relations),
                  views=len(views), boards=len(boards), widgets=sum(len(b[2]) for b in boards)))
    if publish:
        return experience(db, target, formulas, relations, report)
    report["coverage"] = reproduction(source, report, experience=bool(intent.get("version")))
    return report, (formulas, relations, views, boards)


def experience(db, target, formulas, relations, report):
    # Private recipes use local role slots. Only the alias bundle is portable.
    used = {f["tableKey"] for f in formulas} | {r[k] for r in relations for k in ("leftTableKey", "rightTableKey")}
    roles = {t: f"role_{i}" for i, t in enumerate(target["tables"]) if t in used}
    tables = {v: {k: target["tables"][t][k] for k in ("name", "columns")} for t, v in roles.items()}
    model = dict(tables=tables, views=[], widgets=[], boards=[], formulas=[], relations=[])
    for f in formulas:
        model["formulas"].append(dict(tableKey=roles[f["tableKey"]], **{k: f[k] for k in
            ("formulaType", "formulaText", "name", "label", "format", "valueType", "enabled")}))
        if f["formulaType"] == SIGNED_AMOUNT_FORMULA:
            model["formulas"][-1]["dependencies"] = builtin_dependencies(f)
    rules = []
    kinds = {(roles[t], x["field"]): kind_of(x["field"], "", x["role"])
             for t in roles for x in list_semantics(db, t)}
    for r in relations:
        left, right = (roles[r[k]] for k in ("leftTableKey", "rightTableKey"))
        model["relations"].append(dict(leftTableKey=left, rightTableKey=right,
            relationKey=f"rule_{len(model['relations'])}", **{k: r[k] for k in
                ("name", "fieldMappings", "relationFilters", "preAggregation", "joinType", "enabled", "sort")}))
        for pair in r["fieldMappings"]:
            aliases = [pair["leftField"], pair["rightField"]]
            types = {kinds.get((role, name), kind_of(name, "", None)) for role, name in zip((left, right), aliases)}
            if len(types) != 1:
                continue
            rule = dict(platform="工作区", meaning=aliases[0], grain=grain_of(aliases[0]) or "匹配条件", kind=types.pop(),
                        roles=[tables[left]["name"], tables[right]["name"]], aliases=aliases)
            try:
                validate_rules([rule])
            except ValueError:
                continue
            if rule not in rules:
                rules.append(rule)
    head = revisions(db)
    store = EquivalenceStore(db)
    if head and store.get("experience", str(head))["digest"] == digest(model):
        raise ReviewChanged("与最新经验版本一致，无需重复发布")
    report.update(version=head + 1, aliases=len(rules))
    return report, dict(model=model, rules=rules, digest=digest(model))

def review(db, source, intent, actor, *, token=None, request_key=""):
    store = EquivalenceStore(db)
    head = revisions(db)
    state = assets(db)
    imports = db.execute('SELECT COUNT(*), MAX("id") FROM "导入任务日志"').fetchone() if table_exists(db, "导入任务日志") else (0, None)
    aliases = store.get("pack", "revision", 0) if table_exists(db, TABLE) else 0
    # Match counts and eligible assets can change without a new import log
    # entry, e.g. when a separate action updates the talent dictionary.
    report, compiled = plan(db, source, intent, target=state)
    if intent["mode"] == "publish":
        prior = store.get("pack", str(aliases), []) if aliases else []
        merged = validate_rules(prior + compiled["rules"])
        report["aliasRevision"] = aliases + int(merged != prior)
    stamp = digest([store.scope, source, intent, head, aliases, state, list(imports), report, compiled])
    if token is not None:
        expiry, _, sig = str(token).partition(".")
        if not (expiry.isascii() and expiry.isdigit() and len(expiry) <= 12 and int(expiry) >= time.time()
                and hmac.compare_digest(sig.encode(), signed_review(stamp, actor, int(expiry)).encode())):
            raise ReviewChanged("来源、目标或确认状态已变化，请重新预演")
    if token is None:
        expires = int(time.time()) + 600
        return {**report, "token": f"{expires}.{signed_review(stamp, actor, expires)}"}
    if not any(report["counts"].values()):
        raise ReviewChanged("没有可应用的定义")
    now = datetime.now().isoformat(timespec="seconds")
    if intent["mode"] == "publish":
        store.ensure()
        version = report["version"]
        store.put("experience", str(version), {**compiled, "publishedAt": now})
        store.put("business", "head", version)
        if merged != prior:
            rev = str(aliases + 1)
            store.put("packSnapshot", rev, bundle(merged, aliases + 1))
            store.put("pack", rev, merged)
            store.put("pack", "revision", aliases + 1)
            store.put("scan", "dirty", True)
    else:
        install(db, compiled, now, actor[0], request_key)
    return report


def install_builtin(db, f, now):
    dependencies = builtin_dependencies(f)
    if f["formulaType"] == TALENT_NICKNAME_LOOKUP_FORMULA:
        dependencies.update(lookupTable=TALENT_MAP_TABLE, lookupIdField="达人ID", lookupNicknameField="达人昵称")
    ast = dict(type="builtin", name=f["formulaType"], dependencies=dependencies)
    ensure_calculated_field_table(db)
    db.execute(f'''INSERT INTO "{CALCULATED_FIELD_TABLE}" ("字段键","数据表键","字段名","显示名","公式类型","公式文本",
        "公式ASTJSON","值类型","依赖字段JSON","格式JSON","启用","创建时间","更新时间")
        VALUES (?,?,?,?,?,?,?,?,?,?,1,?,?)''',
        (f["fieldKey"], f["tableKey"], f["name"], f["label"], f["formulaType"], f["formulaText"], encode(ast),
         "text" if f["formulaType"] == TALENT_NICKNAME_LOOKUP_FORMULA else "number",
         encode(dependencies), encode(f["format"]), now, now))


def install(db, compiled, now, actor, request):
    formulas, relations, views, boards = compiled
    # An ordinary editor can rename a formula without changing its key. Never
    # pass an occupied key to the editor's upsert when installing a template.
    if formulas:
        keys = {f["fieldKey"] for f in list_calculated_fields(db, enabled_only=False)}
        for f in formulas:
            if f["fieldKey"] in keys:
                raise ReviewChanged("目标已有相同字段键，请重新预演")
            keys.add(f["fieldKey"])
    for f in formulas:
        if f["formulaType"] in (TALENT_NICKNAME_LOOKUP_FORMULA, SIGNED_AMOUNT_FORMULA):
            install_builtin(db, f, now)
            continue
        upsert_expression_calculated_field(db, f["tableKey"], field_key=f["fieldKey"], name=f["name"], label=f["label"],
            formula_text=f["formulaText"], value_type=f["valueType"], fmt=f["format"])
    for r in relations:
        validation = dict(status="validated", validatedAt=now, metrics=r["metrics"])
        scope = dict(relationFilters=r["relationFilters"], preAggregation=r["preAggregation"], validation=validation)
        if r.get("talentSync"):
            scope["talentSync"] = r["talentSync"]
        db.execute(f'''INSERT INTO "{RELATION_TABLE}" ("关系键","关系名称","左数据表键","右数据表键","字段映射JSON",
            "关系作用域JSON","连接类型","启用","排序","创建时间","更新时间") VALUES (?,?,?,?,?,?,?,1,?,?,?)''',
            (r["relationKey"], r["name"], r["leftTableKey"], r["rightTableKey"], encode(r["fieldMappings"]),
             encode(scope), r["joinType"], r["sort"], now, now))
        record_relationship_validation(db, r["relationKey"], validation, trigger="template")
    for view in views:
        db.execute(f'''INSERT INTO "{TABLE_VIEW_TABLE}" ("视图键","模块键","视图名称","标签名","数据表键",
            "配置JSON","排序","创建来源","Agent可管理","创建时间","更新时间") VALUES (?,?,?,?,?,?,?,'manual',0,?,?)''', [*view, now, now])
    for key, settings, widgets in boards:
        validate_rolling_filters(db, settings.get("filters", []))
        db.execute(f'INSERT INTO "{DASHBOARD_CONFIG_TABLE}" ("配置键","配置JSON","创建时间","更新时间") VALUES (?,?,?,?)',
                   (key, encode(settings), now, now))
        db.executemany(f'''INSERT INTO "{DASHBOARD_WIDGET_TABLE}" ("仪表盘键","模块键","标题","图表类型","数据源键",
            "配置JSON","启用","排序","创建时间","更新时间") VALUES (?,?,?,?,?,?,?,?,?,?)''',
            [[*w, now, now] for w in widgets])
        record_dashboard_version(db, key, actor=actor, action_log_key=request, summary="套用业务模板")
