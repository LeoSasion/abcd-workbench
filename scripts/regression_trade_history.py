"""End-to-end synthetic trade evidence, expiring approvals, and source isolation."""
from pathlib import Path
from unittest.mock import Mock, patch
from contextlib import ExitStack
from zipfile import ZipFile
import io
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from import_job_runtime import persist_upload_stream
from product_hardening import AuditEventSpec, run_audited_mutation
from regression_trade_reconciliation import fixture, rejects
from sqlite_helpers import quote_identifier as q, table_exists
from storage_engine import WorkspaceStorageDescriptor
from workspace_bootstrap import create_empty_workspace_database
from workspace_database import workspace_database
import trade_actions as actions
import trade_history_store as store
import trade_reconciliation as trade


SCOPE = ("history-test", "synthetic")
ACTOR = ("tester", "owner")
HEADER = "店铺标记,主订单编号,子订单编号,商品ID,商家编码,订单提交时间\n"
LONG = "00001234567890123456789"


def extend(db, tables):
    sales, funds = [q(tables[k]) for k in ("sales","funds")]
    db.execute(f"""INSERT INTO {sales} VALUES
        (9,'B','X1','002','13','P','G','退款成功','10.01','2026-02-05'),
        (10,'B','X2','002','91','Z','R','退款成功','7.19','2026-01-02'),
        (11,'B','X3','003','','Z','R','退款成功','5','2026-01-01'),
        (12,'A','X4','{LONG}','98','Q','Y','退款成功','7.299','2025-12-22'),
        (13,'A','X5','=1+1','25','Q','Y','退款成功','-1.01',''),
        (14,'A','X6','006','26','Q','Y','退款成功','77','2026-01-01'),
        (15,'A','X6','006','26','Q','Y','退款成功','77','2026-01-01')""")
    db.execute(f"""INSERT INTO {funds} VALUES
        (6,'B','X1','002','13','P','入账','1.10','8','乙店','2025-12-25','货款'),
        (7,'A','X2','003','14','P','入账','20','','','2026-01-01','货款'),
        (8,'A','X3','004','15','P','出账','9','8','己','2026-01-01','退款-分账')""")
    db.commit()


class Review:
    def __init__(self, db, root, tables):
        self.db, self.root, self.tables = db, root, tables
        self.op = Mock()

    def listing(self, kind="gaps", export=False, **options):
        return actions.list_evidence(self.db, SCOPE,
            dict(selection=self.tables, kind=kind, filters=options, reportVersion=self.version()),
            self.op, actor=ACTOR, export=export)

    def version(self, actor=ACTOR):
        return actions.report_version(self.db, self.tables, actor, self.op)

    def upload(self, text, header=HEADER):
        data = (header + text).encode()
        receipt = persist_upload_stream(self.db, self.root, *SCOPE, "订单.csv", io.BytesIO(data),
            len(data), request_key="up-"+uuid.uuid4().hex, max_body_bytes=4096)
        self.db.commit()
        return dict(action="supplement", uploadToken=receipt["uploadToken"])

    def preview(self, intent, actor=ACTOR):
        body = dict(selection=self.tables, intent=intent, reportVersion=self.version(actor))
        self.db.execute("BEGIN TRANSACTION")
        try:
            result = actions.decide(self.db, self.root, SCOPE, actor, body, self.op)
        finally:
            self.db.rollback()
        return result["impact"], dict(**body, token=result["token"], confirm=True, requestKey=uuid.uuid4().hex)

    def commit(self, body, actor=ACTOR, *, fail=False):
        spec = AuditEventSpec(request_key=body["requestKey"], user_workspace_key=SCOPE[0], workspace_key=SCOPE[1],
            actor=actor[0], role=actor[1], source="frontend", object_type="trade-review", object_key=SCOPE[1],
            action=body["intent"]["action"], details={"reviewDigest":actions.digest(body)})

        def mutate(db):
            report = actions.decide(db, self.root, SCOPE, actor, body, self.op, apply=True)
            if fail:
                raise ValueError("simulated failure before audit")
            return report

        outcome = run_audited_mutation(self.db, spec, mutate)
        self.db.commit()
        return outcome

    def report(self):
        return trade.review(self.db, self.tables, self.op)


