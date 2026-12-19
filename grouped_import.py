"""Owner-scoped first import. Seal a header manifest, then commit files and receipts together."""
import hmac
import json
import time

from field_equivalence_actions import ReviewChanged, signed_review
from field_equivalence_store import digest
from import_dashboard_data import (build_post_import_recommendations, create_custom_table,
    insert_records_from_staging, read_csv_header, read_fastexcel_header, record_import_job,
    save_import_policy, stage_uploaded_table, validate_clean_header)
from import_job_runtime import (IMPORT_BATCH_KEY_PATTERN, IMPORT_EXECUTION_JOB_TABLE,
    complete_first_import_batch, create_import_job, ensure_import_runtime_tables, get_upload,
    mark_upload_consumed, reserve_first_import_batch, update_import_job, verified_upload_staging_source)
from bi_metadata import get_table_modules
from sqlite_helpers import quote_identifier
from storage_engine import DuckDBImportEngine


class BatchImportEngine(DuckDBImportEngine):
    """A batch is one transaction. Its numbered staging tables never survive commit."""
    @staticmethod
    def _staging_projection(table_name, columns, numbered, offset=0):
        _, position = DuckDBImportEngine._staging_projection(table_name, columns, numbered, offset)
        return "CREATE TEMP TABLE", position


def scope_uploads(db, root, scope, intent):
    if not isinstance(intent, dict) or set(intent) != {"batchKey", "files"}:
        raise ValueError("请指定首次导入批次和文件清单")
    files = intent["files"]
    if not isinstance(intent["batchKey"], str) or not IMPORT_BATCH_KEY_PATTERN.fullmatch(intent["batchKey"]):
        raise ValueError("批次键无效")
    if not isinstance(files, list) or not 2 <= len(files) <= 200:
        raise ValueError("整批导入适用于 2 至 200 个文件，请用逐个导入处理其他数量")
    if any(m["tableKey"] != "达人映射" for m in get_table_modules(db)):
        raise ValueError("目标已有数据源，整批首次导入要求空白沙盒")
    ensure_import_runtime_tables(db)
    uploads = []
    seen = set()
    for item in files:
        if not isinstance(item, dict) or set(item) != {"uploadToken", "folder"}:
            raise ValueError("文件清单无效")
        folder = item["folder"]
        if not isinstance(folder, str) or len(folder) > 128 or any(c in folder for c in '/\\\r\n\0'):
            raise ValueError("分组名称无效")
        u = get_upload(db, item["uploadToken"], *scope, project_root=root, ensure_tables=False)
        if u["status"] != "ready" or u["claimedJobKey"] or u["uploadToken"] in seen:
            raise ValueError("上传文件已使用，请重新选择")
        seen.add(u["uploadToken"])
        uploads.append(u)
    if db.execute(f'SELECT 1 FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
                  'WHERE "用户工作区键"=? AND "沙盒工作区键"=? AND "上传令牌" IN (SELECT UNNEST(?)) LIMIT 1',
                  (*scope, list(seen))).fetchone():
        raise ValueError("已有导入任务正在使用上传文件")
    return uploads


def proof(scope, intent, uploads, plan, actor, expiry, signer=signed_review):
    inputs = [(u["filename"], u["sizeBytes"], u["sha256"]) for u in uploads]
    return signer(digest(["batch-v1", scope, intent, inputs, plan]), actor, expiry)


def preview(db, root, scope, intent, actor, op):
    uploads = scope_uploads(db, root, scope, intent)
    grouped = {}
    for i, u in enumerate(uploads):
        op.check_canceled()
        op.progress("inspecting", int(95 * i / len(uploads)), f"识别表头 {i+1}/{len(uploads)} · {u['filename']}")
        with verified_upload_staging_source(u, project_root=root) as (path, _):
            columns = validate_clean_header(read_csv_header(path) if u["suffix"] == ".csv" else read_fastexcel_header(path))
        key = tuple(sorted(columns))
        g = grouped.setdefault(key, dict(headers=columns, indexes=[]))
        g["indexes"].append(i)
    names = set()
    for i, g in enumerate(grouped.values(), 1):
        folders = {intent["files"][j]["folder"].strip() for j in g["indexes"]}
        base = next(iter(folders)) if len(folders) == 1 else ""
        base = base or uploads[g["indexes"][0]]["filename"].rsplit(".", 1)[0].strip() or f"数据源 {i}"
        name = base
        suffix = 1
        while name in names:
            suffix += 1
            name = f"{base}（{suffix}）"
        names.add(name)
        g.update(name=name, repeated=len({uploads[j]["sha256"] for j in g["indexes"]}) < len(g["indexes"]))
    plan = list(grouped.values())
    expires = int(time.time()) + 1800
    return dict(plan=plan, token=f"{expires}.{proof(scope, intent, uploads, plan, actor, expires)}")


