"""Server-side OTLP adapter. Tinybird workspace credentials never reach SDKs."""
import asyncio
from collections import Counter, OrderedDict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re
import time
import sqlite3

import httpx
from fastapi import HTTPException

HOST = "https://api.ap-east-1.aws.tinybird.co"
TRACES = "tf_spans"
SIGNALS = "tf_signals"
MAX_BATCH = 9_000_000
MAX_RESULT = 8_000_000
PARAM = re.compile(r"\{(\w+):(String|U?Int(?:8|16|32|64)|Float64)\}")
JSON_COLUMNS = {
    "ResourceAttributes": "Map(String, String)",
    "SpanAttributes": "Map(String, String)",
    "Events.Timestamp": "Array(String)",
    "Events.Name": "Array(String)",
    "Events.Attributes": "Array(Map(String, String))",
    "Links.TraceId": "Array(String)",
    "Links.SpanId": "Array(String)",
    "Links.Attributes": "Array(Map(String, String))",
}


def number(name, default, low, high):
    value = int(os.getenv(name, str(default)))
    if not low <= value <= high:
        raise RuntimeError(f"{name} must be between {low} and {high}")
    return value


def encode_rows(source, payload, workspace):
    rows = []
    for raw in payload.splitlines():
        row = json.loads(raw)
        if source == TRACES:
            row["ResourceAttributes"]["traceforge.workspace_id"] = workspace
            for name in JSON_COLUMNS:
                row[name.replace(".", "") + "Json"] = json.dumps(row.pop(name), separators=(",", ":"))
            timestamp = row["Timestamp"]
        else:
            timestamp = row["Recorded"]
        row["Workspace"] = workspace
        row["EventTime"] = timestamp[:19]
        rows.append(json.dumps(row, separators=(",", ":"), allow_nan=False).encode())
    return b"\n".join(rows)


def bind(sql, params):
    # No request text enters the SQL grammar. Resolve typed placeholders once.
    def substitute(match):
        name, kind = match.groups()
        value = params[name]
        if kind == "String":
            return "unhex('" + str(value).encode().hex() + "')"
        if kind == "Float64":
            if not math.isfinite(float(value)):
                raise ValueError("Non-finite filter")
            return repr(float(value))
        if not re.fullmatch(r"-?\d{1,20}", str(value)):
            raise ValueError("Invalid integer")
        return str(int(value))
    return PARAM.sub(substitute, sql)


def compile_query(sql, params, workspace, days):
    if not isinstance(workspace, str):
        raise ValueError("Missing tenant")
    for name in ("workspace", "tenant"):
        if name in params and params[name] != workspace:
            raise ValueError("Mismatched tenant")
    where = "Workspace = unhex('" + workspace.encode().hex() + "')"
    where += f" AND EventTime >= now() - toIntervalDay({days})"
    if "TraceId = {trace_id:String}" in sql:
        where += " AND TraceId = {trace_id:String}"
    if "Timestamp >= now() - toIntervalMinute({minutes:UInt32})" in sql:
        where += " AND EventTime >= toDateTime(formatDateTime(now(), '%F %T', 'UTC')) - toIntervalMinute({minutes:UInt32})"
    if "Timestamp >= fromUnixTimestamp64Milli({start:Int64})" in sql:
        where += " AND EventTime >= toDateTime(formatDateTime(fromUnixTimestamp64Milli({start:Int64}), '%F %T', 'UTC'))"
    projection = ["toDateTime64(Timestamp, 9, 'UTC') AS Timestamp", "TraceId", "SpanId",
                  "ParentSpanId", "SpanName", "SpanKind", "ServiceName", "ScopeName", "ScopeVersion",
                  "Duration", "StatusCode", "Workspace AS WorkspaceId"]
    for key, typ in JSON_COLUMNS.items():
        if key not in sql:
            continue
        expr = f"JSONExtract({key.replace('.', '')}Json, '{typ}')"
        if key == "Events.Timestamp":
            expr = f"arrayMap(t -> toDateTime64(t, 9, 'UTC'), {expr})"
        projection.append(f"{expr} AS {key.replace('.', '')}")
        sql = sql.replace(key, key.replace(".", ""))
    sql = sql.replace("ResourceAttributes['traceforge.workspace_id']", "WorkspaceId")
    rows = "(SELECT " + ", ".join(projection) + f" FROM {TRACES} WHERE {where} LIMIT 1 BY TraceId, SpanId)"
    signals = f"(SELECT * EXCEPT Recorded, toDateTime64(Recorded, 3, 'UTC') AS Recorded FROM {SIGNALS} WHERE {where})"
    sql = re.sub(r"\botel_traces\b", lambda _: rows, sql)
    sql = re.sub(r"\btf_signals\b", lambda _: signals, sql)
    return bind(sql, params) + " FORMAT JSON"