def check_evidence(r):
    gaps = r.listing()
    assert (gaps["orders"],gaps["rows"],gaps["fen"],gaps["invalid"],gaps["noLine"]) == (4,6,3119,1,1), gaps
    assert r.listing(priority="outside")["fen"] == 2001
    assert r.listing(month="2026-02", search="002")["rows"] == 1
    assert r.listing(priority="early")["items"][0]["parent"] == LONG
    assert r.listing(search="absent")["orders"] == 0
    rejects(lambda: r.listing(page=0))
    rejects(lambda: r.listing(month="bad"))
    rejects(lambda: r.listing("aliases",export=True))
    for scope in (("other",SCOPE[1]),(SCOPE[0],"other")):
        rejects(lambda: actions.list_evidence(r.db, scope, {}, r.op, actor=ACTOR))
    with ZipFile(io.BytesIO(r.listing(export=True))) as book:
        for index, n in ((1,4),(2,6)):
            doc = ET.fromstring(book.read(f"xl/worksheets/sheet{index}.xml"))
            values = [t.text for t in doc.findall(".//{*}t")]
            assert LONG in values and "=1+1" in values and not doc.findall(".//{*}f")
            assert len(doc.findall(".//{*}row")) == n+1
    assert not table_exists(r.db,store.BATCHES)
    original = dict(selection=r.tables, kind="gaps", filters={})
    read = lambda: actions.list_evidence(r.db, SCOPE, original, r.op, actor=ACTOR, export=True)
    rejects(read)
    original["reportVersion"] = r.version(("another", "owner"))
    rejects(read)
    original["reportVersion"] = r.version()
    assert read()
    # Same row count and total. The list and the exported workbook would still disagree.
    sales = q(r.tables["sales"])
    r.db.execute(f"""UPDATE {sales} SET "退商品金额（元）"=CASE id WHEN 4 THEN '10.01' ELSE '10' END
                     WHERE id IN (4,9)""")
    rejects(read)
    original["filters"] = {"page": 2}
    rejects(lambda: actions.list_evidence(r.db, SCOPE, original, r.op, actor=ACTOR))
    assert r.listing()["fen"] == gaps["fen"]
    r.db.rollback()
    # A mixed-status duplicate must never be offered for historical recovery.
    r.db.execute(f"""UPDATE {sales} SET "店铺标记"='B',"售后单号"='S4' WHERE id=8""")
    assert r.listing(search="002")["rows"] == 2
    assert r.listing(month="2026-01",search="002")["fen"] == 719
    assert sum(m["fen"] for m in r.report()["missing"]) == gaps["fen"] - 1000
    r.db.rollback()
    print("Missing-order counts, exact amounts, filters, protected text identifiers and workbook OK")


