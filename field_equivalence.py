"""Discover symmetric field matches and checkpoint each bounded sample batch."""
import math
import re
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import combinations

from bi_metadata import (
    MIN_MATCH_DISTINCT, MIN_STRONG_COVERAGE, field_value_overlap, get_table_modules, list_semantics, load_field_config_map,
)
from field_equivalence_store import EquivalenceStore, digest, field_pair_key
from sqlite_helpers import STRIP_CHARACTERS, quote_identifier
from workspace_database import database_table_info

BATCH = 32768
BATCH_COLUMNS = 8
SAMPLE = 1024
ALGORITHM = 1
SCORING_VERSION = 3


def normalized(name):
    name = re.sub(r"[\W_]+", "", name.casefold())
    return re.sub(r"(编号|编码|号码|号|id)$", "编号", name)


def identity(field):
    return field["tableKey"], field["field"]


def pair_key(left, right):
    return field_pair_key(*identity(left), *identity(right))


def kind_of(name, declared, role):
    if role == "identifier" or re.search(r"(id|编号|编码|号码|单号|订单号)$", name, re.I):
        return "标识"
    if role == "time" or re.search(r"date|time|日期|时间", declared, re.I) or name.endswith(("日期", "时间")):
        return "时间"
    if role == "measure" or re.search(r"number|int|float|double|decimal|numeric|数值", declared, re.I):
        return "数值"
    return "文本"


def grain_of(name):
    for hints, grain in [(("子单", "子订单"), "子订单"), (("主单", "主订单"), "主订单"),
                         (("sku", "规格"), "SKU"), (("商品", "产品"), "商品"), (("订单",), "订单"),
                         (("达人", "主播"), "达人"), (("店铺", "店家"), "店铺")]:
        if any(hint in name.casefold() for hint in hints):
            return grain
    return ""


def catalog(connection, store):
    sources = store.records("source")
    tables = []
    for module in get_table_modules(connection):
        table = module["tableKey"]
        if table == "达人映射":
            continue
        columns = database_table_info(connection, table)
        cursor = next((c.name for c in columns if c.name == "id" and "INT" in c.data_type.upper()), "rowid")
        roles = {item["field"]: item["role"] for item in list_semantics(connection, table)}
        configs = load_field_config_map(connection, table)
        source = sources.get(table, {})
        fields = []
        for column in columns:
            name = column.name
            if name == "id":
                continue
            config = configs.get(name, {})
            kind = kind_of(name, f'{column.data_type} {config.get("type", "")}', roles.get(name))
            label = config.get("label") or name
            epoch = digest([ALGORITHM, source.get("epoch", ""), column.data_type, config.get("type"), roles.get(name), kind, label, cursor])
            fields.append({"tableKey": table, "table": module["name"], "field": name, "label": label,
                           "kind": kind, "grain": grain_of(name), "cursor": cursor, "epoch": epoch,
                           "version": source.get("version", ""), "sampleKey": digest([table, name])})
        tables.append(fields)
    return tables


@lru_cache(maxsize=8192)
def name_similarity(a, b):
    left, right = normalized(a), normalized(b)
    if not left or not right:
        return 0
    if left == right:
        return 1
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def field_definition(left, right):
    return digest([left["epoch"], right["epoch"]])


def candidate(left, right, sim):
    x, y = sorted((left, right), key=identity)
    definition = field_definition(x, y)
    revision = digest([SCORING_VERSION, definition, sim, x["version"], y["version"]])
    return {"key": pair_key(x, y), "left": x, "right": y, "similarity": sim,
            "revision": revision, "definition": definition}


def commit_plan(store, pairs):
    valid = {p["key"]: p["revision"] for p in pairs}
    for key, result in store.records("result").items():
        if valid.get(key) == result["revision"]:
            continue
        if key in valid:
            store.put("previous", key, {k: result.get(k) for k in ("definition", "confidence", "review")})
        store.remove("result", key)
    # Older plans counted alias similarity as a field definition. Use the old
    # epochs only for matching evidence, including rows invalidated before this scan.
    previous = store.records("previous")
    if previous:
        for old in store.get("scan", "plan", []):
            prior = previous.get(old["key"])
            if prior and prior.get("definition") == old["definition"]:
                definition = field_definition(old["left"], old["right"])
                if definition != old["definition"]:
                    store.put("previous", old["key"], {**prior, "definition": definition})
    store.put("scan", "plan", pairs)


