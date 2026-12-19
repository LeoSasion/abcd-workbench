"""Copy explicitly selected missing sources under a read snapshot and a scoped audit."""
from datetime import datetime
import time
import uuid

from bi_metadata import get_table_modules
from business_templates import match_tables
from field_equivalence_actions import ReviewChanged, signed_review
from field_equivalence_store import digest
from grouped_import import validate_token
from import_dashboard_data import (build_post_import_recommendations, create_custom_table,
    record_import_job, save_import_policy, table_import_revision, validate_clean_header)
from import_job_runtime import assert_first_import_batch_job_allowed
from sqlite_helpers import quote_identifier as q, stripped_text_sql, table_columns, table_exists
from workspace_schema import TALENT_MAP_TABLE


def tables(db):
    return {t["tableKey"]: dict(name=t["name"], columns=[c for c in table_columns(db, t["tableKey"]) if c != "id"])
            for t in get_table_modules(db) if t["tableKey"] != TALENT_MAP_TABLE}


def options(source, db):
    a, b = source.descriptor, db.descriptor
    if (not source.read_only or not a.user_workspace_key or a.user_workspace_key != b.user_workspace_key
            or not a.workspace_key or not b.workspace_key or a.workspace_key == b.workspace_key):
        raise ValueError("请核对两个工作区的归属")
    original, target = tables(source), tables(db)
    mapping, _ = match_tables(original, target)
    names = {t["name"] for t in target.values()}
    result = []
    for key, t in original.items():
        if key in mapping or t["name"] in names or not t["columns"]:
            continue
        count = source.execute(f'SELECT COUNT(*) FROM {q(key)}').fetchone()[0]
        result.append(dict(key=key, name=t["name"], rows=count, columns=t["columns"],
                           talent={"达人ID", "达人昵称", "视频账号"}.issubset(t["columns"])))
    return result


def _copy(source, db, item, request_key):
    fields = validate_clean_header(item["columns"])
    if "__row_no" in {x.lower() for x in fields} or "id" in {x.lower() for x in fields}:
        raise ValueError("来源含保留字段")
    name = item["name"]
    if not name or any(c in name for c in "/\\\0"):
        raise ValueError("辅助表名称需要先调整")
    stage = "__abcd_import_stage_" + uuid.uuid4().hex[:24]
    cursor = source.execute(f'SELECT {", ".join(map(q, fields))} FROM {q(item["key"])} ORDER BY id')
    db.execute(f'CREATE TEMP TABLE {q(stage)} ("__row_no" BIGINT, ' +
               ", ".join(f"{q(field)} VARCHAR" for field in fields) + ")")
    done = 0
    sample = []
    while True:
        chunk = cursor.fetchmany(max(32, min(4096, 100000 // len(fields))))
        if not chunk:
            break
        if not sample:
            sample = [{k: str(row[k] or "") for k in fields} for row in chunk[:100]]
        arrays = [[str(row[k]) if row[k] is not None else None for row in chunk] for k in fields]
        db.execute(f'INSERT INTO {q(stage)} SELECT ' + ", ".join(["UNNEST(?)"] * (len(fields)+1)),
                   [list(range(done+1, done+len(chunk)+1)), *arrays])
        done += len(chunk)
    if done != item["rows"]:
        raise ValueError("辅助表行数已变化")
    result = create_custom_table(db, name+".csv", fields, sample, total_records=done, staging_table=stage)
    db.execute(f"DROP TABLE {q(stage)}")
    key = result["tableKey"]
    if db.execute(f"SELECT COUNT(*) FROM {q(key)}").fetchone()[0] != done:
        raise ValueError("辅助表写入行数不符")
    result.update(requestKey=request_key, policy=save_import_policy(db, key, [], ""))
    record_import_job(db, result)
    build_post_import_recommendations(db, key)
    return {"name": name, "key": key, "rows": done}


def review(source, db, scope, intent, actor, *, token=None, request_key="", sync=None):
    selected, talent = intent.get("tables"), intent.get("talent")
    if (set(intent) != {"source", "tables", "talent"} or not isinstance(selected, list) or
            not selected or not all(isinstance(x, str) for x in selected) or len(set(selected)) != len(selected)
            or not isinstance(talent, str)):
        raise ValueError("请选择要复制的辅助表")
    if (scope != (db.descriptor.user_workspace_key, db.descriptor.workspace_key)
            or intent["source"] != source.descriptor.workspace_key or intent["source"] == scope[1]):
        raise ValueError("不能从当前沙盒复制")
    available = {t["key"]: t for t in options(source, db)}
    if any(k not in available for k in selected):
        raise ReviewChanged("目标已有对应表或来源已变化，请重新核对")
    items = [available[k] for k in selected]
    if len({t["name"] for t in items}) != len(items):
        raise ValueError("来源包含多个同名表，请先区分表名")
    if talent:
        if talent not in selected or not available[talent]["talent"]:
            raise ValueError("请选择含达人ID、达人昵称和视频账号的来源")
        if table_exists(db, TALENT_MAP_TABLE) and db.execute(f'SELECT 1 FROM "{TALENT_MAP_TABLE}" LIMIT 1').fetchone():
            raise ReviewChanged("目标已有达人映射，请取消初始化后使用达人管理核对")
        id_sql = stripped_text_sql(q("达人ID"))
        ids = source.execute(f"SELECT COUNT(*), COUNT(DISTINCT {id_sql}) FROM {q(talent)} "
                             f"WHERE {id_sql} <> ''").fetchone()
        if ids[0] != ids[1] or not ids[0]:
            raise ValueError("达人ID为空或重复，不能直接初始化，请取消初始化后单独核对")
    revisions = [table_import_revision(source, t["key"], t["columns"]) for t in items]
    stamp = digest(["auxiliary-v1", scope, intent, items, revisions, tables(db)])
    if token is None:
        expiry = int(time.time()) + 600
        return dict(items=items, token=f"{expiry}.{signed_review(stamp, actor, expiry)}")
    validate_token(token, lambda e: signed_review(stamp, actor, e))
    assert_first_import_batch_job_allowed(db, dict(userWorkspaceKey=scope[0], workspaceKey=scope[1]))
    copied = [_copy(source, db, t, f"aux-{digest([request_key, t['key']])}") for t in items]
    mapped = 0
    if talent:
        t = copied[selected.index(talent)]
        mapped = sync(db, t, datetime.now().isoformat(timespec="seconds"))
        if mapped != ids[1]:
            raise ValueError("达人映射条数不符，整批复制已回滚")
    return dict(copied=copied, mapped=mapped)
