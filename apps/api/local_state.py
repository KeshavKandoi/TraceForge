"""Optional single-host telemetry journal. SQLite is shared across processes on the same private disk."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import secrets

SCHEMA = """
CREATE TABLE IF NOT EXISTS quota(
    date TEXT NOT NULL, owner TEXT NOT NULL, used INTEGER NOT NULL, PRIMARY KEY(date,owner));
CREATE TABLE IF NOT EXISTS delivery(
    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, source TEXT NOT NULL, payload BLOB,
    created INTEGER NOT NULL, expires INTEGER NOT NULL, retry INTEGER NOT NULL, tries INTEGER NOT NULL DEFAULT 0,
    claim TEXT);
CREATE INDEX IF NOT EXISTS by_due ON delivery(retry,created);
CREATE TABLE IF NOT EXISTS setting(name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Journal:
    def __init__(self, directory, identity):
        root = Path(directory)
        if not root.is_absolute() or root.is_symlink():
            raise ValueError("Use an absolute private local volume")
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if root.stat().st_mode & 0o077 or root.stat().st_uid!=os.geteuid():
            raise RuntimeError("Journal directory must be owned by the API with mode 0700")
        self.file = root/"telemetry.sqlite3"
        if self.file.is_symlink():
            raise RuntimeError("Invalid journal file")
        with self.transaction() as connection:
            for ddl in SCHEMA.split(";"):
                if ddl.strip():
                    connection.execute(ddl)
            # Refuse replay after a backend workspace switch.
            self.attach(connection,identity)

    def attach(self, conn, identity):
        conn.execute("INSERT OR IGNORE INTO setting VALUES('target',?)",(identity,))
        if conn.execute("SELECT value FROM setting WHERE name='target'").fetchone()[0]!=identity:
            raise RuntimeError("Journal belongs to a different storage target")

    @contextmanager
    def transaction(self):
        conn=sqlite3.connect(self.file,timeout=.8,isolation_level=None)
        try:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute("PRAGMA max_page_count=16384")
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def reserve(self, tenant, global_limit, local_limit, spend=True):
        date=time.strftime("%Y-%m-%d",time.gmtime())
        owner=hashlib.sha256(tenant.encode()).hexdigest()
        with self.transaction() as conn:
            conn.execute("DELETE FROM quota WHERE date<>?", (date,))
            stats=dict(conn.execute("SELECT owner,used FROM quota WHERE date=? AND owner IN ('all',?)",(date,owner)))
            pause=conn.execute("SELECT value FROM setting WHERE name='resume'").fetchone()
            used,spent=stats.get("all",0),stats.get(owner,0)
            ok=used<global_limit and spent<local_limit and (not pause or int(pause[0])<=time.time())
            if spend and ok:
                conn.executemany("INSERT INTO quota VALUES(?,?,1) ON CONFLICT(date,owner) DO UPDATE SET used=used+1",
                                 [(date,"all"),(date,owner)])
                used+=1
                spent+=1
            return ok,used,spent

    def throttle(self, seconds):
        with self.transaction() as conn:
            conn.execute("INSERT INTO setting VALUES('resume',?) ON CONFLICT(name) DO UPDATE SET value=max(CAST(value AS INTEGER),CAST(excluded.value AS INTEGER))",
                         (int(time.time()+seconds+1),))

    def purge(self, conn, now):
        lost = conn.execute("SELECT count(*) FROM delivery WHERE expires<=? AND payload IS NOT NULL", (now,)).fetchone()[0]
        if lost:
            conn.execute("INSERT INTO setting VALUES('expired',?) ON CONFLICT(name) DO UPDATE SET value=CAST(value AS INTEGER)+excluded.value", (lost,))
        conn.execute("DELETE FROM delivery WHERE expires<=?", (now,))

    def enqueue(self, tenant, source, payload, days, lease=None):
        now=int(time.time())
        key=hashlib.sha256(json.dumps([tenant,source]).encode()+payload).hexdigest()
        with self.transaction() as conn:
            self.purge(conn, now)
            record=conn.execute("SELECT payload IS NULL FROM delivery WHERE id=?", (key,)).fetchone()
            if record:
                return key, bool(record[0])
            size,count=conn.execute("SELECT coalesce(sum(length(payload)),0),count(*) FROM delivery").fetchone()
            per_tenant=conn.execute("SELECT coalesce(sum(length(payload)),0) FROM delivery WHERE tenant=?",(tenant,)).fetchone()[0]
            if size+len(payload)>32000000 or count>=2048 or per_tenant+len(payload)>16000000:
                raise BufferError("Spool full")
            conn.execute("INSERT INTO delivery(id,tenant,source,payload,created,expires,retry,claim) VALUES(?,?,?,?,?,?,?,?)",
                         (key, tenant, source, payload, now, now+min(86400,days*86400),
                          now+60 if lease else now, lease))
            if lease:
                return key, (key, tenant, source, payload, 0, lease)
        return key,False

    def claim(self, key=None):
        now=int(time.time())
        lease=secrets.token_hex(12)
        with self.transaction() as conn:
            self.purge(conn, now)
            row=conn.execute("SELECT id,tenant,source,payload,tries FROM delivery WHERE retry<=? AND payload IS NOT NULL "
                             "AND (? IS NULL OR id=?) ORDER BY retry,created LIMIT 1",(now,key,key)).fetchone()
            if not row:
                return None
            conn.execute("UPDATE delivery SET claim=?,retry=? WHERE id=?",(lease,now+60,row[0]))
            return (*row,lease)

    def finish(self, batch, success, terminal=False):
        key,_,_,_,attempt,lease=batch
        now=int(time.time())
        with self.transaction() as conn:
            if terminal:
                deleted = conn.execute("DELETE FROM delivery WHERE id=? AND claim=?", (key,lease)).rowcount
                if deleted:
                    conn.execute("INSERT INTO setting VALUES('rejected',1) ON CONFLICT(name) DO UPDATE SET value=CAST(value AS INTEGER)+1")
            elif success:
                conn.execute("UPDATE delivery SET payload=NULL,expires=?,claim=NULL WHERE id=? AND claim=?",
                             (now+60,key,lease))
            else:
                conn.execute("UPDATE delivery SET tries=tries+1,retry=?,claim=NULL WHERE id=? AND claim=?",
                             (now+min(3600,15*2**min(attempt,8)),key,lease))

    def schedule(self, workspace, seconds):
        """Share an admission deadline across API workers without storing a session."""
        key="watch-"+hashlib.sha256(workspace.encode()).hexdigest()
        now=int(time.time())
        with self.transaction() as conn:
            return bool(conn.execute(
                "INSERT INTO setting(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value "
                "WHERE CAST(setting.value AS INTEGER)<=?",(key,now+seconds,now)).rowcount)