def validate_token(token, signature):
    expiry, _, value = str(token).partition(".")
    if not (expiry.isascii() and expiry.isdigit() and len(expiry) <= 12 and int(expiry) >= time.time()
            and hmac.compare_digest(value.encode(), signature(int(expiry)).encode())):
        raise ReviewChanged("预演过期或确认内容已改变，请重新预演")


def apply(db, root, scope, intent, actor, op, engine, plan, token, *, signer=signed_review):
    uploads = scope_uploads(db, root, scope, intent)
    validate_token(token, lambda exp: proof(scope, intent, uploads, plan, actor, exp, signer))
    batch = intent["batchKey"]
    owner = dict(user_workspace_key=scope[0], workspace_key=scope[1], actor=actor[0], role=actor[1])
    reserved = reserve_first_import_batch(db, **owner, batch_key=batch, request_key=batch + ":reserve")
    if reserved["status"] != "reserved":
        raise ValueError("批次状态已变更，请重新选择")
    by_file = {j: g for g in plan for j in g["indexes"]}
    results = {}
    for i, u in enumerate(uploads):
        op.check_canceled()
        g = by_file[i]
        first = results.get(g["name"])
        filename = u["filename"]
        op.progress("importing", 3 + int(i * 82 / len(uploads)), f"{i+1}/{len(uploads)} · {g['name']} · {filename}")
        key = batch + ":file:" + str(i)
        job, fresh = create_import_job(db, **owner, upload_token=u["uploadToken"], execution="direct",
            action="append" if first else "create", table_key=first["tableKey"] if first else "",
            request_key=key, batch_key=batch, project_root=root)
        if not fresh:
            raise ValueError("文件任务已存在，不能重复写入")
        stage = job["stagingTable"]
        with verified_upload_staging_source(u, project_root=root) as (path, _):
            data = stage_uploaded_table(db, stage, filename, path, import_engine=engine, allowed_root=path.parent)
        op.check_canceled()
        if sorted(data["headers"]) != sorted(g["headers"]):
            raise ValueError(f"{filename} 的实际字段与预演不同，已终止整批导入")
        rows = data["rowCount"]
        if first:
            count = insert_records_from_staging(db, first["tableKey"], g["headers"], stage)
            if count != rows:
                raise ValueError("实际写入行数不符")
            result = dict(action="append", tableName=g["name"], tableKey=first["tableKey"],
                          moduleKey=first["moduleKey"], beforeRows=first["afterRows"], afterRows=first["afterRows"]+count,
                          importedRows=count, insertedRows=count, overwrittenRows=0)
        else:
            result = create_custom_table(db, g["name"]+".csv", g["headers"], data["samples"],
                                         total_records=rows, staging_table=stage)
            result["policy"] = save_import_policy(db, result["tableKey"], [], "")
        db.execute(f"DROP TABLE {quote_identifier(stage)}")
        result.update(filename=filename, requestKey=key, batchIndex=i)
        result["jobKey"] = record_import_job(db, result)["jobKey"]
        results[g["name"]] = result
        update_import_job(db, job["jobKey"], *scope, status="succeeded", stage="succeeded", progress=100,
            message="整批导入完成", result=dict(committed=True, importResult=result, warnings=[],
            postprocess={"status":"completed"}, relationshipValidationReceipts=[]))
        mark_upload_consumed(db, u["uploadToken"], *scope)
    for i, r in enumerate(results.values()):
        op.check_canceled()
        op.progress("metadata", 85 + int(13*i/len(results)), "完善字段与统计配置 · " + r["tableName"])
        actual = db.execute(f'SELECT COUNT(*) FROM {quote_identifier(r["tableKey"])}').fetchone()[0]
        if actual != r["afterRows"]:
            raise ValueError("整批行数不符，已终止写入")
        build_post_import_recommendations(db, r["tableKey"])
    complete_first_import_batch(db, *scope, batch, actor=actor[0], role=actor[1])
    op.check_canceled()
    return receipts(db, scope, batch)


def receipts(db, scope, batch):
    jobs = db.execute(f'SELECT "上传令牌","任务键","结果JSON" FROM {quote_identifier(IMPORT_EXECUTION_JOB_TABLE)} '
        'WHERE "用户工作区键"=? AND "沙盒工作区键"=? AND "首次批次键"=?', (*scope, batch)).fetchall()
    return sorted([dict(uploadToken=u, jobKey=j, **{"result": json.loads(x)["importResult"]})
                   for u, j, x in jobs], key=lambda v: v["result"]["batchIndex"])
