"""One UTC allowance across API workers. No telemetry payloads in account storage."""
import hashlib
import os
import uuid
from contextlib import contextmanager

import psycopg
from fastapi import HTTPException


class Ledger:
    @contextmanager
    def transaction(self):
        try:
            with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3) as db:
                db.execute("SET LOCAL statement_timeout = '3s'")
                db.execute("SELECT pg_advisory_xact_lock(638150729)")
                yield db
        except psycopg.Error:
            raise HTTPException(503, "Telemetry accounting unavailable") from None

    def initialize(self):
        with self.transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS traceforge_allowance(
                    owner text PRIMARY KEY, day date, used integer DEFAULT 0,
                    until_at timestamptz);
                CREATE TABLE IF NOT EXISTS traceforge_receipt(
                    digest bytea PRIMARY KEY, expires timestamptz, accepted boolean);
                ALTER TABLE traceforge_receipt ADD COLUMN IF NOT EXISTS lease uuid;
                CREATE INDEX IF NOT EXISTS traceforge_receipt_expiry ON traceforge_receipt(expires)
            """)

    def reserve(self, tenant, global_limit, local_limit, spend=True):
        owner = hashlib.sha256(tenant.encode()).hexdigest()
        with self.transaction() as db:
            day = db.execute("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date").fetchone()[0]
            stats = dict(db.execute(
                "SELECT owner,used FROM traceforge_allowance WHERE day=%s AND owner IN ('all',%s)",
                (day, owner)))
            used, spent = stats.get("all", 0), stats.get(owner, 0)
            paused = db.execute("SELECT 1 FROM traceforge_allowance WHERE owner='pause' AND until_at>now()").fetchone()
            allowed = used < global_limit and spent < local_limit and not paused
            if allowed and spend:
                db.execute("""INSERT INTO traceforge_allowance(owner,day,used) VALUES ('all',%s,1),(%s,%s,1)
                    ON CONFLICT(owner) DO UPDATE SET day=excluded.day,
                    used=CASE WHEN traceforge_allowance.day=excluded.day THEN traceforge_allowance.used+1 ELSE 1 END""",
                           (day, owner, day))
                used += 1
                spent += 1
            return allowed, used, spent

    def deadline(self, owner, seconds, extend):
        with self.transaction() as db:
            return bool(db.execute("""INSERT INTO traceforge_allowance(owner,until_at)
                VALUES (%s,clock_timestamp()+%s*interval '1 second')
                ON CONFLICT(owner) DO UPDATE SET until_at=excluded.until_at
                WHERE traceforge_allowance.until_at <= CASE WHEN %s THEN excluded.until_at ELSE clock_timestamp() END""",
                                   (owner, seconds, extend)).rowcount)

    def throttle(self, seconds):
        self.deadline("pause", seconds, True)

    def schedule(self, tenant, seconds):
        return self.deadline("watch-" + hashlib.sha256(tenant.encode()).hexdigest(), seconds, False)

    def claim(self, identities):
        lease = uuid.uuid4()
        with self.transaction() as db:
            db.execute("DELETE FROM traceforge_receipt WHERE expires<=now()")
            existing = dict(db.execute("SELECT digest,accepted FROM traceforge_receipt WHERE digest=ANY(%s)",
                                       (identities,)))
            if not all(existing.values()):
                raise HTTPException(503, "Export awaiting acknowledgement")
            fresh = [key for key in identities if key not in existing]
            if fresh:
                with db.cursor() as cursor:
                    cursor.executemany("INSERT INTO traceforge_receipt(digest,expires,accepted,lease) VALUES (%s,now()+interval '60 seconds',false,%s)",
                                       [(key, lease) for key in fresh])
            return lease, fresh

    def finish(self, lease, identities, success):
        with self.transaction() as db:
            if success:
                db.execute("UPDATE traceforge_receipt SET accepted=true,expires=now()+interval '24 hours' WHERE digest=ANY(%s) AND lease=%s AND NOT accepted",
                           (identities, lease))
            else:
                db.execute("DELETE FROM traceforge_receipt WHERE digest=ANY(%s) AND lease=%s AND NOT accepted", (identities, lease))
