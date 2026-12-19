"""Scoped, transactional checkpoints and decisions in the owning workspace database."""
import json

from deterministic_json import sha256_compact_sorted_json
from sqlite_helpers import table_exists

TABLE = "字段等价工作台"


def digest(value):
    return sha256_compact_sorted_json(value)


def field_pair_key(table_a, field_a, table_b, field_b):
    return digest(sorted(((table_a, field_a), (table_b, field_b))))


class EquivalenceStore:
    def __init__(self, connection):
        self.connection = connection
        descriptor = connection.descriptor
        self.scope = (descriptor.user_workspace_key, descriptor.workspace_key)
        if not all(self.scope):
            raise ValueError("字段等价需要明确的用户工作区和沙盒")

    def ensure(self):
        if table_exists(self.connection, TABLE):
            return
        self.connection.execute(f'''CREATE TABLE IF NOT EXISTS "{TABLE}" (
            owner_key TEXT, workspace_key TEXT, category TEXT, item_key TEXT, body TEXT NOT NULL,
            PRIMARY KEY (owner_key, workspace_key, category, item_key))''')

    def keys(self, category):
        return {row[0] for row in self.connection.execute(
            f'SELECT item_key FROM "{TABLE}" WHERE owner_key=? AND workspace_key=? AND category=?',
            (*self.scope, category))}

    def records(self, category):
        rows = self.connection.execute(
            f'SELECT item_key, body FROM "{TABLE}" WHERE owner_key=? AND workspace_key=? AND category=?',
            (*self.scope, category))
        return {row[0]: json.loads(row[1]) for row in rows}

    def get(self, category, key, default=None):
        row = self.connection.execute(
            f'SELECT body FROM "{TABLE}" WHERE owner_key=? AND workspace_key=? AND category=? AND item_key=?',
            (*self.scope, category, key)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, category, key, value):
        self.connection.execute(f'''INSERT INTO "{TABLE}" VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(owner_key,workspace_key,category,item_key) DO UPDATE SET body=excluded.body''',
            (*self.scope, category, key, json.dumps(value, ensure_ascii=False, separators=(",", ":"))))

    def remove(self, category, key):
        self.connection.execute(
            f'DELETE FROM "{TABLE}" WHERE owner_key=? AND workspace_key=? AND category=? AND item_key=?',
            (*self.scope, category, key))


def discard_evidence(store, keys):
    for key in keys:
        pair = store.get("result", key)
        if pair:
            store.put("previous", key, {k: pair.get(k) for k in ("definition", "confidence", "review")})
            store.remove("result", key)


def definitions_changed(connection, table, fields):
    if not fields or not table_exists(connection, TABLE):
        return
    store = EquivalenceStore(connection)
    plan = store.get("scan", "plan", [])
    affected = [p["key"] for p in plan if any(
        f["tableKey"] == table and f["field"] in fields for f in (p["left"], p["right"]))]
    discard_evidence(store, affected)
    store.put("scan", "dirty", True)


def source_changed(connection, receipt):
    table = receipt.get("tableKey")
    if not table or receipt.get("status", "success") != "success" or not table_exists(connection, TABLE):
        return
    store = EquivalenceStore(connection)
    previous = store.get("source", table, {})
    append = receipt.get("action") in ("append", "merge") and not (
        receipt.get("updatedRows") or receipt.get("overwrittenRows"))
    if append and not receipt.get("insertedRows"):
        return
    version = receipt["jobKey"]
    store.put("source", table, {"version": version, "epoch": previous.get("epoch", "") if append else version})
    store.put("scan", "dirty", True)
    plan = store.get("scan", "plan", [])
    discard_evidence(store, [p["key"] for p in plan if table in (p["left"]["tableKey"], p["right"]["tableKey"])])
