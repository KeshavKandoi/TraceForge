"""Tinybird transport contract, plus embedded SQL dialect checks. No cloud account."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
import main
import native
import queries
import intelligence_api
import signals
import tinybird_store as tb
from test_native import batch
from test_signals import packet
from scripts.tinybird_schema import SPAN_FIELDS, SIGNAL_FIELDS


@pytest.fixture
def config(monkeypatch):
    for k in list(__import__("os").environ):
        if k.startswith("CLICKHOUSE_"):
            monkeypatch.delenv(k)
    for k,v in dict(TRACEFORGE_TOKEN="a"*48, TRACEFORGE_INGESTION_KEY="b"*48,
                    TELEMETRY_STORAGE_BACKEND="tinybird", TRACEFORGE_MODE="standard",
                    TRACEFORGE_MULTI_USER="0", TINYBIRD_READ_TOKEN="read-test",
                    TINYBIRD_WRITE_TOKEN="append-test", TINYBIRD_BATCH_MS="1").items():
        monkeypatch.setenv(k, v)


def spans():
    message = batch()
    now = time.time_ns()
    for span in message.resource_spans[0].scope_spans[0].spans:
        span.start_time_unix_nano = now
        span.end_time_unix_nano = now+5000000
        span.events[0].time_unix_nano = now
    return message.SerializeToString()


def test_independent(config, monkeypatch):
    calls = []
    async def answer(request):
        assert request.url.host == "api.ap-east-1.aws.tinybird.co"
        calls.append(request.url.path)
        if request.url.path == "/v0/events":
            assert request.headers["authorization"] == "Bearer append-test"
            assert request.url.params["wait"] == "true"
            fields = SPAN_FIELDS if request.url.params["name"] == tb.TRACES else SIGNAL_FIELDS
            for raw in request.content.splitlines():
                record = json.loads(raw)
                assert set(record) == set(fields) | {"Workspace", "EventTime"}
                assert record["Workspace"] == ""
                assert "spoofed" not in raw.decode()
            return httpx.Response(200,json={"successful_rows":len(request.content.splitlines()),"quarantined_rows":0})
        assert request.url.path == "/v0/sql"
        assert request.headers["authorization"] == "Bearer read-test"
        return httpx.Response(200, json={"data":[]})
    with TestClient(main.app) as client:
        monkeypatch.setattr(main.app.state, "client", httpx.AsyncClient(transport=httpx.MockTransport(answer)))
        headers = {"authorization":"Bearer "+"b"*48,"content-type":"application/x-protobuf"}
        for source in ["traces","logs","metrics"]:
            result = client.post("/v1/"+source, headers=headers,
                                 content=spans() if source=="traces" else packet(source))
            assert result.status_code == 200, result.status_code
        assert client.get("/health/ingestion").status_code == 200
        assert client.get("/api/v1/storage/usage").status_code == 401
        client.headers["authorization"] = "Bearer "+"a"*48
        assert client.get("/api/v1/signals").status_code == 200
        assert client.get("/api/v1/traces").status_code == 200
        assert client.get("/api/v1/storage/usage").json()["writes"] == 3
        assert len(calls) == 5


def test_sql(config):
    chdb = pytest.importorskip("chdb")
    with chdb.session.Session() as db:
        for src, fields in [(tb.TRACES,SPAN_FIELDS),(tb.SIGNALS,SIGNAL_FIELDS)]:
            cols = ", ".join(k+" "+v for k,v in fields.items())
            db.query(f"CREATE TABLE {src} (Workspace String, EventTime DateTime, {cols}) ENGINE=Memory")
            for tenant in ("team", "denied"):
                body = (native.decode_traces(spans(), tenant) if src == tb.TRACES else signals.normalize(packet("logs"),"logs",tenant))
                for line in tb.encode_rows(src,body,tenant).splitlines():
                    record = json.loads(line)
                    db.query(f"INSERT INTO {src} VALUES " + repr(tuple([record["Workspace"],record["EventTime"]]+[record[k] for k in fields])))
        def execute(sql, **args):
            rendered = tb.compile_query(sql, args, "team", 7)
            assert "otel_traces" not in rendered and "{workspace:" not in rendered
            return json.loads(str(db.query(rendered)))["data"]
        params = dict(workspace="team", trace_id="61"*16, minutes=60, bucket_ms=60000,
                      start=0, end=int(time.time()*1000)+60000, limit=12)
        for name in ("SPAN_QUERY","GRAPH_QUERY","REMOTE_DEPENDENCIES_QUERY","OVERVIEW_QUERY",
                     "OVERVIEW_TRENDS_QUERY","OVERVIEW_SERVICES_QUERY","OVERVIEW_OPERATIONS_QUERY","LITE_METRICS_QUERY"):
            rows = execute(getattr(queries,name), **params)
            if name=="SPAN_QUERY":
                assert len(rows)==1 and rows[0]["resource"][native.WORKSPACE]=="team"
        execute(intelligence_api.FEATURE_QUERY, **params)
        execute(intelligence_api.GRAPH_SPAN_QUERY, **params)
        sql, args = queries.trace_search(60,10,None,None,None,None,0,workspace="team")
        assert len(execute(sql,**args))==1
        from types import SimpleNamespace
        async def run(req, sql, **args):
            return execute(sql,**args)
        req=SimpleNamespace(state=SimpleNamespace(workspace="team"))
        assert len(asyncio.run(signals.explore(req,run,"",0)))==1


def test_filters(config):
    sql, args = queries.trace_search(60,10,"a' OR 1=1 --",None,None,None,0,workspace="team")
    assert "OR 1=1" not in tb.compile_query(sql,args,"team",7)
    with pytest.raises(ValueError):
        tb.compile_query(sql,args,"other",7)


def test_coalescing(config):
    store = tb.Tinybird()
    calls = []
    async def answer(request):
        calls.append(request.url.path)
        await asyncio.sleep(0.01)
        if request.url.path == "/v0/events":
            assert request.content.count(b"\n")==1
            return httpx.Response(200,json={"successful_rows":2})
        return httpx.Response(200,json={"data":[dict(n=1)]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            async def read(tenant):
                return await store.query(client,"SELECT 1 FROM otel_traces LIMIT 1",{},tenant)
            a,b=await asyncio.gather(read("a"),read("a"))
            a[0]["n"]=2
            assert b==await read("a")==[dict(n=1)]
            await read("b")
            body=signals.normalize(packet("logs"),"logs","a")
            second = body.replace(b"TimeoutError", b"RuntimeError")
            assert second != body
            await asyncio.gather(store.write(client,tb.SIGNALS,body,"a"),
                                 store.write(client,tb.SIGNALS,second,"a"))
            await store.write(client,tb.SIGNALS,body,"a")
            assert store.report()["replays"] == 1
            assert store.buffered_bytes == store.batches == 0
            assert len(calls)==3
    asyncio.run(run())


def test_quarantine_and_budget(config):
    store=tb.Tinybird()
    store.limit=2
    store.write_reserve=0
    async def answer(request):
        if request.url.path.endswith("sql"):
            return httpx.Response(429)
        return httpx.Response(200,json={"successful_rows":0,"quarantined_rows":1})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            with pytest.raises(HTTPException) as exc:
                await store.write(client,tb.SIGNALS,signals.normalize(packet("logs"),"logs","a"),"a")
            assert exc.value.status_code==503
            with pytest.raises(HTTPException) as exc:
                await store.query(client,"SELECT 1 FROM otel_traces",{},"a")
            assert exc.value.status_code==429 and store.report()["remaining"]==0
    asyncio.run(run())


def test_pressure_cancellation_and_retry_after(config):
    store = tb.Tinybird()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def answer(request):
        calls.append(request.url.path)
        if request.url.path.endswith("sql"):
            return httpx.Response(429, headers={"Retry-After": "60"})
        started.set()
        await release.wait()
        return httpx.Response(200, json={"successful_rows": 1})

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            body = signals.normalize(packet("logs"), "logs", "a")
            task = asyncio.create_task(store.write(client, tb.SIGNALS, body, "a"))
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            store.buffered_bytes += 16_000_000
            with pytest.raises(HTTPException) as exc:
                await store.write(client, tb.SIGNALS, body, "b")
            assert exc.value.status_code == 429
            store.buffered_bytes -= 16_000_000
            release.set()
            await store.write(client, tb.SIGNALS, body, "a")
            assert not store.in_progress and store.buffered_bytes == 0
            for tenant in ("a", "b"):
                with pytest.raises(HTTPException) as limited:
                    await store.query(client, "SELECT 1 FROM otel_traces", {}, tenant)
                assert limited.value.status_code == 429
            assert len(calls) == 2

    asyncio.run(exercise())


def test_otlp_signal_quota_error(config, monkeypatch):
    with TestClient(main.app) as client:
        store = main.app.state.tinybird
        store.limit = 0
        key = __import__("os").environ["TRACEFORGE_INGESTION_KEY"]
        response = client.post("/v1/metrics", content=packet("metrics"), headers={
            "Authorization": "Bearer " + key, "Content-Type": "application/x-protobuf"})
        assert response.status_code == 429
        assert response.headers["Retry-After"]
        assert "protobuf" in response.headers["content-type"]


def test_probe_against_embedded_sql(config, monkeypatch):
    """Exercise the probe's actual HTTP form, OTLP, cross-tenant predicates and JSON results offline."""
    from types import SimpleNamespace
    from urllib.parse import parse_qs
    from scripts import smoke_tinybird

    chdb = pytest.importorskip("chdb")
    fields = {tb.TRACES: SPAN_FIELDS, tb.SIGNALS: SIGNAL_FIELDS}
    with chdb.session.Session() as db:
        for table, mapping in fields.items():
            columns = ", ".join(name+" "+kind for name, kind in mapping.items())
            db.query(f"CREATE TABLE {table} (Workspace String, EventTime DateTime, {columns}) ENGINE=Memory")

        async def answer(request):
            if request.url.path.endswith("events"):
                assert request.headers["authorization"] == "Bearer " + __import__("os").environ["TINYBIRD_WRITE_TOKEN"]
                name = request.url.params["name"]
                lines = request.content.splitlines()
                for raw in lines:
                    row = json.loads(raw)
                    values = (row["Workspace"], row["EventTime"], *(row[key] for key in fields[name]))
                    db.query(f"INSERT INTO {name} VALUES " + repr(values))
                return httpx.Response(200, json={"successful_rows": len(lines)})
            assert request.headers["authorization"] == "Bearer " + __import__("os").environ["TINYBIRD_READ_TOKEN"]
            sql = parse_qs(request.content.decode())["q"][0]
            return httpx.Response(200, json=json.loads(str(db.query(sql))))

        client = httpx.AsyncClient
        monkeypatch.setattr(httpx, "AsyncClient", lambda **args: client(transport=httpx.MockTransport(answer), **args))
        asyncio.run(smoke_tinybird.run(SimpleNamespace(read_only=False, approved_write=True)))


