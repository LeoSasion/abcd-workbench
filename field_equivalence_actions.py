"""Review, correct and publish field semantics without creating analytical joins."""
import hmac
import secrets
import time
from datetime import datetime, timezone
from uuid import uuid4

from bi_metadata import get_table_modules
from equivalence_templates import bundle, import_rules, validate_rules
from field_equivalence import catalog, identity, pair_key
from field_equivalence_store import EquivalenceStore, digest


_REVIEW_KEY = secrets.token_bytes(32)


class ReviewChanged(ValueError):
    pass


def _current_pair(pair, names):
    """A rename changes the review target shown to the user, not the sampled values."""
    if not pair or any(pair[side]["tableKey"] not in names for side in ("left", "right")):
        return None
    left, right = pair["left"], pair["right"]
    a, b = names[left["tableKey"]], names[right["tableKey"]]
    if (a, b) == (left["table"], right["table"]):
        return pair
    return {**pair, "left": {**left, "table": a}, "right": {**right, "table": b},
            "revision": digest([pair["revision"], a, b])}


def _table_names(store):
    return {m["tableKey"]: m["name"] for m in get_table_modules(store.connection)}


def ranked_pairs(store):
    decisions = store.records("decision")
    bindings = store.records("binding")
    results = store.records("result")
    pairs = []
    names = _table_names(store) if results else {}
    for key, cached in results.items():
        result = _current_pair(cached, names)
        if not result:
            continue
        decision = decisions.get(key, {})
        status = decision.get("status") or ("模板白名单" if key in bindings else "自动识别")
        if result.get("review") and status != "不等价":
            status = "需复核"
        pairs.append({**result, "status": status, "eligible": status not in ("不等价", "需复核") and (
            status != "自动识别" or result["confidence"] >= 90)})
    pairs.sort(key=lambda item: (-item["confidence"], item["key"]))
    return pairs


def state(connection):
    store = EquivalenceStore(connection)
    store.ensure()
    pairs = ranked_pairs(store)
    head = store.get("pack", "revision", 0)
    return {"pairs": pairs, "history": sorted(store.records("history").values(), key=lambda h: h["time"], reverse=True),
            "template": {"revision": head, "rules": store.get("pack", str(head), [])},
            "progress": {"total": len(store.get("scan", "plan", [])), "done": len(pairs),
                         "dirty": store.get("scan", "dirty", True) or store.get("scan", "discovery") is not None, "checkpoint": store.get("scan", "checkpoint")}}


def suggestions(connection, target, source):
    store = EquivalenceStore(connection)
    store.ensure()
    matches = []
    for pair in ranked_pairs(store):
        if not pair["eligible"] or {pair["left"]["tableKey"], pair["right"]["tableKey"]} != {target, source}:
            continue
        x, y = pair["left"], pair["right"]
        if x["tableKey"] != target:
            x, y = y, x
        matches.append({"left": x, "right": y, "confidence": pair["confidence"], "status": pair["status"]})
    return {"matches": matches}


def local_pair(store, endpoints):
    if not isinstance(endpoints, list) or len(endpoints) != 2:
        raise ValueError("请选择两侧的本地字段")
    fields = {identity(f): f for table in catalog(store.connection, store) for f in table}
    result = []
    for endpoint in endpoints:
        if not isinstance(endpoint, dict):
            raise ValueError("本地字段格式无效")
        field = fields.get((endpoint.get("tableKey"), endpoint.get("field")))
        if not field:
            raise ReviewChanged("字段已变更，请刷新后重新绑定")
        result.append(field)
    if result[0]["tableKey"] == result[1]["tableKey"]:
        raise ValueError("请选择不同业务表中的字段")
    return result


