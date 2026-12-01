"""Run the Node preload against Lite ingestion and disposable ClickHouse."""
import asyncio
import os
import socket
import json
import sys
import ssl
import subprocess
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

import diagnose_ingestion
import native
import setup_clickhouse as setup
from main import app

ROOT = Path(__file__).resolve().parents[1]
APP = """
const http = require("node:http");
const server = http.createServer((req, res) => {
  res.writeHead(req.url.startsWith("/fail") ? 500 : 200);
  res.end("fixture");
});
server.listen(0, "127.0.0.1", async () => {
  try {
    for (const path of ["/ok?token=private-fixture-data", "/fail"]) {
      const reply = await fetch(`http://127.0.0.1:${server.address().port}${path}`);
      await reply.text();
    }
  } finally {
    server.close();
  }
});
"""


def test_node_https_delivery_to_lite_dashboard(disposable_clickhouse, disposable_postgres, monkeypatch, tmp_path):
    admin, url, _, reader_password, writer_password = disposable_clickhouse
    setup.apply_migrations(admin, setup.discover(setup.MIGRATIONS))
    for name, password, grants in (
        ("trace_reader", reader_password, (f"SELECT ON {setup.TABLE}", f"SELECT ON {setup.VIEW}")),
        ("trace_ingest", writer_password, (f"INSERT ON {setup.TABLE}",)),
    ):
        setup.provision_user(admin, setup.ClickHouse(url, name, password), name, password, grants, "CREATE")
    key, token = "k" * 48, "t" * 48
    for name, value in {
        "TRACEFORGE_MODE": "lite", "TRACEFORGE_MULTI_USER": "1", "DATABASE_URL": disposable_postgres, "TRACEFORGE_SAMPLING_RATIO": "1",
        "TRACEFORGE_INGESTION_KEY": key, "TRACEFORGE_TOKEN": token, "CLICKHOUSE_URL": url,
        "CLICKHOUSE_READER_PASSWORD": reader_password, "CLICKHOUSE_WRITER_PASSWORD": writer_password,
        "CLICKHOUSE_DATABASE": "traceforge", "CLICKHOUSE_READER_USER": "trace_reader",
        "CLICKHOUSE_WRITER_USER": "trace_ingest",
    }.items():
        monkeypatch.setenv(name, value)

    cert, private_key = tmp_path / "localhost.pem", tmp_path / "localhost.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
         "-keyout", str(private_key), "-out", str(cert)],
        check=True, capture_output=True,
    )
    accepted = []

    async def delayed_ingestion(scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/v1/traces":
            return await app(scope, receive, send)
        headers = dict(scope["headers"])
        valid_shape = headers.get(b"authorization", b"").startswith(b"Bearer tf_")
        if len(accepted) == 2 and valid_shape:
            await asyncio.sleep(5)  # Longer than both original timeout budgets.
        request_body, response_body = bytearray(), bytearray()
        status = None

        async def capture_request():
            message = await receive()
            request_body.extend(message.get("body", b""))
            return message

        async def capture_response(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            if message["type"] == "http.response.body":
                response_body.extend(message.get("body", b""))
                if not message.get("more_body"):
                    accepted.append((scope["path"], headers, bytes(request_body), status, bytes(response_body)))
            await send(message)

        if len(accepted) == 1 and valid_shape:
            while (await capture_request()).get("more_body"):
                pass
            await capture_response({"type": "http.response.start", "status": 503,
                                    "headers": [(b"retry-after", b"0")]})
            await capture_response({"type": "http.response.body", "body": b""})
            return
        await app(scope, capture_request, capture_response)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"https://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(
            delayed_ingestion, ssl_certfile=str(cert), ssl_keyfile=str(private_key),
            access_log=False, log_level="error",
        ))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            with httpx.Client(base_url=origin, verify=ssl.create_default_context(cafile=str(cert))) as api:
                alice = {"email": "alice@example.com", "password": "delivery-test-alice"}
                bob = {"email": "bob@example.com", "password": "delivery-test-bob"}
                assert api.post("/api/v1/auth/signup", json=alice).status_code == 201
                api.cookies.clear()
                assert api.post("/api/v1/auth/login", json=alice).status_code == 200
                workspace_key = api.get("/api/v1/integrations/ingestion-key").json()["key"]
                alice_cookies = httpx.Cookies(api.cookies)
                payload, trace_ids = verify_delivery(api, admin, origin, cert, workspace_key, accepted)
                api.cookies.clear()
                assert api.post("/api/v1/auth/signup", json=bob).status_code == 201
                assert api.get("/api/v1/traces").json()["items"] == []
                assert all(api.get(f"/api/v1/traces/{trace_id}").status_code == 404 for trace_id in trace_ids)
                assert api.get("/api/v1/integrations/ingestion-key").json()["key"] != workspace_key
                api.cookies = alice_cookies
                assert api.get("/health/ingestion").status_code == 200
                headers = {"Authorization": f"Bearer {workspace_key}", "Content-Type": "application/x-protobuf"}
                assert api.post("/v1/traces", headers=headers, content=payload).status_code == 200
                assert len(api.get("/api/v1/traces").json()["items"]) == 2
                local_env = {
                    "TRACEFORGE_API_URL": origin, "TRACEFORGE_MODE": "lite", "TRACEFORGE_MULTI_USER": "1",
                    "TRACEFORGE_DSN": f"{origin}/v1/traces#{workspace_key}",
                    "TRACEFORGE_SESSION_COOKIE": api.cookies.get("__Host-traceforge-session"),
                    "CLICKHOUSE_URL": url, "CLICKHOUSE_READER_PASSWORD": reader_password,
                    "CLICKHOUSE_WRITER_PASSWORD": writer_password,
                }
                (tmp_path / ".env").write_text("".join(f"{name}={json.dumps(value)}\n"
                                                        for name, value in local_env.items()))
                with monkeypatch.context() as diagnostic:
                    diagnostic.setattr(diagnose_ingestion, "ROOT", tmp_path)
                    diagnostic.setattr(sys, "argv", ["diagnose_ingestion.py", "--live-test"])
                    diagnostic.setenv("SSL_CERT_FILE", str(cert))
                    assert diagnose_ingestion.main() == 0
                monkeypatch.setenv("CLICKHOUSE_WRITER_PASSWORD", "invalid-fixture-password")
                assert api.post("/v1/traces", headers=headers, content=b"").status_code == 200
                assert api.post("/v1/traces", headers=headers, content=payload).status_code == 503
                assert api.get("/health").status_code == 200
                ingestion_health = api.get("/health/ingestion")
                assert ingestion_health.status_code == 503
                assert ingestion_health.json()["last_storage_failure"] is not None
        finally:
            server.should_exit = True
            thread.join(timeout=5)
        assert not thread.is_alive()


