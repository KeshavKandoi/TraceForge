"""Server-side OTLP adapter. Tinybird workspace credentials never reach SDKs."""
import asyncio
from collections import Counter, OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re
import time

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
    projection = ["toDateTime64(Timestamp, 9, 'UTC') AS Timestamp", "TraceId", "SpanId",
                  "ParentSpanId", "SpanName", "SpanKind", "ServiceName", "ScopeName", "ScopeVersion",
                  "Duration", "StatusCode", "Workspace AS WorkspaceId"]
    for key, typ in JSON_COLUMNS.items():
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
        self.tenant_limit = number("TINYBIRD_WORKSPACE_LIMIT", self.limit, 1, self.limit)
        self.ttl = number("TINYBIRD_CACHE_SECONDS", 120, 0, 900)
        self.window = number("TINYBIRD_BATCH_MS", 150, 0, 1500) / 1000
        self.reads = asyncio.Semaphore(2)
        self.writes = asyncio.Semaphore(2)
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self.pending = {}
        self.flights = {}
        self.reset()

    def reset(self):
        self.day = datetime.now(timezone.utc).date()
        self.usage = Counter()
        self.tenants = Counter()

    def report(self):
        if self.day != datetime.now(timezone.utc).date():
            self.reset()
        return dict(backend="tinybird", day=str(self.day), budget=self.limit,
                    remaining=self.limit-self.usage["attempts"], **self.usage)

    def charge(self, tenant, kind):
        if self.report()["remaining"] <= 0 or self.tenants[tenant] >= self.tenant_limit:
            self.usage["refused"] += 1
            raise HTTPException(429, "Telemetry request budget reached")
        self.usage["attempts"] += 1
        self.usage[kind] += 1
        self.tenants[tenant] += 1

    async def send(self, client, tenant, source=None, body=None, query=None):
        writing = source is not None
        endpoint = "/v0/events" if writing else "/v0/sql"
        options = (dict(params={"name": source, "wait": "true"}, content=body) if writing
                   else dict(json={"q": query}))
        headers = {"Authorization": "Bearer " + (self.writer if writing else self.reader),
                   "Content-Type": "application/x-ndjson" if writing else "application/json",
                   "Accept-Encoding": "identity"}
        for attempt in range(3):
            self.charge(tenant, "writes" if writing else "reads")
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
                            break
                        if writing:
                            if result.get("quarantined_rows", 0) or result.get("successful_rows", result.get("rows", -1)) != body.count(b"\n")+1:
                                break
                            self.usage["bytes_sent"] += len(body)
                            return True
                        rows = result["data"]
                        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                            break
                        self.usage["bytes_read"] += int(result.get("statistics", {}).get("bytes_read", 0))
                        return rows, len(data)
                    if response.status_code == 429:
                        self.usage["throttled"] += 1
                    elif writing or response.status_code not in (502, 503, 504):
                        break
            except (httpx.ConnectError, httpx.ConnectTimeout):
                pass
            except (httpx.HTTPError, TypeError, KeyError, ValueError, AttributeError):
                break
            if attempt < 2:
                await asyncio.sleep(0.15 * 2**attempt)
        self.usage["failures"] += 1
        raise HTTPException(503, "Tinybird temporarily unavailable")

    async def write(self, client, source, payload, tenant):
        data = await asyncio.to_thread(encode_rows, source, payload, tenant)
        if not data or len(data) > MAX_BATCH:
            raise HTTPException(413, "Normalized telemetry exceeds batch limit")
        key = (tenant, source)
        pending = self.pending.get(key)
        if pending and pending[0] + len(data) + 1 <= MAX_BATCH:
            pending[0] += len(data)+1
            pending[1].append(data)
            self.usage["combined"] += 1
        else:
            pending = [len(data), [data]]
            self.pending[key] = pending
            pending.append(asyncio.create_task(self.flush(client, key, pending)))
        return await asyncio.shield(pending[2])

    async def flush(self, client, key, pending):
        await asyncio.sleep(self.window)
        if self.pending.get(key) is pending:
            del self.pending[key]
        tenant, source = key
        async with self.writes:
            return await self.send(client, tenant, source, b"\n".join(pending[1]))

    async def query(self, client, sql, params, workspace):
        rendered = compile_query(sql, params, workspace, self.days)
        key = (workspace, hashlib.sha256(rendered.encode()).digest())
        cached = self.cache.get(key)
        if cached and cached[0] > time.monotonic():
            self.usage["hits"] += 1
            self.cache.move_to_end(key)
            return deepcopy(cached[1])
        if key not in self.flights:
            if len(self.flights) >= 12:
                raise HTTPException(429, "Investigation capacity reached")
            self.flights[key] = asyncio.create_task(self.fetch(client, key, rendered))
        else:
            self.usage["coalesced"] += 1
        return deepcopy(await asyncio.shield(self.flights[key]))

    async def fetch(self, client, key, sql):
        try:
            async with asyncio.timeout(10):
                async with self.reads:
                    rows, size = await self.send(client, key[0], query=sql)
            if self.ttl and size <= 512000:
                previous = self.cache.pop(key, None)
                self.cache_bytes -= previous[2] if previous else 0
                self.cache[key] = (time.monotonic()+self.ttl, rows, size)
                self.cache_bytes += size
                while len(self.cache) > 64 or self.cache_bytes > 2000000:
                    self.cache_bytes -= self.cache.popitem(last=False)[1][2]
            return rows
        except TimeoutError:
            raise HTTPException(503, "Telemetry query deadline exceeded") from None
        finally:
            self.flights.pop(key, None)