def refresh_catalog(connection, store):
    tables = [fields for fields in catalog(connection, store) if fields]
    manual = sorted(store.keys("decision") | store.keys("binding"))
    head = store.get("pack", "revision", 0)
    layout = digest([[[[f["tableKey"], f["field"], f["label"]] for f in group] for group in tables], manual, head])
    # Re-score existing samples after a scoring change without rescanning the raw tables.
    content = digest([SCORING_VERSION, tables])
    if content != store.get("scan", "content") or layout != store.get("scan", "layout"):
        store.put("scan", "tables", tables)
        store.put("scan", "content", content)
        if layout != store.get("scan", "layout"):
            store.put("scan", "layout", layout)
            store.put("scan", "discovery", [0, 0])
            for key in store.keys("discoveryPart"):
                store.remove("discoveryPart", key)
        else:
            fields = {identity(f): f for group in tables for f in group}
            plan = store.get("scan", "plan", [])
            commit_plan(store, [candidate(fields[identity(p["left"])], fields[identity(p["right"])], p["similarity"])
                                for p in plan if identity(p["left"]) in fields and identity(p["right"]) in fields])
        active = {f["sampleKey"] for group in tables for f in group}
        for key in store.keys("sample") - active:
            store.remove("sample", key)
    if store.get("scan", "dirty", True):
        store.put("scan", "dirty", False)