def check_history(r):
    db = r.db
    sales, orders = [q(r.tables[k]) for k in ("sales","orders")]
    before = r.report()
    csv = ("B,002,13,P,G,2025-12-25\nB,002,13,P,G,2025-12-25\nA,002,13,P,G,\n"
           "B,002,91,Z,R,\nB,002,91,Q,R,\nB,003,,Z,R,\nB,999,88,P,G,\n"
           f"A,{LONG},98,Q,Y,2025-12-19\nA,1E+19,204,Q,Y,\nA,006,26,Q,Y,")
    bad = r.upload("B,002", "店铺标记,订单号\n")
    rejects(lambda:r.preview(bad))
    assert not r.preview(r.upload("B,002,13,P,G,2025-12-251"))[0]["canApply"]
    assert r.preview(r.upload("B,002,13,P,G,2025-12-24T16:00:00Z"))[0]["canApply"]
    intent = r.upload(csv)
    rejects(lambda:r.preview(intent, ("viewer","viewer")))
    impact, body = r.preview(intent)
    assert impact["counts"] == dict(add=2,duplicate=1,native=1,conflict=2,invalid=2,unrelated=2),impact
    assert (impact["rows"],impact["fen"],impact["invalid"]) == (3,2001,1)
    assert not table_exists(db,store.BATCHES)
    rejects(lambda:r.commit({**body,"confirm":False}))
    rejects(lambda:r.commit({**body,"token":"1."+body["token"].split(".")[-1]}))
    rejects(lambda:r.commit(body, ("other","owner")))
    rejects(lambda:r.commit({**body,"intent":{**intent,"extra":1}}))
    rejects(lambda:r.commit({k:v for k,v in body.items() if k!="reportVersion"}))
    db.execute(f"""UPDATE {sales} SET "退商品金额（元）"='9.91' WHERE id=9""")
    db.commit()
    rejects(lambda:r.commit(body))
    db.execute(f"""UPDATE {sales} SET "退商品金额（元）"='10.01' WHERE id=9""")
    db.commit()
    rejects(lambda:r.commit(body,fail=True))
    assert not table_exists(db,store.BATCHES)
    assert not r.commit(body).replayed and r.commit(body).replayed
    assert r.preview(r.upload(csv))[0]["counts"]["existing"] == 2
    report = r.report()
    assert report["refunds"]["historical"] == 2001 and r.listing()["fen"] == 1118
    assert report["refunds"]["assigned"] == before["refunds"]["assigned"]+2001
    assert report["refunds"]["fen"] == before["refunds"]["fen"]
    assert before["hosts"] == report["hosts"] and before["settlements"] == report["settlements"]
    assert db.execute(f"SELECT COUNT(*) FROM {orders}").fetchone()[0] == 6
    assert r.listing("records")["total"] == 2
    assert r.listing("records",search="002")["items"][0]["rows"] == 2
    db.execute(f"""UPDATE {sales} SET "售后申请时间"='2025-11-01' WHERE id=9""")
    db.commit()
    assert r.report()["refunds"]["historical"] == 1000
    assert r.listing("records",search="002")["items"][0]["rows"] == 1
    db.execute(f"""UPDATE {sales} SET "售后申请时间"='2026-02-05' WHERE id=9""")
    db.commit()
    assert r.listing(search="002")["rows"] == 1
    assert not r.preview(r.upload("B,002,91,Z,R,2026-12-01"))[0]["canApply"]
    assert not r.preview(r.upload("B,002,91,Z,wrong,"))[0]["canApply"]
    batch = r.listing("batches")["items"][0]
    assert batch["rows"] == 3
    intent = dict(action="retire",batch=batch["batch"])
    impact, retirement = r.preview(intent)
    assert impact["fen"] == 2001
    db.execute(f"""INSERT INTO {orders} VALUES (7,'B','002','13','P','G','8','乙店','2025-12-25')""")
    db.commit()
    rejects(lambda:r.commit(retirement))
    assert r.listing("records",search="002")["items"][0]["native"]
    assert r.report()["refunds"]["historical"] == 0 and r.listing("batches")["items"][0]["rows"] == 1
    db.execute(f"DELETE FROM {orders} WHERE id=7")
    db.commit()
    r.commit(r.preview(intent)[1])
    assert not r.listing("batches")["items"][0]["active"]
    assert r.report()["refunds"] == before["refunds"]
    rejects(lambda:r.preview(intent))
    print("Scoped upload, conflicts, rollback, replay, partial recovery, native precedence and retirement OK")


def check_aliases(r):
    db = r.db
    decision = dict(action="alias",shop="A",hid="8",name="戊")
    assert r.listing("aliases", search="己")["total"]==1
    for k,v in (("hid","0"),("shop","B"),("name","乙店")):
        rejects(lambda:r.preview({**decision,k:v}))
    impact, body = r.preview(decision)
    assert (impact["alias"]["orders"],impact["alias"]["funds"]) == (2,2)
    rejects(lambda:r.commit({**body,"intent":{**decision,"name":"己"}}))
    r.commit(body)
    hosts = r.report()["hosts"]
    assert hosts["orders"]["counts"]["alias"]==2
    assert hosts["funds"]["counts"]["orderAlias"]==1 and hosts["funds"]["counts"]["alias"]==1
    other = [v for v in hosts["funds"]["leaders"] if v["shop"]=="B" and v["suffix"]=="8"]
    assert other[0]["name"]=="乙店",hosts
    r.commit(r.preview({**decision,"name":"己"})[1])
    funds = q(r.tables["funds"])
    db.execute(f"""UPDATE {funds} SET "达人名称"='新名' WHERE id=8""")
    db.commit()
    assert not r.listing("aliases")["items"][0]["active"]
    assert r.report()["hosts"]["orders"]["counts"]["conflict"] == 2
    r.commit(r.preview(decision)[1])
    db.execute("""INSERT INTO "达人映射" ("达人ID","达人昵称","创建时间","更新时间")
                  VALUES ('8','正式名称','2026-02-01','2026-02-01')""")
    db.commit()
    assert r.report()["hosts"]["orders"]["counts"]["mapped"]==2
    rejects(lambda:r.preview(decision))
    r.commit(r.preview({**decision,"name":""})[1])
    assert not r.listing("aliases")["items"]
    print("Name conflict approval, shop and ID isolation, revised evidence, override and revoke OK")