def test_daily_workload(config, monkeypatch):
    """UTC day, three tabs per workspace, half-hour reads and hourly exports."""
    from types import SimpleNamespace
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("TRACEFORGE_MULTI_USER", "1")
    store = tb.Tinybird()
    now = 0
    from datetime import datetime

    class Clock:
        @staticmethod
        def now(zone):
            return datetime.fromtimestamp(1893456000 + now, zone)

    monkeypatch.setattr(tb, "datetime", Clock)
    store.reset()
    monkeypatch.setattr(tb, "time", SimpleNamespace(monotonic=lambda: now))
    attempts = 0

    async def answer(req):
        nonlocal attempts
        attempts += 1
        if req.url.path.endswith("sql") and attempts in (1, 3, 7):
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"data": [{"n": 1}], "successful_rows": len(req.content.splitlines())})

    async def run():
        nonlocal now
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            store.window = 0
            for tick in range(48):
                for tenant in ("a", "b", "c"):
                    assert await store.admit_cycle(tenant, 1800, False)
                    assert not await store.admit_cycle(tenant, 1800, False)
                    for sql in ("SELECT 1 FROM otel_traces", "SELECT 2 FROM otel_traces"):
                        for retry in range(2):
                            try:
                                await asyncio.gather(*(store.query(client, sql, {}, tenant) for _ in range(3)))
                                break
                            except HTTPException as error:
                                assert retry == 0 and error.status_code == 429
                                now += 1
                    if tick % 2 == 0:
                        await store.write(client, tb.TRACES, native.decode_traces(spans(), tenant), tenant)
                        await asyncio.gather(*(store.write(client, tb.SIGNALS,
                            signals.normalize(packet(kind), kind, tenant), tenant) for kind in ("logs", "metrics")))
                if tick < 47:
                    now += 1800
            assert attempts == store.report()["attempts"] == 435
            assert store.usage["coalesced"] >= 576
            while store.tenants["a"] < store.ceilings("reads")[1]:
                store.charge("a", "reads")
            with pytest.raises(HTTPException):
                store.charge("a", "reads")
            while store.usage["attempts"] < store.ceilings("reads")[0]:
                store.charge("b", "reads")
            with pytest.raises(HTTPException):
                store.charge("c", "reads")
            for _ in range(300):
                await store.send(client, "c", tb.TRACES, b"{}")
            with pytest.raises(HTTPException):
                await store.send(client, "c", tb.TRACES, b"{}")
            assert store.report()["attempts"] == 900
            now = 86400
            assert store.report()["remaining"] == 900
            assert not store.tenants
    asyncio.run(run())


