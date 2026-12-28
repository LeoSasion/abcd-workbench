"""Scoped semantic indexes for trade review. Never registered as raw sales sources."""
from sqlite_helpers import table_columns, table_exists

BATCHES = "经营核对历史批次"
LINES = "经营核对历史订单"
ALIASES = "经营核对主播别名"
BOUND = "user_key=? AND workspace_key=? AND orders_key=?"
ALIAS_BOUND = BOUND + " AND funds_key=?"
EMPTY_POOL = """SELECT NULL::VARCHAR shop,NULL::VARCHAR parent_id,NULL::VARCHAR line_id,
    NULL::VARCHAR product,NULL::VARCHAR sku,NULL::DATE placed,NULL::TIMESTAMP submitted_at,NULL::VARCHAR batch WHERE FALSE"""
EMPTY_ALIASES = """SELECT NULL::VARCHAR shop,NULL::VARCHAR hid,NULL::VARCHAR chosen,
    NULL::VARCHAR signature WHERE FALSE"""


def scope(db):
    keys = db.descriptor.user_workspace_key, db.descriptor.workspace_key
    if not all(keys):
        raise ValueError("经营核对需要明确的用户工作区和沙盒")
    return keys


def pool(db, orders_key):
    if not table_exists(db, BATCHES):
        return EMPTY_POOL, ()
    # Older supplements retained only a date. Reads must never invent a clock time or migrate a snapshot.
    clock = "submitted_at" if "submitted_at" in table_columns(db, LINES) else "NULL::TIMESTAMP AS submitted_at"
    return f"""SELECT shop,parent_id,line_id,product,sku,placed,{clock},batch
        FROM "{LINES}" JOIN "{BATCHES}" USING(user_key,workspace_key,orders_key,batch)
        WHERE {BOUND} AND active""", (*scope(db), orders_key)


def aliases(db, orders_key, funds_key):
    if not table_exists(db, ALIASES):
        return EMPTY_ALIASES, ()
    return f'SELECT shop,hid,chosen,signature FROM "{ALIASES}" WHERE {ALIAS_BOUND}', (
        *scope(db), orders_key, funds_key)


def ensure_history(db):
    db.execute(f"""CREATE TABLE IF NOT EXISTS "{BATCHES}" (
        user_key VARCHAR,workspace_key VARCHAR,orders_key VARCHAR,batch VARCHAR,
        filename VARCHAR NOT NULL,file_digest VARCHAR NOT NULL,added BIGINT NOT NULL,
        created_at TIMESTAMP DEFAULT current_timestamp,active BOOLEAN DEFAULT TRUE,
        PRIMARY KEY(user_key,workspace_key,orders_key,batch))""")
    db.execute(f"""CREATE TABLE IF NOT EXISTS "{LINES}" (
        user_key VARCHAR,workspace_key VARCHAR,orders_key VARCHAR,batch VARCHAR,
        shop VARCHAR NOT NULL,parent_id VARCHAR NOT NULL,line_id VARCHAR NOT NULL,
        product VARCHAR NOT NULL,sku VARCHAR,placed DATE,submitted_at TIMESTAMP,
        PRIMARY KEY(user_key,workspace_key,orders_key,batch,shop,line_id))""")
    if "submitted_at" not in table_columns(db, LINES):
        db.execute(f'ALTER TABLE "{LINES}" ADD COLUMN submitted_at TIMESTAMP')


def ensure_aliases(db):
    db.execute(f"""CREATE TABLE IF NOT EXISTS "{ALIASES}" (
        user_key VARCHAR,workspace_key VARCHAR,orders_key VARCHAR,funds_key VARCHAR,
        shop VARCHAR,hid VARCHAR,chosen VARCHAR NOT NULL,signature VARCHAR NOT NULL,
        PRIMARY KEY(user_key,workspace_key,orders_key,funds_key,shop,hid))""")


REVISION = "经营核对版本"


def revision(db, orders_key):
    if not table_exists(db, REVISION):
        return 0
    row = db.execute(f'SELECT version_no FROM "{REVISION}" WHERE {BOUND}',
                     (*scope(db), orders_key)).fetchone()
    return row[0] if row else 0


def advance(db, orders_key):
    # Force concurrent decisions for the same order source to contend for one row.
    db.execute(f"""CREATE TABLE IF NOT EXISTS "{REVISION}" (
        user_key VARCHAR,workspace_key VARCHAR,orders_key VARCHAR,version_no BIGINT,
        PRIMARY KEY(user_key,workspace_key,orders_key))""")
    db.execute(f"""INSERT INTO "{REVISION}" VALUES (?,?,?,1)
        ON CONFLICT(user_key,workspace_key,orders_key) DO UPDATE SET version_no=version_no+1""",
               (*scope(db), orders_key))


def source_deleted(db, key):
    """Remove dependent evidence inside the existing, confirmed delete transaction."""
    for table in (LINES, BATCHES, ALIASES, REVISION):
        if not table_exists(db, table):
            continue
        columns = "(orders_key=? OR funds_key=?)" if table == ALIASES else "orders_key=?"
        keys = (key, key) if table == ALIASES else (key,)
        db.execute(f'DELETE FROM "{table}" WHERE user_key=? AND workspace_key=? AND {columns}',
                   (*scope(db), *keys))


def bind_workspace_copy(project_root, copied_path, user_key, source_key, target_key):
    """Run only on the target copy of an explicit same-parent clone or restore."""
    from storage_engine import WorkspaceStorageDescriptor
    from workspace_database import connect_workspace_database

    if not all((user_key, source_key, target_key)) or target_key == source_key:
        raise ValueError("经营核对副本必须指定同一用户下的独立目标")
    desc = WorkspaceStorageDescriptor("duckdb", copied_path, user_key, target_key)
    with connect_workspace_database(desc, project_root=project_root, purpose="write", close_on_context_exit=True) as db:
        for table in (LINES, BATCHES, ALIASES, REVISION):
            if table_exists(db, table):
                db.execute(f'UPDATE "{table}" SET workspace_key=? WHERE user_key=? AND workspace_key=?',
                           (target_key, user_key, source_key))
