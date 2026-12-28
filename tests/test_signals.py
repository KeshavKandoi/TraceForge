import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from main import app
from signals import TYPES, normalize


def packet(kind):
    message = TYPES[kind]()
    resource = getattr(message, "resource_" + kind).add()
    resource.resource.attributes.add(key="service.name").value.string_value = "checkout"
    resource.resource.attributes.add(key="traceforge.workspace_id").value.string_value = "other"
    scope = getattr(resource, "scope_" + kind).add()
    if kind == "logs":
        record = scope.log_records.add(trace_id=b"x"*16, severity_number=17)
        record.body.string_value = "private"
        record.attributes.add(key="exception.type").value.string_value = "TimeoutError"
    else:
        scope.metrics.add(name="cpu").gauge.data_points.add(as_double=0.9, time_unix_nano=time.time_ns())
    return message.SerializeToString()


def test_limits():
    with pytest.raises(ValueError):
        normalize(packet("logs") * 1001, "logs", "tenant")
    row = json.loads(normalize(packet("logs"), "logs", "tenant"))
    assert row["Workspace"] == "tenant" and "private" not in str(row)
    assert row["Label"] == "TimeoutError"


@pytest.mark.parametrize("mode", ["standard", "lite"])
def test_signals(monkeypatch, mode):
    monkeypatch.setenv("TRACEFORGE_TOKEN", "a"*48)
    monkeypatch.setenv("TRACEFORGE_INGESTION_KEY", "b"*48)
    monkeypatch.setenv("CLICKHOUSE_URL", "http://localhost:8123")
    monkeypatch.setenv("CLICKHOUSE_WRITER_PASSWORD", "c"*48)
    with TestClient(app) as client:
        app.state.mode = mode
        async def post(url, **kw):
            if "query" in kw["params"]:
                assert json.loads(kw["content"])["Workspace"] == ""
                return httpx.Response(200)
            assert kw["params"]["param_tenant"] == ""
            assert ("otel_traces_lite_read" in kw["content"]) == (mode == "lite")
            return httpx.Response(200, request=httpx.Request("POST", url), json={"data": []})
        monkeypatch.setattr(app.state.client, "post", post)
        for kind in TYPES:
            path = "/v1/" + kind
            assert client.post(path).status_code == 401
            headers = {"authorization": "Bearer "+"b"*48, "content-type": "application/x-protobuf"}
            assert client.post(path, headers=headers, content=packet(kind)).status_code == 200
            assert client.post(path, headers=headers, content=b"x"*262145).status_code == 413
        assert client.get("/api/v1/signals").status_code == 401
        assert client.get("/api/v1/signals?trace_id="+"a"*32, headers={"authorization":"Bearer "+"a"*48}).status_code == 200


def test_embedded():
    chdb = pytest.importorskip("chdb")
    import signals
    import asyncio
    with chdb.session.Session() as db:
        db.query(Path("infrastructure/clickhouse/migrations/002_signals.sql").read_text())
        for kind in TYPES:
            for tenant in ("mine", "other"):
                row = json.loads(normalize(packet(kind), kind, tenant))
                db.query("INSERT INTO tf_signals VALUES " + repr(tuple(row.values())))
        async def query(request, sql, **params):
            return json.loads(str(db.query(sql.replace("{tenant:String}", "'mine'").replace("{severity:UInt8}", "0"), "JSON")))["data"]
        from types import SimpleNamespace
        req = SimpleNamespace(state=SimpleNamespace(workspace="mine"))
        rows = asyncio.run(signals.explore(req, query, "", 0))
        assert len(rows) == 2 and all(int(row["samples"]) == 1 for row in rows)
        db.query("CREATE TABLE otel_traces (Timestamp DateTime64(9,'UTC'),ServiceName String,TraceId String,ResourceAttributes Map(String,String)) ENGINE=Memory")
        db.query("CREATE VIEW otel_traces_lite_read AS SELECT *, ResourceAttributes['traceforge.workspace_id'] AS WorkspaceId FROM otel_traces")
        db.query("INSERT INTO otel_traces VALUES (now(),'checkout','" + "78"*16 + "',map('traceforge.workspace_id','mine'))")
        for lite in (True, False):
            async def related(request, sql, **params):
                if lite:
                    sql = sql.replace("otel_traces", "otel_traces_lite_read").replace("ResourceAttributes['traceforge.workspace_id']", "WorkspaceId")
                return await query(request, sql.replace("{selected:String}", "'"+params["selected"]+"'"), **params)
            assert len(asyncio.run(signals.explore(req, related, "78"*16, 0))) == 2
            assert not asyncio.run(signals.explore(req, related, "00"*16, 0))


def test_sdk(monkeypatch):
    import os
    import subprocess
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    sdk = os.getenv("TF_SDK_PYTHON")
    if not sdk:
        pytest.skip("Set TF_SDK_PYTHON to isolated exporter interpreter")
    monkeypatch.setenv("TRACEFORGE_TOKEN", "a"*48)
    monkeypatch.setenv("TRACEFORGE_INGESTION_KEY", "b"*48)
    monkeypatch.setenv("CLICKHOUSE_URL", "http://localhost:8123")
    monkeypatch.setenv("CLICKHOUSE_WRITER_PASSWORD", "c"*48)
    rows = []
    with TestClient(app) as client:
        async def post(url, **kw):
            rows.extend(json.loads(line) for line in kw["content"].splitlines())
            return httpx.Response(200)
        monkeypatch.setattr(app.state.client, "post", post)

        class Relay(BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers["content-length"]))
                res = client.post(self.path, headers=dict(self.headers), content=data)
                self.send_response(res.status_code)
                self.end_headers()
                self.wfile.write(res.content)

        with HTTPServer(("127.0.0.1", 0), Relay) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                trace = subprocess.check_output([sdk, "scripts/export_signals.py"], timeout=15,
                    env={"TF_TEST_ENDPOINT": f"http://127.0.0.1:{server.server_port}", "TF_TEST_KEY": "b"*48}, text=True).strip()
            finally:
                server.shutdown()
                worker.join()
        assert any(row["Label"] == "ZeroDivisionError" and row["Trace"] == trace for row in rows)
        assert any(row["Label"] == "worker.failures" and row["Reading"] == 1 for row in rows)
        assert "private diagnostic" not in str(rows)


def test_histogram_and_bad_samples():
    request = TYPES["metrics"]()
    metric = request.resource_metrics.add().scope_metrics.add().metrics.add(name="http.duration")
    sample = metric.histogram.data_points.add(count=2, sum=1.5, time_unix_nano=time.time_ns())
    body = normalize(request.SerializeToString(), "metrics", "x")
    assert [json.loads(line)["Reading"] for line in body.splitlines()] == [2, 1.5]
    sample.sum = float("inf")
    with pytest.raises(ValueError):
        normalize(request.SerializeToString(), "metrics", "x")