@pytest.mark.skipif(not __import__("os").getenv("TF_DISPOSABLE_PG"), reason="Needs local PostgreSQL")
def test_rotation_and_delivery(config, monkeypatch):
    import os
    import secrets
    monkeypatch.setenv("DATABASE_URL", os.environ["TF_DISPOSABLE_PG"])
    monkeypatch.setenv("TRACEFORGE_MULTI_USER", "1")
    status = "/api/v1/ingestion/status"
    key_path = "/api/v1/integrations/ingestion-key"
    fail = False

    async def answer(req):
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json={"successful_rows": len(req.content.splitlines()), "data": []})

    with TestClient(main.app, base_url="https://testserver") as a:
        b = TestClient(main.app, base_url="https://testserver")
        monkeypatch.setattr(main.app.state, "client", httpx.AsyncClient(transport=httpx.MockTransport(answer)))
        keys = []
        for client in (a, b):
            login = dict(email=secrets.token_hex(8)+"@test.local", password=secrets.token_hex(16))
            assert client.post("/api/v1/auth/signup", json=dict(login, username="tester")).status_code == 201
            assert client.post("/api/v1/auth/login", json=login).status_code == 200
            keys.append(client.get(key_path).json()["key"])
            assert client.get(status).json()["status"] == "unknown"
        replacement = a.post("/api/v1/integrations/rotate", json={}).json()["key"]
        assert replacement != keys[0] and b.get(key_path).json()["key"] == keys[1]

        metric_export = packet("metrics")
        def export(key, kind):
            return a.post("/v1/"+kind, headers={"Authorization":"Bearer "+key,
                "Content-Type":"application/x-protobuf"}, content=spans() if kind=="traces" else metric_export if kind=="metrics" else packet(kind))
        assert export(keys[0],"traces").status_code == 401
        for kind in ("traces","logs","metrics"):
            assert export(replacement,kind).status_code == 200
            assert a.get(status).json()["status"] == "acknowledged"
            assert b.get(status).json()["status"] == "unknown"
        # A replacement worker can suppress the same normalized payload via PostgreSQL.
        previous_store = main.app.state.tinybird
        other_store = tb.Tinybird()
        assert other_store.shared
        monkeypatch.setattr(main.app.state, "tinybird", other_store)
        assert export(replacement,"metrics").status_code == 200
        assert not other_store.usage["writes"]
        monkeypatch.setattr(main.app.state, "tinybird", previous_store)
        for member, spent in ((a, 3), (b, 0)):
            quota = member.get("/api/v1/storage/usage").json()
            assert quota["attempts"] == spent and quota["budget"] == 450
            assert 0 < quota["read_remaining"] <= 300
        assert b.get("/api/v1/traces").json()["items"] == []
        assert b.get("/api/v1/signals").status_code == 200
        assert a.get("/api/v1/storage/usage").json()["attempts"] == 3
        fail = True
        assert export(keys[1],"logs").status_code == 503
        assert b.get(status).json()["status"] == "failed"
        assert a.get(status).json()["status"] == "acknowledged"
        workspace = replacement[3:].split(".")[0]
        main.app.state.delivery[workspace] = (time.time()-3601,True)
        assert a.get(status).json()["status"] == "stale"


