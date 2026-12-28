"""Use an embedded ClickHouse SQL engine. Substitute OTLP collector transport only."""
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_native import batch
import native
import main


@pytest.mark.parametrize("mode", ["lite", "standard"])
def test_roundtrip(monkeypatch, mode):
    chdb = pytest.importorskip("chdb")
    for key, value in {
        "TRACEFORGE_TOKEN": "a"*48, "TRACEFORGE_INGESTION_KEY": "b"*48,
        "TRACEFORGE_MODE": mode, "TRACEFORGE_MULTI_USER": "0",
        "CLICKHOUSE_URL": "http://localhost:8123", "CLICKHOUSE_WRITER_PASSWORD": "c"*48,
        "CLICKHOUSE_READER_PASSWORD": "d"*48,
    }.items():
        monkeypatch.setenv(key, value)
    with chdb.session.Session() as db, TestClient(main.app) as client:
        schema = Path("infrastructure/clickhouse/migrations/001_lite_traces.sql").read_text()
        table = "otel_traces_lite" if mode == "lite" else "otel_traces"
        for statement in schema.replace("otel_traces_lite", table).split(";"):
            if statement.strip():
                db.query(statement)
        async def post(url, **kw):
            payload = kw["content"]
            if isinstance(payload, str):
                sql = payload.replace("{trace_id:String}", "'" + kw["params"]["param_trace_id"] + "'")
                sql = sql.replace("{workspace:String}", "''")
                return httpx.Response(200, request=httpx.Request("POST", url), content=bytes(db.query(sql, "JSON").bytes()))
            if mode == "standard":
                payload = native.decode_traces(payload, "")
            db.query("INSERT INTO " + table + " FORMAT JSONEachRow\n" + payload.decode() + "\n")
            return httpx.Response(200)
        monkeypatch.setattr(main.app.state.client, "post", post)
        message = batch()
        stamp = time.time_ns()
        for span in message.resource_spans[0].scope_spans[0].spans:
            span.status.code = 2
            span.start_time_unix_nano = stamp
            span.end_time_unix_nano = stamp + 100000
            span.events[0].time_unix_nano = stamp
            span.events[0].attributes.add(key="exception.type").value.string_value = "TimeoutError"
        response = client.post("/v1/traces", content=message.SerializeToString(), headers={
            "authorization":"Bearer "+"b"*48, "content-type":"application/x-protobuf"})
        assert response.status_code == 200
        result = client.get("/api/v1/traces/" + "61"*16, headers={"authorization":"Bearer "+"a"*48})
        assert result.status_code == 200
        assert "TimeoutError" in str(result.json()["evidence"])