class RejectedExport(HTTPException):
    """The provider rejected this payload. Do not replay it automatically."""


class Tinybird:
    def __init__(self):
        self.url = os.getenv("TINYBIRD_API_URL", HOST).rstrip("/")
        if self.url != HOST:
            raise RuntimeError("Unexpected Tinybird region. Review the API host before sending credentials.")
        self.reader = os.getenv("TINYBIRD_READ_TOKEN", "")
        self.writer = os.getenv("TINYBIRD_WRITE_TOKEN", "")
        if not self.reader or not self.writer or self.reader == self.writer:
            raise RuntimeError("Configure separate Tinybird read and append tokens")
        self.days = number("TELEMETRY_RETENTION_DAYS", 7, 1, 365)
        self.limit = number("TINYBIRD_DAILY_REQUEST_LIMIT", 900, 1, 1000000)
        default_share = max(1, self.limit // 2) if os.getenv("TRACEFORGE_MULTI_USER") == "1" else self.limit
        self.tenant_limit = number("TINYBIRD_WORKSPACE_LIMIT", default_share, 1, self.limit)
        self.write_reserve = number("TINYBIRD_WRITE_RESERVE", self.limit // 3, 0, self.limit)
        self.next_cycle = {}
        self.waiters = Counter()
        self.ttl = number("TINYBIRD_CACHE_SECONDS", 120, 0, 900)
        self.window = number("TINYBIRD_BATCH_MS", 150, 0, 1500) / 1000
        self.reads = asyncio.Semaphore(2)
        self.writes = asyncio.Semaphore(2)
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self.buffered_bytes = 0
        self.batches = 0
        self.acknowledged = OrderedDict()
        self.in_progress = {}
        self.pending = {}
        self.flights = {}
        self.reset()
        self.journal = None
        directory = os.getenv("TINYBIRD_STATE_DIR")
        if directory:
            from local_state import Journal
            pin = hashlib.sha256((self.url+"|"+self.writer+"|"+TRACES+"|"+SIGNALS).encode()).hexdigest()
            self.journal = Journal(directory, pin)
            self.usage["attempts"] = self.journal.reserve("",self.limit,self.tenant_limit,False)[1]

        self.ledger = self.journal
        self.shared = None
        if os.getenv("TRACEFORGE_MULTI_USER") == "1" and os.getenv("DATABASE_URL"):
            from telemetry_ledger import Ledger
            self.shared = self.ledger = Ledger()

    async def snapshot(self, tenant):
        self.report()
        if self.ledger:
            _, used, spent = await asyncio.to_thread(
                self.ledger.reserve, tenant, self.limit, self.tenant_limit, False)
            self.usage["attempts"] = used
            self.tenants[tenant] = spent
        return self.report()

    def reset(self):
        self.day = datetime.now(timezone.utc).date()
        self.usage = Counter()
        self.tenants = Counter()

    def report(self):
        if self.day != datetime.now(timezone.utc).date():
            self.reset()
        return dict(backend="tinybird", day=str(self.day), budget=self.limit,
                    remaining=self.limit-self.usage["attempts"], **self.usage)

    def ceilings(self, kind):
        if kind == "writes":
            return self.limit, self.tenant_limit
        return (self.limit - min(self.write_reserve, self.limit - 1),
                self.tenant_limit - min(self.write_reserve, self.tenant_limit // 3))

    async def admit_cycle(self, tenant, interval, active):
        budget = await self.snapshot(tenant)
        total, local = self.ceilings("reads")
        remaining = min(total - self.usage["attempts"], local - self.tenants[tenant])
        if remaining < 3 or time.monotonic() < getattr(self, "resume_after", 0):
            return False
        spacing = max(300, interval // 2) if active else interval
        if total - self.usage["attempts"] < budget["budget"] * .1:
            spacing = min(86400, max(3600, interval * 2))
        if self.ledger:
            return await asyncio.to_thread(self.ledger.schedule, tenant, spacing)
        now = time.monotonic()
        if self.next_cycle.get(tenant, 0) > now:
            return False
        self.next_cycle[tenant] = now + spacing
        return True

    def limit_error(self, tenant, kind):
        global_cap, tenant_cap = self.ceilings(kind)
        if self.usage["attempts"] >= global_cap or self.tenants[tenant] >= tenant_cap:
            now = datetime.now(timezone.utc)
            seconds = 86400 - (now.hour * 3600 + now.minute * 60 + now.second)
            if kind == "reads" and (global_cap < self.limit or tenant_cap < self.tenant_limit):
                message = "Read budget reached. Check Storage usage in Integrations. Budget resets at midnight UTC."
            else:
                message = "Daily request limit reached. Budget resets at midnight UTC."
        else:
            seconds = max(5, math.ceil(getattr(self, "resume_after", 0) - time.monotonic()))
            message = "Telemetry provider cooldown. Retry later."
        return HTTPException(429, message, headers={"Retry-After": str(seconds)})

    async def reserve(self, tenant, kind):
        if not self.ledger:
            self.charge(tenant,kind)
            return
        self.report()
        try:
            granted, used, spent = await asyncio.to_thread(
                self.ledger.reserve, tenant, *self.ceilings(kind))
        except (OSError, sqlite3.Error):
            raise HTTPException(503, "Telemetry budget storage unavailable") from None
        self.usage["attempts"] = max(used,self.usage["attempts"])
        self.tenants[tenant] = max(spent,self.tenants[tenant])
        if not granted:
            self.usage["refused"] += 1
            raise self.limit_error(tenant, kind)
        self.usage[kind] += 1

    def charge(self, tenant, kind):
        self.report()
        total, local = self.ceilings(kind)
        if self.usage["attempts"] >= total or self.tenants[tenant] >= local:
            self.usage["refused"] += 1
            raise self.limit_error(tenant, kind)
        self.usage["attempts"] += 1
        self.usage[kind] += 1
        self.tenants[tenant] += 1

    async def send(self, client, tenant, source=None, body=None, query=None):
        writing = source is not None
        endpoint = "/v0/events" if writing else "/v0/sql"
        options = (dict(params={"name": source, "wait": "true"}, content=body) if writing
                   else dict(data={"q": query}))
        headers = {"Authorization": "Bearer " + (self.writer if writing else self.reader),
                   "Content-Type": "application/x-ndjson" if writing else "application/x-www-form-urlencoded",
                   "Accept-Encoding": "identity"}
        for attempt in range(3):
            if time.monotonic() < getattr(self, "resume_after", 0):
                raise self.limit_error(tenant, "writes" if writing else "reads")
            await self.reserve(tenant, "writes" if writing else "reads")
            try:
                async with client.stream("POST", self.url+endpoint, headers=headers, **options,
                                         timeout=6, follow_redirects=False) as response:
                    if response.status_code == 200:
                        data = bytearray()
                        async for chunk in response.aiter_bytes(65536):
                            if len(data)+len(chunk) > MAX_RESULT:
                                raise HTTPException(503, "Telemetry response exceeded safety limit")
                            data.extend(chunk)
                        result = json.loads(data)
                        if not isinstance(result, dict) or result.get("error"):
                            self.usage["invalid_result"] += 1
                            break
                        if writing:
                            if result.get("quarantined_rows", 0) or result.get("successful_rows", result.get("rows", -1)) != body.count(b"\n")+1:
                                raise RejectedExport(503, "Incomplete telemetry acknowledgement")
                            self.usage["bytes_sent"] += len(body)
                            return True
                        rows = result["data"]
                        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                            break
                        self.usage["bytes_read"] += int(result.get("statistics", {}).get("bytes_read", 0))
                        return rows, len(data)
                    if response.status_code == 429:
                        self.usage["throttled"] += 1
                        delay = response.headers.get("Retry-After", "")
                        if not delay.isdecimal() or len(delay) > 8 or not int(delay):
                            delay = "5"
                        if delay.isdecimal() and 0 < len(delay) <= 8 and int(delay):
                            self.resume_after = time.monotonic() + min(int(delay), 86400)
                            if self.ledger:
                                await asyncio.to_thread(self.ledger.throttle,min(int(delay),86400))
                            raise self.limit_error(tenant, "writes" if writing else "reads")
                    elif writing and response.status_code in (400, 413, 422):
                        raise RejectedExport(400, "Storage rejected this batch. Check the OTLP fields and batch size.")
                    elif writing or response.status_code not in (502, 503, 504):
                        break
            except (httpx.ConnectError, httpx.ConnectTimeout):
                pass
            except (httpx.HTTPError, TypeError, KeyError, ValueError, AttributeError) as error:
                self.usage["upstream_" + type(error).__name__] += 1
                break
            if attempt < 2:
                await asyncio.sleep(0.15 * 2**attempt)
        self.usage["failures"] += 1
        raise HTTPException(503, "Tinybird temporarily unavailable")

    async def write(self, client, source, payload, tenant):
        data = await asyncio.to_thread(encode_rows, source, payload, tenant)
        if not data or len(data) > MAX_BATCH:
            raise HTTPException(413, "Normalized telemetry exceeds batch limit")
        # Suppress exact exporter retries only after an acknowledged write.
        # Include the workspace and table even for payloads with identical timestamps.
        digest = (tenant, source, hashlib.sha256(data).digest())
        now = time.monotonic()
        if self.acknowledged.get(digest, 0) > now:
            self.usage["replays"] += 1
            return True
        if digest in self.in_progress:
            self.usage["replays"] += 1
            return await asyncio.shield(self.in_progress[digest])
        key = (tenant, source)
        pending = self.pending.get(key)
        merge = pending and pending[0] + len(data) + 1 <= MAX_BATCH
        required = len(data) + int(bool(merge))
        if (self.buffered_bytes + required > 16_000_000 or len(self.in_progress) >= 128
                or (not merge and self.batches >= 8)):
            self.usage["refused"] += 1
            raise HTTPException(429, "Telemetry write capacity reached")
        if not merge:
            pending = [0, []]
            self.pending[key] = pending
            self.batches += 1
            pending.append(asyncio.create_task(self.flush(client, key, pending)))
        else:
            self.usage["combined"] += 1
        pending[0] += required
        self.buffered_bytes += required
        pending[1].append(data)
        self.in_progress[digest] = pending[2]
        return await asyncio.shield(pending[2])

    async def deliver(self, client, job):
        terminal = False
        _, tenant, source, data, _, _ = job
        accepted = False
        try:
            if source not in {TRACES,SIGNALS}:
                raise HTTPException(503,"Unknown durable telemetry source")
            accepted = await self.send(client, tenant, source, data)
            return accepted
        except RejectedExport:
            terminal = True
            self.usage["rejected"] += 1
            raise
        finally:
            await asyncio.to_thread(self.journal.finish, job, accepted, terminal)

    async def recover(self, client):
        """A single background consumer per process. No network while idle or paused."""
        while True:
            try:
                if self.report()["remaining"] and time.monotonic() >= getattr(self,"resume_after",0):
                    job = await asyncio.to_thread(self.journal.claim)
                    if job:
                        async with self.writes:
                            await self.deliver(client, job)
                        self.usage["restored"] += 1
            except (HTTPException, OSError, sqlite3.Error, TimeoutError):
                self.usage["deferred"] += 1
            await asyncio.sleep(5)

    async def dispatch(self, client, tenant, source, data):
        if not self.journal:
            return await self.send(client, tenant, source, data)
        try:
            lease = os.urandom(12).hex()
            key, result = await asyncio.to_thread(self.journal.enqueue, tenant, source, data, self.days, lease)
            if isinstance(result, tuple):
                return await self.deliver(client, result)
            if result:
                return True
            job = await asyncio.to_thread(self.journal.claim,key)
            if not job:
                raise HTTPException(503, "Telemetry delivery pending")
            return await self.deliver(client,job)
        except BufferError:
            raise HTTPException(429,"Durable telemetry capacity reached") from None
        except (sqlite3.Error, OSError):
            raise HTTPException(503,"Local delivery storage unavailable") from None

    async def flush(self, client, key, pending):
        tenant, source = key
        accepted = False
        try:
            async with asyncio.timeout(24):
                await asyncio.sleep(self.window)
                if self.pending.get(key) is pending:
                    del self.pending[key]
                async with self.writes:
                    parts = pending[1]
                    if self.shared and not self.journal:
                        identities = [hashlib.sha256(json.dumps(key).encode() + part).digest() for part in parts]
                        lease, fresh = await asyncio.to_thread(self.shared.claim, identities)
                        wanted = set(fresh)
                        parts = [part for part, identity in zip(parts, identities) if identity in wanted]
                        if fresh:
                            try:
                                await self.dispatch(client, tenant, source, b"\n".join(parts))
                            except HTTPException:
                                await asyncio.to_thread(self.shared.finish, lease, fresh, False)
                                raise
                            await asyncio.to_thread(self.shared.finish, lease, fresh, True)
                        accepted = True
                    else:
                        accepted = await self.dispatch(client, tenant, source, b"\n".join(parts))
            if accepted:
                for cache_key in list(self.cache):
                    if cache_key[0] == tenant and self.cache[cache_key][0] > time.monotonic():
                        if cache_key[2] and self.cache[cache_key][1] == b"[]":
                            self.cache_bytes -= self.cache.pop(cache_key)[2]
            return accepted
        except TimeoutError:
            raise HTTPException(503, "Telemetry write deadline exceeded") from None
        finally:
            if self.pending.get(key) is pending:
                del self.pending[key]
            self.buffered_bytes -= pending[0]
            self.batches -= 1
            for digest, task in list(self.in_progress.items()):
                if task is pending[2]:
                    del self.in_progress[digest]
                    if accepted:
                        self.acknowledged[digest] = time.monotonic() + 60
                        self.acknowledged.move_to_end(digest)
            while len(self.acknowledged) > 1024:
                self.acknowledged.popitem(last=False)

    async def query(self, client, sql, params, workspace):
        rendered = compile_query(sql, params, workspace, self.days)
        detail = "TraceId = {trace_id:String}" in sql or "Trace = {selected:String}" in sql
        key = (workspace, hashlib.sha256(rendered.encode()).digest(), detail)
        cached = self.cache.get(key)
        if cached and cached[0] > time.monotonic():
            self.usage["hits"] += 1
            self.cache.move_to_end(key)
            return await asyncio.to_thread(json.loads, cached[1])
        if cached:
            self.cache_bytes -= self.cache.pop(key)[2]
        if key not in self.flights:
            if len(self.flights) >= 12:
                raise HTTPException(429, "Investigation capacity reached")
            self.flights[key] = asyncio.create_task(self.fetch(client, key, rendered))
        else:
            self.usage["coalesced"] += 1
        task = self.flights[key]
        self.waiters[task] += 1
        try:
            return await asyncio.to_thread(json.loads, await asyncio.shield(task))
        finally:
            self.waiters[task] -= 1
            if not self.waiters[task]:
                del self.waiters[task]
                if not task.done():
                    task.cancel()
                    if self.flights.get(key) is task:
                        self.flights.pop(key)

    async def fetch(self, client, key, sql):
        try:
            async with asyncio.timeout(10):
                async with self.reads:
                    rows, size = await self.send(client, key[0], query=sql)
            # Cache the serialized representation so the byte budget reflects retained memory.
            # Keep misses short-lived so a newly ingested trace becomes discoverable.
            encoded = await asyncio.to_thread(
                lambda: json.dumps(rows, separators=(",", ":"), ensure_ascii=False).encode())
            if self.ttl and size <= 512000:
                size = len(encoded)
                lifetime = min(5, self.ttl) if key[2] and not rows else self.ttl
                previous = self.cache.pop(key, None)
                self.cache_bytes -= previous[2] if previous else 0
                self.cache[key] = (time.monotonic()+lifetime, encoded, size)
                self.cache_bytes += size
                while len(self.cache) > 64 or self.cache_bytes > 2000000:
                    self.cache_bytes -= self.cache.popitem(last=False)[1][2]
            return encoded
        except TimeoutError:
            raise HTTPException(503, "Telemetry query deadline exceeded") from None
        finally:
            if self.flights.get(key) is asyncio.current_task():
                self.flights.pop(key, None)