def prepare(store, intent):
    if not isinstance(intent, dict):
        raise ValueError("缺少明确操作")
    action, key = intent.get("action"), intent.get("key", "")
    head = store.get("pack", "revision", 0)
    rules = store.get("pack", str(head), [])
    pair = None
    if action in ("reject", "remap", "publish"):
        pair = _current_pair(store.get("result", key), _table_names(store))
        if not pair or pair["revision"] != intent.get("revision"):
            raise ReviewChanged("字段证据已变更，请重新选择字段对")
    delta = {}
    versions = []
    if action == "publish":
        if store.get("decision", key, {}).get("status") == "不等价":
            raise ValueError("请先撤销该字段对的不等价纠错")
        new = validate_rules([intent.get("rule")])[0]
        delta = {"rules": validate_rules([*rules, new]), "binding": key, "rule": new}
    elif action == "import":
        delta = {"rules": validate_rules([*rules, *import_rules(intent.get("files"))])}
    elif action == "bind":
        rule = intent.get("rule")
        if rule not in rules:
            raise ReviewChanged("模板条目已变化")
        x, y = local_pair(store, intent.get("fields"))
        versions = [(f["table"], f["epoch"], f["version"]) for f in (x, y)]
        if any(f["kind"] != rule["kind"] for f in (x, y)):
            raise ValueError("本地字段类型与模板不同")
        delta = {"binding": pair_key(x, y), "rule": rule, "fields": [identity(x), identity(y)]}
    elif action in ("reject", "remap"):
        changes = {key: "不等价"}
        if action == "remap":
            fields = local_pair(store, intent.get("fields"))
            versions = [(f["table"], f["epoch"], f["version"]) for f in fields]
            new_key = pair_key(*fields)
            if new_key == key or not set(map(identity, fields)).intersection(map(identity, (pair["left"], pair["right"]))):
                raise ValueError("改配需保留一个原字段，并选择另一字段")
            changes[new_key] = "人工改配"
        label = " ↔ ".join(f'{f["table"]}.{f["field"]}' for f in (pair["left"], pair["right"]))
        delta = {"changes": changes, "label": label}
    elif action == "undo":
        record = store.get("history", key)
        if not record or record.get("undone") or any(
                store.get("decision", k, {}).get("event") != key for k in record["previous"]):
            raise ReviewChanged("此纠错已撤销或存在较新的纠错")
        delta = {"restore": record["previous"]}
    else:
        raise ValueError("未知字段等价操作")
    if "rules" in delta:
        revision = head + int(delta["rules"] != rules)
        delta["packDigest"] = digest(bundle(delta["rules"], revision))
    touched = set(delta.get("changes", {}))
    if key:
        touched.add(key)
    if delta.get("binding"):
        touched.add(delta["binding"])
    prior = {k: [store.get("decision", k), store.get("binding", k)] for k in touched}
    token = digest([store.scope, head, intent, delta, prior, versions])
    return delta, head, token


def signed_review(intent_digest, actor, expires):
    data = digest([intent_digest, actor, expires]).encode()
    return hmac.digest(_REVIEW_KEY, data, "sha256").hex()


def preview(connection, intent, *, actor="local"):
    store = EquivalenceStore(connection)
    store.ensure()
    delta, head, token = prepare(store, intent)
    expires = int(time.time()) + 600
    receipt = f"{expires}.{signed_review(token, actor, expires)}"
    return {"token": receipt, "revision": head, "rules": delta.get("rules", []), "rule": delta.get("rule"),
            "nextRevision": head + int("rules" in delta and delta["rules"] != store.get("pack", str(head), []))}


def apply(connection, intent, token, *, actor="local"):
    store = EquivalenceStore(connection)
    store.ensure()
    delta, head, expected = prepare(store, intent)
    expiry, _, signature = str(token or "").partition(".")
    if not (len(expiry) <= 12 and expiry.isascii() and expiry.isdigit() and int(expiry) >= time.time()
            and hmac.compare_digest(signature[:65].encode(), signed_review(expected, actor, int(expiry)).encode())):
        raise ReviewChanged("预览已过期，请重新核对本次变更")
    if "rules" in delta and delta["rules"] != store.get("pack", str(head), []):
        store.put("packSnapshot", str(head + 1), bundle(delta["rules"], head + 1))
        store.put("pack", str(head + 1), delta["rules"])
        store.put("pack", "revision", head + 1)
    if "binding" in delta:
        store.put("binding", delta["binding"], delta["rule"])
        row = store.get("result", delta["binding"])
        if row and row.get("review"):
            row["review"] = False
            row["reasons"] = [r for r in row["reasons"] if r != "来源或重合证据已变化，需复核"]
            store.put("result", delta["binding"], row)
    if "changes" in delta:
        event = uuid4().hex
        previous = {}
        for key, status in delta["changes"].items():
            previous[key] = store.get("decision", key)
            store.put("decision", key, {"status": status, "event": event})
        store.put("history", event, {"key": event, "label": delta["label"], "action": intent["action"], "fields": intent.get("fields"),
                                    "time": datetime.now(timezone.utc).isoformat(), "previous": previous})
    if "restore" in delta:
        for key, previous in delta["restore"].items():
            if previous:
                store.put("decision", key, previous)
            else:
                store.remove("decision", key)
        record = store.get("history", intent["key"])
        store.put("history", intent["key"], {**record, "undone": True})
    store.put("scan", "dirty", True)


def export(connection, revision=None):
    store = EquivalenceStore(connection)
    store.ensure()
    head = store.get("pack", "revision", 0) if revision is None else int(revision)
    rules = store.get("pack", str(head))
    if rules is None:
        raise ValueError("尚无已发布的模板版本")
    return store.get("packSnapshot", str(head)) or bundle(rules, head)