def check_numbered_history(r):
    db = r.db
    orders, sales, funds = (q(r.tables[k]) for k in ("orders", "sales", "funds"))
    for table in (orders, sales, funds):
        db.execute(f"ALTER TABLE {table} ADD COLUMN 平台编号 VARCHAR DEFAULT '010'")
        db.execute(f"ALTER TABLE {table} ADD COLUMN 店铺编号 VARCHAR DEFAULT '002'")
    db.execute(f'ALTER TABLE "{store.LINES}" DROP COLUMN submitted_at')
    db.commit()
    for table, keep in ((orders, 1), (sales, 4), (funds, 1)):
        db.execute(f"DELETE FROM {table} WHERE id<>?", (keep,))
    db.execute(f"UPDATE {sales} SET 售后申请时间='2026-01-01 10:00'")
    db.commit()

    # A legacy database can be read and previewed without any schema write.
    fields = r.report()["shopFields"]
    assert fields == ["平台编号", "店铺编号"]
    with ZipFile(io.BytesIO(r.listing(export=True))) as book:
        for index in (1, 2):
            doc = ET.fromstring(book.read(f"xl/worksheets/sheet{index}.xml"))
            header, values = doc.findall(".//{*}row")
            assert [c.text for c in header.findall(".//{*}t")][:2] == fields
            assert [c.text for c in values.findall(".//{*}t")][:3] == ["010", "002", "002"]
    rejects(lambda: r.preview(r.upload("002,002,13,P,G,2026-01-01")))
    header = ",".join([*fields, "主订单编号", "子订单编号", "商品ID", "商家编码", "订单提交时间"]) + "\n"
    def plan(at, platform="010"):
        return r.preview(r.upload(f"{platform},002,002,13,P,G,{at}", header))

    assert not plan("2026-01-01T02:01:00Z")[0]["canApply"]
    assert not plan("2026-01-01", "020")[0]["canApply"]
    impact, body = plan("2026-01-01T01:30:00Z")
    assert impact["canApply"] and impact["fen"] == 1000
    assert "submitted_at" not in trade.table_columns(db, store.LINES)
    pending = dict(tableKey=r.tables["sales"], status="previewed", jobKey="not-visible")
    with patch("import_update_batch.update_batches", return_value=[dict(started=True, items=[pending])]):
        result = r.report()
        assert set(result["paused"]) == {"settlements", "refunds", "history"}
        assert result["hosts"] and "refunds" not in result and "not-visible" not in str(result)
        rejects(lambda: r.listing(export=True))
        rejects(lambda: r.commit(body))
        pending["tableKey"] = r.tables["orders"]
        assert r.report()["settlements"] and not r.report().get("hosts")
        rejects(lambda: r.listing("aliases"))
        pending["tableKey"] = "unrelated"
        assert r.report()["paused"] == {}

    # Store the original time on confirmation only. Later same-day corrections
    # can invalidate a match without destroying the historical fact.
    r.commit(plan("2026-01-01T01:30:00Z")[1])
    assert r.report()["refunds"]["historical"] == 1000
    assert r.listing("records")["items"][0]["date"] == "2026-01-01 09:30:00"
    db.execute(f"UPDATE {sales} SET 售后申请时间='2026-01-01 09:29'")
    assert r.report()["refunds"]["historical"] == 0 and r.listing()["fen"] == 1000
    db.execute(f"UPDATE {sales} SET 售后申请时间='2026-01-01'")
    assert r.report()["refunds"]["historical"] == 1000
    db.execute(f"ALTER TABLE {orders} DROP COLUMN 平台编号")
    mismatch = r.report()
    assert not mismatch["shopFields"] and not mismatch["refunds"]["assigned"]
    assert mismatch["refunds"]["groups"][0]["reason"] == "scope"
    rejects(lambda: r.listing())
    db.rollback()
    print("Scoped workbook, incompatible sources, pending actions, legacy history and same-day correction OK")