def test_abandoned_query_is_cancelled(config):
    async def run():
        started = asyncio.Event()
        cancelled = asyncio.Event()
        store = tb.Tinybird()

        async def hang(req):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        async with httpx.AsyncClient(transport=httpx.MockTransport(hang)) as client:
            async def read():
                return await store.query(client, "SELECT 1 FROM otel_traces", {}, "a")
            first = asyncio.create_task(read())
            await asyncio.wait_for(started.wait(), 1)
            second = asyncio.create_task(read())
            await asyncio.sleep(0)
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            assert not cancelled.is_set()
            second.cancel()
            await asyncio.gather(second, return_exceptions=True)
            await asyncio.wait_for(cancelled.wait(), 1)
            assert not store.waiters and not store.flights
    asyncio.run(run())


def test_smoke_probe_diagnostics(config, monkeypatch, capsys):
    """Offline reproduction of ValueError diagnostic reporting and secret redaction."""
    from types import SimpleNamespace
    from scripts import smoke_tinybird

    real_client = httpx.AsyncClient

    # 1. Missing rows after 6 acknowledged writes -> row_count failure + inconclusive isolation
    async def missing_rows(request):
        if request.url.path.endswith("events"):
            return httpx.Response(200, json={"successful_rows": len(request.content.splitlines())})
        return httpx.Response(200, json={"data": []})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **args: real_client(transport=httpx.MockTransport(missing_rows), **args))
    with pytest.raises(ValueError):
        asyncio.run(smoke_tinybird.run(SimpleNamespace(read_only=False, approved_write="traceforge_prod")))
    out = capsys.readouterr().out
    assert "preflight.spans expected=0 actual=0" in out
    assert "write.workspace1.trace acknowledged=yes" in out
    assert "write.workspace2.metric acknowledged=yes" in out
    assert "workspace1.spans expected=1 actual=0 matching=0 foreign=0" in out
    assert "FAIL stage=row_count.workspace1.spans error=ValueError" in out
    assert "Writes acknowledged: 6/6 | Workspace isolation: inconclusive | HTTP attempts: 9" in out
    assert "read-test" not in out and "append-test" not in out and "Authorization" not in out

    # 2. Foreign marker leaked across workspaces -> workspace_isolation failure
    seen_markers = []

    async def leaked_marker(request):
        if request.url.path.endswith("events"):
            for raw in request.content.splitlines():
                row = json.loads(raw)
                if "TraceId" in row and row["TraceId"] not in seen_markers:
                    seen_markers.append(row["TraceId"])
            return httpx.Response(200, json={"successful_rows": len(request.content.splitlines())})
        from urllib.parse import parse_qs
        sql = parse_qs(request.content.decode())["q"][0]
        if "LIMIT 0" in sql:
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [{"marker": seen_markers[1]}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **args: real_client(transport=httpx.MockTransport(leaked_marker), **args))
    with pytest.raises(ValueError):
        asyncio.run(smoke_tinybird.run(SimpleNamespace(read_only=False, approved_write="traceforge_prod")))
    out = capsys.readouterr().out
    assert "workspace1.spans expected=1 actual=1 matching=0 foreign=1" in out
    assert "FAIL stage=workspace_isolation.workspace1.spans error=ValueError" in out
    assert "Writes acknowledged: 6/6 | Workspace isolation: failed | HTTP attempts: 9" in out

    # 3. Read-only mode reports 2 attempts and no writes
    async def read_only(request):
        assert request.url.path.endswith("sql")
        return httpx.Response(200, json={"data": []})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **args: real_client(transport=httpx.MockTransport(read_only), **args))
    asyncio.run(smoke_tinybird.run(SimpleNamespace(read_only=True, approved_write=None)))
    out = capsys.readouterr().out
    assert "PASS both authenticated reads" in out
    assert "Writes acknowledged: 0/0 | Workspace isolation: not checked | HTTP attempts: 2" in out

    # 4. Read-only --diagnose-existing against embedded ClickHouse with pre-populated smoke rows (zero writes)
    from urllib.parse import parse_qs
    chdb = pytest.importorskip("chdb")
    fields = {tb.TRACES: SPAN_FIELDS, tb.SIGNALS: SIGNAL_FIELDS}
    with chdb.session.Session() as db:
        for table, mapping in fields.items():
            columns = ", ".join(name + " " + kind for name, kind in mapping.items())
            db.query(f"CREATE TABLE {table} (Workspace String, EventTime DateTime, {columns}) ENGINE=Memory")
        ws_a, ws_b = "smoke-aaaa1111222233334444", "smoke-bbbb5555666677778888"
        mark_a, mark_b = "11" * 16, "22" * 16
        for tenant, marker in ((ws_a, mark_a), (ws_b, mark_b)):
            for src, payload in smoke_tinybird.samples(tenant, marker):
                row = json.loads(tb.encode_rows(src, payload, tenant))
                vals = (row["Workspace"], row["EventTime"], *(row[k] for k in fields[src]))
                db.query(f"INSERT INTO {src} VALUES " + repr(vals))

        async def diag_answer(request):
            assert request.url.path.endswith("sql")
            sql = parse_qs(request.content.decode())["q"][0]
            return httpx.Response(200, json=json.loads(str(db.query(sql))))

        monkeypatch.setattr(httpx, "AsyncClient", lambda **args: real_client(transport=httpx.MockTransport(diag_answer), **args))
        monkeypatch.delenv("TINYBIRD_WRITE_TOKEN", raising=False)
        asyncio.run(smoke_tinybird.run(SimpleNamespace(read_only=False, diagnose_existing=True, approved_write=None)))
        out = capsys.readouterr().out
        assert "raw.spans count=2 within_retention=2" in out
        assert "raw.signals count=4 within_retention=4" in out
        assert "DIAGNOSIS: all existing synthetic rows match compile_query, retention, and workspace isolation" in out
        assert "Writes acknowledged: 0/0 | Workspace isolation: passed | HTTP attempts: 6" in out
        assert ws_a not in out and mark_a not in out and "read-test" not in out