def discover_batch(store, position):
    tables = store.get("scan", "tables", [])
    table_pairs = list(combinations(tables, 2))
    table_index, offset = position
    forced = store.keys("decision") | store.keys("binding")
    head = store.get("pack", "revision", 0)
    aliases = {tuple(sorted(rule["aliases"])) for rule in store.get("pack", str(head), [])}
    remaining = 1024
    matches = []
    while remaining and table_index < len(table_pairs):
        left, right = table_pairs[table_index]
        stop = min(offset + remaining, len(left) * len(right))
        for i in range(offset, stop):
            a, b = left[i // len(right)], right[i % len(right)]
            sim = max(name_similarity(a["field"], b["field"]), name_similarity(a["label"], b["label"]))
            if tuple(sorted((a["field"], b["field"]))) in aliases:
                sim = 1
            if sim >= .58 or (forced and pair_key(a, b) in forced):
                matches.append(candidate(a, b, sim))
        remaining -= stop - offset
        offset = stop
        if offset == len(left) * len(right):
            table_index, offset = table_index + 1, 0
    if matches:
        store.put("discoveryPart", str(position), matches)
    if table_index < len(table_pairs):
        store.put("scan", "discovery", [table_index, offset])
        return False
    # Resolve against the latest catalogue: an append can arrive between discovery batches.
    fields = {identity(f): f for group in tables for f in group}
    parts = store.records("discoveryPart")
    pairs = [candidate(fields[identity(p["left"])], fields[identity(p["right"])], p["similarity"])
             for group in parts.values() for p in group]
    commit_plan(store, pairs)
    store.remove("scan", "discovery")
    for key in parts:
        store.remove("discoveryPart", key)
    return True


def sample_batch(connection, store, fields, samples):
    """One ordered read, bounded by both rows and columns. Persist only bottom hashes."""
    first = fields[0]
    table, cursor = map(quote_identifier, (first["tableKey"], first["cursor"]))
    last = samples[first["sampleKey"]]["last"]
    where = "" if last is None else f"WHERE {cursor} > ?"
    args = () if last is None else (last,)
    selected = [f"{cursor} AS pos"]
    aggregated = ["COUNT(*)", "MAX(pos)"]
    for i, field in enumerate(fields):
        col = quote_identifier(field["field"])
        selected.append(f"NULLIF(TRIM(CAST({col} AS VARCHAR), ?), '') AS v{i}")
        aggregated.extend([f"COUNT(v{i})", f"MIN(DISTINCT LEFT(SHA256(v{i}), 32), {SAMPLE + 1})"])
    row = connection.execute(
        f"SELECT {', '.join(aggregated)} FROM (SELECT {', '.join(selected)} FROM {table} "
        f"{where} ORDER BY {cursor} LIMIT ?) AS chunk",
        (*([STRIP_CHARACTERS] * len(fields)), *args, BATCH),
    ).fetchone()
    for i, field in enumerate(fields):
        key = field["sampleKey"]
        sample = samples[key]
        hashes = set(sample["hashes"])
        hashes.update(row[3 + 2*i] or ())
        sample.update(hashes=sorted(hashes)[:SAMPLE], truncated=sample["truncated"] or len(hashes) > SAMPLE,
                      last=row[1] if row[0] else last, rows=sample["rows"] + row[0],
                      nonempty=sample["nonempty"] + row[2 + 2*i], batches=sample["batches"] + 1,
                      complete=row[0] < BATCH, version=field["version"])
        store.put("sample", key, sample)
    sample = samples[first["sampleKey"]]
    store.put("scan", "checkpoint", {"table": first["table"], "field": first["field"],
              "batches": sample["batches"], "rows": sample["rows"], "columns": len(fields)})


def score_pair(pair, a, b):
    # The same hash threshold makes the two retained distinct-value samples comparable.
    cutoffs = [s["hashes"][-1] for s in (a, b) if s["truncated"]]
    cutoff = min(cutoffs, default="f" * 32)
    x, y = ({h for h in s["hashes"] if h <= cutoff} for s in (a, b))
    values = field_value_overlap(x, y)
    shared, coverage = values["shared"], values["coverage"]
    left, right = pair["left"], pair["right"]
    grain_conflict = bool(left["grain"] and right["grain"] and left["grain"] != right["grain"])
    same_kind = left["kind"] == right["kind"]
    count = min(values["distinct"])
    confidence = round(100 * (.16 * pair["similarity"] + .12 * same_kind + .08 * (not grain_conflict)
                              + .54 * math.sqrt(coverage[0] * coverage[1]) + .1 * min(1, count / 32)))
    reasons = []
    if not shared:
        reasons.append("样本中没有共同值")
        confidence = min(confidence, 30)
    if count < MIN_MATCH_DISTINCT:
        reasons.append("非空不同值过少")
        confidence = min(confidence, 58)
    if grain_conflict or not same_kind:
        reasons.append("需核对业务粒度" if grain_conflict else "字段类型不同")
        confidence = min(confidence, 65)
    if min(coverage) < MIN_STRONG_COVERAGE and shared:
        reasons.append("两侧覆盖不足")
        confidence = min(confidence, 89)
    def endpoint(field):
        return {k: field[k] for k in ("tableKey", "table", "field", "kind", "grain")}
    return {"key": pair["key"], "revision": pair["revision"], "left": endpoint(left), "right": endpoint(right),
            "confidence": confidence, "reasons": reasons, "nameScore": round(pair["similarity"] * 100),
            **values,
            "rows": [a["rows"], b["rows"]], "nonempty": [a["nonempty"], b["nonempty"]], "sampled": bool(cutoffs)}


def scan_batch(connection, *, refresh=False):
    store = EquivalenceStore(connection)
    store.ensure()
    if refresh or store.get("scan", "dirty", True):
        refresh_catalog(connection, store)
    discovery = store.get("scan", "discovery")
    if discovery is not None and not discover_batch(store, discovery):
        return False
    plan = store.get("scan", "plan", [])
    done = store.keys("result")
    pending = [pair for pair in plan if pair["key"] not in done]
    if not pending:
        return True
    samples, group = {}, []
    for pair in pending:
        for field in (pair["left"], pair["right"]):
            key = field["sampleKey"]
            if key in samples or (group and group[0]["tableKey"] != field["tableKey"]):
                continue
            sample = store.get("sample", key, {})
            if sample.get("epoch") != field["epoch"]:
                sample = {"epoch": field["epoch"], "last": None, "rows": 0, "nonempty": 0,
                          "hashes": [], "truncated": False, "batches": 0}
            samples[key] = sample
            if sample.get("complete") and sample.get("version") == field["version"]:
                continue
            if not group or sample["last"] == samples[group[0]["sampleKey"]]["last"]:
                group.append(field)
            if len(group) == BATCH_COLUMNS:
                break
        if len(group) == BATCH_COLUMNS:
            break
    if group:
        sample_batch(connection, store, group, samples)
    scored = 0
    for pair in pending:
        fields = (pair["left"], pair["right"])
        if not all(samples.get(f["sampleKey"], {}).get("complete") and
                   samples[f["sampleKey"]].get("version") == f["version"] for f in fields):
            continue
        result = score_pair(pair, *(samples[f["sampleKey"]] for f in fields))
        previous = store.get("previous", pair["key"]) or {}
        result["definition"] = pair["definition"]
        conflict = previous.get("confidence", 0) >= 90 and result["confidence"] < 70
        result["review"] = bool(previous and (previous.get("definition") != pair["definition"] or conflict or previous.get("review")))
        if result["review"]:
            result["reasons"].append("来源或重合证据已变化，需复核")
        store.put("result", pair["key"], result)
        if previous:
            store.remove("previous", pair["key"])
        scored += 1
        if scored == 16:
            break
    return scored == len(pending)