def check_copies(root):
    from runtime_dependencies import load_duckdb
    from workspace_bootstrap import initialize_workspace_root
    from workspace_registry import create_workspace
    from workspace_snapshot import create_workspace_snapshot, restore_workspace_snapshot

    # Same controlled DuckDB build as the repository, with synthetic registry and data only.
    driver = load_duckdb(ROOT)
    with ExitStack() as stack:
        for mod in ("runtime_dependencies","storage_engine","storage_migration","workspace_registry"):
            stack.enter_context(patch(mod+".load_duckdb",return_value=driver, create=True))
        info = initialize_workspace_root(root, password=None)
        default = root/info["controlFile"]
        source = WorkspaceStorageDescriptor("duckdb", root/info["databasePath"], "user-main", "main")
        with workspace_database(source, project_root=ROOT) as db:
            tables = fixture(db)
            store.ensure_history(db)
            store.ensure_aliases(db)
            store.advance(db, tables["orders"])
            args = (*store.scope(db),tables["orders"])
            db.execute(f"""INSERT INTO "{store.BATCHES}" VALUES (?,?,?,'b','synthetic','digest',1,now(),TRUE)""",args)
            db.execute(f"""INSERT INTO "{store.LINES}" VALUES (?,?,?,'b','B','002','13','P','G',NULL,NULL)""",args)
            db.execute(f"""INSERT INTO "{store.ALIASES}" VALUES (?,?,?,?,'A','8','己','synthetic')""",
                       (*args,tables["funds"]))
            db.commit()
        options = dict(actor="test",role="owner",source="regression")
        clone = create_workspace(root,default,"复制",mode="clone",request_key="clone-test",**options)
        blank = create_workspace(root,default,"空白",mode="blank",request_key="blank-test",**options)
        snap = create_workspace_snapshot(root,default,"user-main","main",request_key="restore-source",**options)
        restored = restore_workspace_snapshot(root,default,"user-main","main",snap["snapshotKey"],
            "历史恢复",request_key="restore-test",**options)["workspace"]
        for copy in (clone,restored,blank):
            desc = WorkspaceStorageDescriptor("duckdb",root/copy["databasePath"],"user-main",copy["key"])
            with workspace_database(desc,project_root=ROOT) as db:
                if copy is blank:
                    assert store.revision(db,tables["orders"])==0
                    assert not table_exists(db,store.LINES)
                    continue
                assert store.revision(db,tables["orders"]) == 1
                assert trade.review(db,tables,Mock())["refunds"]["historical"] == 1000
                assert db.execute(f'SELECT workspace_key FROM "{store.ALIASES}"').fetchone()[0] == copy["key"]
                store.source_deleted(db,tables["orders"])
                assert store.revision(db,tables["orders"]) == 0
                assert db.execute(f'SELECT COUNT(*) FROM "{store.LINES}"').fetchone()[0] == 0
                db.commit()
        with workspace_database(source,project_root=ROOT,read_only=True) as db:
            assert trade.review(db,tables,Mock())["refunds"]["historical"] == 1000
    print("Explicit clone, blank sandbox, verified restore and source cleanup isolation OK")


if __name__ == "__main__":
    (ROOT/"tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="history-",dir=ROOT/"tmp") as folder:
        desc = WorkspaceStorageDescriptor("duckdb",Path(folder)/"history.duckdb",*SCOPE)
        create_empty_workspace_database(desc)
        with workspace_database(desc, project_root=ROOT) as db:
            tables = fixture(db)
            extend(db,tables)
            review = Review(db,Path(folder),tables)
            check_evidence(review)
            check_history(review)
            check_aliases(review)
            check_numbered_history(review)
        check_copies(Path(folder)/"copies")