def verify_delivery(api, admin, origin, cert, key, accepted):
    endpoint = origin + "/v1/traces"

    def run_node(credential, **overrides):
        environment = {k: v for k, v in os.environ.items()
                       if not k.startswith(("OTEL_", "NODE_OPTIONS"))}
        environment.update(
            TRACEFORGE_DSN=f"{endpoint}#{credential}", NODE_EXTRA_CA_CERTS=str(cert),
            OTEL_SERVICE_NAME="node-delivery-fixture", TRACEFORGE_LOG_EXPORTS="1", **overrides,
        )
        result = subprocess.run(
            ["node", "--require", str(ROOT / "runtimes/node/preload.cjs"), "-e", APP],
            env=environment, text=True, capture_output=True, timeout=25,
        )
        output = result.stdout + result.stderr
        assert credential not in output
        assert endpoint not in output
        assert result.returncode == 0, output
        return output

    assert "OTLP export failed: HTTP 401" in run_node(
        "x" * 48, OTEL_EXPORTER_OTLP_TRACES_TIMEOUT="6000", OTEL_BSP_EXPORT_TIMEOUT="7000",
    )
    assert api.get("/api/v1/traces").json()["items"] == []
    assert "storage acknowledged for 2 span(s)" in run_node(key)

    assert [entry[3] for entry in accepted] == [401, 503, 200]
    assert accepted[1][2] == accepted[2][2]
    path, headers, payload, _, response = accepted[-1]
    assert path == "/v1/traces"
    assert headers[b"content-type"] == b"application/x-protobuf"
    assert int(headers[b"content-length"]) == len(payload)
    assert headers.get(b"content-encoding", b"identity") == b"identity"
    assert b"private-fixture-data" not in payload
    assert not ExportTraceServiceResponse.FromString(response).HasField("partial_success")
    spans = [span for group in ExportTraceServiceRequest.FromString(payload).resource_spans
             for scope in group.scope_spans for span in scope.spans]
    assert len(spans) == 2
    assert all(span.name == "HTTP GET" and len(span.trace_id) == 16 and len(span.span_id) == 8
               and span.start_time_unix_nano < span.end_time_unix_nano for span in spans)
    expected = {span.trace_id.hex() for span in spans}
    assert set(admin.execute(f"SELECT TraceId FROM {setup.TABLE}", "Verify stored Node spans").splitlines()) == expected
    traces = api.get("/api/v1/traces").json()["items"]
    assert {trace["trace_id"] for trace in traces} == expected
    assert sum(trace["failed"] for trace in traces) == 1
    assert all(trace["services"] == ["node-delivery-fixture"] for trace in traces)
    for trace_id in expected:
        detail = api.get(f"/api/v1/traces/{trace_id}").json()
        assert len(detail["spans"]) == 1
        workspace = key[3:].split(".", 1)[0]
        assert detail["spans"][0]["resource"][native.WORKSPACE] == workspace
    overview = api.get("/api/v1/overview")
    assert overview.status_code == 200
    assert int(overview.json()["summary"]["traces"]) == 2
    return payload, expected
