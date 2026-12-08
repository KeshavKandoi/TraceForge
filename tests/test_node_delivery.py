"""Run the Node preload against Lite ingestion and disposable ClickHouse."""
import asyncio
import os
import re
import socket
import json
import sys
import ssl
import subprocess
import threading
import time
from pathlib import Path

import httpx
import psycopg
import pytest
import uvicorn
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

import accounts
import diagnose_ingestion
import native
import setup_clickhouse as setup
from main import app

ROOT = Path(__file__).resolve().parents[1]
APP = r"""
const http = require("node:http");
const { connect } = require("node:net");
const server = http.createServer(async (req, res) => {
  if (req.url.startsWith("/parent")) {
    const result = await fetch(`http://127.0.0.1:${server.address().port}${req.url.slice(7)}`);
    res.writeHead(result.status);
    res.end(await result.text());
    return;
  }
  res.writeHead(req.url.startsWith("/fail") ? 500 : 200);
  res.end("fixture");
});
server.listen(0, "127.0.0.1", async () => {
  try {
    for (const path of ["/ok?token=private-fixture-data", "/fail"]) {
      await new Promise((resolve, reject) => {
        const socket = connect(server.address().port, "127.0.0.1", () => {
          socket.write(`GET /parent${path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n`);
        });
        socket.on("error", reject);
        socket.on("end", resolve);
        socket.resume();
      });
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
                assert api.get("/api/v1/auth/session").status_code == 401
                assert api.post("/api/v1/auth/login", json=alice).status_code == 200
                workspace_key = api.get("/api/v1/integrations/ingestion-key").json()["key"]
                alice_cookies = httpx.Cookies(api.cookies)
                assert api.get("/api/v1/integrations/status").json()["connected"] is False
                payload, trace_ids = verify_delivery(api, admin, origin, cert, workspace_key, accepted)
                investigation = f"/api/v1/intelligence/traces/{next(iter(trace_ids))}/analyze"
                analysis = api.post(investigation)
                assert analysis.status_code == 200, analysis.text
                assert analysis.json()["model"]["state"] == "insufficient_data"
                cached_analysis = investigation.removesuffix("/analyze") + "/analysis"
                assert api.get(cached_analysis).json()["trace_id"] == analysis.json()["trace_id"]
                intelligence = api.get("/api/v1/intelligence/overview")
                assert intelligence.status_code == 200, intelligence.text
                assert intelligence.json()["summary"]["retained_traces"] == 2
                assert int(api.get("/api/v1/integrations/status").json()["latest_span_start_ms"]) > 0
                api.cookies.clear()
                assert api.post("/api/v1/auth/signup", json=bob).status_code == 201
                assert api.get("/api/v1/auth/session").status_code == 401
                assert api.post("/api/v1/auth/login", json=bob).status_code == 200
                assert api.post(investigation).status_code == 404
                assert api.get(cached_analysis).status_code == 404
                assert api.get("/api/v1/intelligence/overview").json()["summary"]["retained_traces"] == 0
                assert api.get("/api/v1/traces").json()["items"] == []
                assert api.get("/api/v1/overview").json()["trend"] == []
                assert api.get("/api/v1/overview").json()["services"] == []
                assert api.get("/api/v1/integrations/status").json()["connected"] is False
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
                if os.getenv("TRACEFORGE_TEST_PYTHON_BIN"):
                    verify_python_artifact(api, admin, origin, cert, workspace_key, tmp_path, accepted)
                if project := os.getenv("TRACEFORGE_TEST_NODE_PROJECT"):
                    verify_three_service_timing(api, origin, cert, workspace_key, project)
                history = ExportTraceServiceRequest.FromString(payload)
                scope = history.resource_spans[0].scope_spans[0]
                template = type(scope.spans[0])()
                template.CopyFrom(scope.spans[0])
                del scope.spans[:]
                for index in range(45):
                    stored = scope.spans.add()
                    stored.CopyFrom(template)
                    stored.trace_id = (index+1).to_bytes(16, "big")
                    stored.start_time_unix_nano = time.time_ns() - (7200 + index) * 10**9
                    stored.end_time_unix_nano = stored.start_time_unix_nano + (index%4+1) * 10**6
                assert api.post("/v1/traces", headers=headers, content=history.SerializeToString()).status_code == 200
                query_statistics = []

                async def capture_query_statistics(response):
                    if b"maxIf" in response.request.content and b"AS database_ms" in response.request.content:
                        await response.aread()
                        query_statistics.append(response.json()["statistics"])

                app.state.client.event_hooks["response"].append(capture_query_statistics)
                try:
                    trained = api.get("/api/v1/intelligence/overview?days=8")
                finally:
                    app.state.client.event_hooks["response"].remove(capture_query_statistics)
                assert len(query_statistics) == 2
                print("Intelligence fixture query costs", json.dumps({
                    "route_ms": round(trained.elapsed.total_seconds()*1000, 2), "queries": query_statistics,
                }))
                assert trained.status_code == 200, trained.text
                assert trained.json()["model"]["state"] == "ready"
                assert trained.json()["model"]["samples"] == 45
                assert api.get("/api/v1/intelligence/models/status").json()["samples"] == 45
                with httpx.Client(base_url=origin, verify=ssl.create_default_context(cafile=str(cert))) as guest:
                    assert guest.get("/api/v1/intelligence/overview").status_code == 401
                with monkeypatch.context() as disabled:
                    disabled.setenv("TRACEFORGE_INTELLIGENCE", "0")
                    assert api.get("/api/v1/intelligence/overview").status_code == 404
                    assert api.get("/api/v1/traces").status_code == 200
                monkeypatch.setenv("CLICKHOUSE_WRITER_PASSWORD", "invalid-fixture-password")
                assert api.post("/v1/traces", headers=headers, content=b"").status_code == 200
                assert api.post("/v1/traces", headers=headers, content=payload).status_code == 503
                assert api.get("/health").status_code == 200
                ingestion_health = api.get("/health/ingestion")
                assert ingestion_health.status_code == 503
                assert ingestion_health.json()["last_storage_failure"] is not None
                monkeypatch.setenv("CLICKHOUSE_WRITER_PASSWORD", writer_password)
                recovered = api.post("/v1/traces", headers=headers, content=payload)
                assert recovered.status_code == 200
                assert int(recovered.headers["X-TraceForge-Stored-Spans"]) > 0
                assert all(api.get(f"/api/v1/traces/{trace_id}").status_code == 200 for trace_id in trace_ids)

                verify_installed_doctors(api, origin, cert, workspace_key, tmp_path)

                digest = accounts.session_digest(api.cookies[accounts.COOKIE])
                with psycopg.connect(disposable_postgres) as conn:
                    conn.execute(
                        "UPDATE traceforge_sessions SET expires_at = now() - interval '1 second' WHERE digest = %s",
                        (digest,),
                    )
                assert api.get("/api/v1/auth/session").status_code == 401
                assert api.get("/api/v1/traces").status_code == 401
                assert api.get(cached_analysis).status_code == 401
                assert api.post("/api/v1/auth/login", json=alice).status_code == 200
                with httpx.Client(base_url=origin, verify=ssl.create_default_context(cafile=str(cert))) as earlier:
                    earlier.cookies.update(api.cookies)
                    assert earlier.get("/api/v1/auth/session").status_code == 200
                    new_password = "fixture-new-account-secret"
                    assert api.post("/api/v1/auth/password", json={
                        "current_password": alice["password"], "new_password": new_password,
                    }).status_code == 200
                    assert api.get("/api/v1/auth/session").status_code == 200
                    assert earlier.get("/api/v1/auth/session").status_code == 401
                    assert earlier.post("/api/v1/auth/login", json=alice).status_code == 401
                    assert earlier.post("/api/v1/auth/login", json={
                        **alice, "password": new_password,
                    }).status_code == 200
        finally:
            server.should_exit = True
            thread.join(timeout=5)
        assert not thread.is_alive()


def verify_installed_doctors(api, origin, cert, key, tmp_path):
    commands = {}
    if directory := os.getenv("TRACEFORGE_TEST_PYTHON_BIN"):
        commands["python"] = [str(Path(directory) / "traceforge")]
    if project := os.getenv("TRACEFORGE_TEST_NODE_PROJECT"):
        package = Path(project) / "node_modules/@traceforge-cloud/node"
        doctor = json.loads((package / "package.json").read_text())["bin"]["traceforge"]
        commands["node"] = ["node", str(package / doctor)]
    for runtime, command in commands.items():
        service = f"fixture-doctor-{runtime}"
        env = {
            name: value for name, value in os.environ.items()
            if name != "NODE_OPTIONS" and not name.startswith(("TRACEFORGE_", "OTEL_"))
        }
        env.update({
            "TRACEFORGE_DSN": f"{origin}/v1/traces#{key}", "OTEL_SERVICE_NAME": service,
            "NODE_EXTRA_CA_CERTS": str(cert), "SSL_CERT_FILE": str(cert),
        })
        result = subprocess.run(
            [*command, "doctor", "--send"], env=env, cwd=tmp_path,
            capture_output=True, text=True, timeout=20,
        )
        assert key not in result.stderr + result.stdout
        assert result.returncode == 0, result.stderr
        assert "storage acknowledged" in result.stdout.lower()
        trace_id = re.search(r"diagnostic trace ([a-f0-9]{32})", result.stdout).group(1)
        detail = api.get(f"/api/v1/traces/{trace_id}")
        assert detail.status_code == 200
        span, = detail.json()["spans"]
        assert span["service"] == service
        assert span["operation"] == "traceforge.diagnostic"


def verify_delivery(api, admin, origin, cert, key, accepted):
    endpoint = origin + "/v1/traces"
    project = os.getenv("TRACEFORGE_TEST_NODE_PROJECT")
    preload = "@traceforge-cloud/node" if project else str(ROOT / "runtimes/node/preload.cjs")

    def run_node(credential, *, esm=False, **overrides):
        environment = {k: v for k, v in os.environ.items()
                       if not k.startswith(("OTEL_", "NODE_OPTIONS"))}
        environment.update(
            TRACEFORGE_DSN=f"{endpoint}#{credential}", NODE_EXTRA_CA_CERTS=str(cert),
            OTEL_SERVICE_NAME="node-delivery-fixture", TRACEFORGE_LOG_EXPORTS="1", **overrides,
        )
        environment["NODE_OPTIONS"] = f'--require="{preload}"'
        command = ["node", "-e", APP]
        if esm:
            source = APP.replace('const http = require("node:http");', 'import http from "node:http";').replace(
                'const { connect } = require("node:net");', 'import { connect } from "node:net";',
            )
            command = ["node", "--input-type=module", "-e", source]
        result = subprocess.run(
            command, cwd=project,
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
    assert "storage acknowledged for 6 span(s)" in run_node(key, esm=True)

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
    assert len(spans) == 6
    assert all(span.name == "HTTP GET" and len(span.trace_id) == 16 and len(span.span_id) == 8
               and span.start_time_unix_nano < span.end_time_unix_nano for span in spans)
    expected = {span.trace_id.hex() for span in spans}
    assert len(expected) == 2
    for trace_id in expected:
        chain = [span for span in spans if span.trace_id.hex() == trace_id]
        root = next(span for span in chain if not span.parent_span_id)
        client = next(span for span in chain if span.kind == 3)
        downstream = next(span for span in chain if span.parent_span_id == client.span_id)
        assert root.kind == downstream.kind == 2
        assert client.parent_span_id == root.span_id
    assert set(admin.execute(f"SELECT TraceId FROM {setup.TABLE}", "Verify stored Node spans").splitlines()) == expected
    traces = api.get("/api/v1/traces").json()["items"]
    assert {trace["trace_id"] for trace in traces} == expected
    assert sum(trace["failed"] for trace in traces) == 1
    assert all(trace["services"] == ["node-delivery-fixture"] for trace in traces)
    for trace_id in expected:
        detail = api.get(f"/api/v1/traces/{trace_id}").json()
        assert len(detail["spans"]) == 3
        workspace = key[3:].split(".", 1)[0]
        assert detail["spans"][0]["resource"][native.WORKSPACE] == workspace
    overview = api.get("/api/v1/overview")
    assert overview.status_code == 200
    assert int(overview.json()["summary"]["traces"]) == 2
    assert sum(int(bucket["traces"]) for bucket in overview.json()["trend"]) == 2
    assert sum(int(bucket["failed_traces"]) for bucket in overview.json()["trend"]) == 1
    assert overview.json()["summary"]["p99_ms"] >= 0
    assert overview.json()["services"][0]["name"] == "node-delivery-fixture"
    assert overview.json()["slow_operations"][0]["name"] == "HTTP GET"
    assert api.get("/api/v1/services/graph").json()["edges"] == []
    return payload, expected


def verify_python_artifact(api, admin, origin, cert, key, tmp_path, accepted):
    bin_dir = Path(os.environ["TRACEFORGE_TEST_PYTHON_BIN"])
    fixture = tmp_path / "unchanged_app.py"
    (tmp_path / "fixture_settings.py").write_text(
        "SECRET_KEY = 'fixture-only'\nROOT_URLCONF = 'fixture_urls'\n"
        "ALLOWED_HOSTS = ['testserver']\nMIDDLEWARE = []\n"
    )
    (tmp_path / "fixture_urls.py").write_text(
        "from django.http import HttpResponse\nfrom django.urls import path\n"
        "urlpatterns = [path('health', lambda request: HttpResponse('ok'))]\n"
    )
    fixture.write_text(
        "from fastapi import FastAPI\nfrom fastapi.testclient import TestClient\n"
        "from flask import Flask\n"
        "from django.core.wsgi import get_wsgi_application\nfrom django.test import Client\n"
        "app = FastAPI()\napp.get('/health')(lambda: 'ok')\n"
        "with TestClient(app) as client:\n"
        "    assert client.get('/health').status_code == 200\n"
        "flask = Flask(__name__)\nflask.get('/health')(lambda: 'ok')\n"
        "assert flask.test_client().get('/health').status_code == 200\n"
        "get_wsgi_application()\nassert Client().get('/health').status_code == 200\n"
        "import os, requests\n"
        "if origin := os.environ.get('NODE_FIXTURE_ORIGIN'):\n"
        "    assert requests.get(origin, timeout=5).status_code == 200\n"
        "from sqlalchemy import create_engine, text\n"
        "from http.server import HTTPServer, SimpleHTTPRequestHandler\n"
        "from threading import Thread\n"
        "server = HTTPServer(('127.0.0.1', 0), SimpleHTTPRequestHandler)\n"
        "Thread(target=server.handle_request, daemon=True).start()\n"
        "requests.get(f'http://127.0.0.1:{server.server_port}/?token=private-fixture-data').close()\n"
        "with create_engine('sqlite://').connect() as conn:\n"
        "    conn.execute(text(\"SELECT 'private-fixture-data'\"))\n"
    )
    (tmp_path / ".env").write_text(
        f"TRACEFORGE_DSN='{origin}/v1/traces#{key}'\n"
        "OTEL_SERVICE_NAME=python-delivery-fixture\nTRACEFORGE_LOG_EXPORTS=1\n"
        "DJANGO_SETTINGS_MODULE=fixture_settings\n"
    )
    env = {name: value for name, value in os.environ.items()
           if not name.startswith(("TRACEFORGE_", "OTEL_"))}
    env["SSL_CERT_FILE"] = str(cert)
    command = [str(bin_dir / "traceforge-run"), "python", fixture.name]
    project = os.getenv("TRACEFORGE_TEST_NODE_PROJECT")
    if project:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        node_source = (
            'const http = require("node:http");'
            f'http.createServer((req, res) => res.end("ok")).listen({port}, "127.0.0.1");'
        )
        node_env = {
            **env, "NODE_OPTIONS": "--require=@traceforge-cloud/node",
            "NODE_EXTRA_CA_CERTS": str(cert), "OTEL_SERVICE_NAME": "node-cross-language-fixture",
            "TRACEFORGE_LOG_EXPORTS": "1", "TRACEFORGE_DSN": f"{origin}/v1/traces#{key}",
        }
        with subprocess.Popen(
            ["node", "-e", node_source], cwd=project, env=node_env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as node:
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                            break
                    except OSError:
                        time.sleep(0.05)
                else:
                    pytest.fail("Node fixture did not start")
                env["NODE_FIXTURE_ORIGIN"] = f"http://127.0.0.1:{port}/"
                result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=20)
            finally:
                node.terminate()
                stdout, stderr = node.communicate(timeout=15)
            assert key not in stdout + stderr
            assert "storage acknowledged for 1 span(s)" in stderr
            assert stdout == ""
    else:
        result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=20)
    assert key not in result.stderr
    assert result.returncode == 0, result.stderr
    assert "storage acknowledged for " in result.stderr, result.stderr
    scopes = {
        scope.scope.name
        for entry in accepted if b"python-delivery-fixture" in entry[2] and entry[3] == 200
        for resource in ExportTraceServiceRequest.FromString(entry[2]).resource_spans
        for scope in resource.scope_spans
    }
    assert {"traceforge.fastapi", "traceforge.flask", "traceforge.django",
            "traceforge.requests", "traceforge.sqlalchemy"} <= scopes
    traces = api.get("/api/v1/traces").json()["items"]
    if project:
        cross = next(item for item in traces if set(item["services"]) == {
            "python-delivery-fixture", "node-cross-language-fixture",
        })
        detail = api.get(f"/api/v1/traces/{cross['trace_id']}").json()["spans"]
        assert len(detail) == 2
        by_service = {span["service"]: span for span in detail}
        assert by_service["node-cross-language-fixture"]["parent_id"] == by_service["python-delivery-fixture"]["span_id"]
        graph = api.get("/api/v1/services/graph").json()
        edge = next(edge for edge in graph["edges"] if edge["source"] == "python-delivery-fixture")
        assert edge["target"] == "node-cross-language-fixture"
        assert int(edge["retained_calls"]) == 1 and int(edge["failed_calls"]) == 0
        assert edge["average_ms"] >= 0 and edge["p95_ms"] is None
    python_ids = {item["trace_id"] for item in traces if item["services"] == ["python-delivery-fixture"]}
    assert len(python_ids) >= 2
    stored = admin.execute(
        f"SELECT count() FROM {setup.TABLE} WHERE ServiceName = 'python-delivery-fixture'",
        "Verify stored Python spans",
    )
    assert int(stored) >= 5
    for trace_id in python_ids:
        detail = api.get(f"/api/v1/traces/{trace_id}").json()
        assert "private-fixture-data" not in json.dumps(detail)


def verify_three_service_timing(api, origin, cert, key, project):
    """Exercise sequential, failed, slow and parallel calls with the published Node runtime."""
    from contextlib import ExitStack
    import selectors

    app_source = r"""
const http = require("node:http");
const { setTimeout: wait } = require("node:timers/promises");
const { context, trace } = require("@opentelemetry/api");
const [role, downstream] = process.argv.slice(1);
function call(path) {
  return new Promise((resolve, reject) => {
    http.get({host:"127.0.0.1", port:Number(downstream), path}, response => {
      response.resume();
      response.once("end", () => resolve(response.statusCode));
    }).once("error", reject);
  });
}
const server = http.createServer(async (request, response) => {
  response.setHeader("x-test-trace", trace.getSpan(context.active())?.spanContext().traceId ?? "");
  let status = 200;
  try {
    if (role === "database") {
      await wait(request.url === "/slow" ? 1780 : request.url === "/fail" ? 150 : 60);
      if (request.url === "/fail") status = 500;
    } else if (role === "gateway" && request.url === "/parallel") {
      const results = await Promise.all([call("/fast"), call("/slow")]);
      status = Math.max(...results);
    } else {
      status = await call(request.url);
    }
  } catch {
    status = 502;
  }
  response.writeHead(status).end();
});
server.listen(0, "127.0.0.1", () => console.log("PORT " + server.address().port));
"""
    def run_service(stack, role, downstream):
        env = {name: value for name, value in os.environ.items() if not name.startswith(("OTEL_", "NODE_OPTIONS"))}
        env.update(TRACEFORGE_DSN=f"{origin}/v1/traces#{key}", NODE_EXTRA_CA_CERTS=str(cert),
                   NODE_OPTIONS="--require=@traceforge-cloud/node", OTEL_SERVICE_NAME=f"rca-{role}")
        process = subprocess.Popen(["node", "-e", app_source, role, str(downstream)], cwd=project, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        def stop():
            if process.poll() is None:
                process.terminate()
            try:
                process.communicate(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
        stack.callback(stop)
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and selector.select(max(0, deadline-time.monotonic())):
                line = process.stdout.readline()
                if line.startswith(b"PORT "):
                    return int(line.split()[1])
                if not line:
                    break
        pytest.fail(f"{role} test service did not start")

    cases = [("fast", 200, 5), ("fail", 500, 5), ("slow", 200, 5), ("parallel", 200, 9)]
    ids = {}
    with ExitStack() as stack:
        database = run_service(stack, "database", 0)
        payment = run_service(stack, "payment", database)
        gateway = run_service(stack, "gateway", payment)
        for name, status, _ in cases:
            response = httpx.get(f"http://127.0.0.1:{gateway}/{name}", timeout=5)
            assert response.status_code == status
            ids[name] = response.headers["x-test-trace"]
            assert len(ids[name]) == 32

    captures = {}
    for name, _, count in cases:
        trace_id = ids[name]
        for _ in range(20):
            response = api.get(f"/api/v1/traces/{trace_id}")
            if response.status_code == 200 and len(response.json()["spans"]) == count:
                break
            time.sleep(.2)
        else:
            pytest.fail(f"Expected {count} retained spans for {name}, got HTTP {response.status_code}")
        detail = response.json()
        analysis_response = api.post(f"/api/v1/intelligence/traces/{trace_id}/analyze")
        assert analysis_response.status_code == 200, analysis_response.text
        analysis = analysis_response.json()
        assert set(analysis["graph"]["services"]) == {"rca-gateway", "rca-payment", "rca-database"}
        spans = detail["spans"]
        by_id = {span["span_id"]: span for span in spans}
        origins = [span for span in spans if not span["parent_id"]]
        assert len(origins) == 1 and origins[0]["service"] == "rca-gateway"
        for span in spans:
            if span["parent_id"]:
                assert span["parent_id"] in by_id
            if span["kind"].lower() == "server" and span["parent_id"]:
                assert by_id[span["parent_id"]]["kind"].lower() == "client"
        print(f"Distributed {name}: {trace_id} / {len({span['service'] for span in spans})} services")
        captures[name] = {"detail": detail, "analysis": analysis}
        if name == "fast":
            assert not analysis["significant_issue"]
            assert any("No significant issue detected" in section["text"] for section in analysis["report"])
        if name == "fail":
            assert analysis["significant_issue"]
            assert analysis["graph"]["candidate_ranking"][0]["service"] == "rca-database"
        if name in {"slow", "parallel"}:
            assert 1650 <= analysis["graph"]["duration_ms"] < 3000
        if name == "parallel":
            assert analysis["graph"]["parallel_parent_count"] >= 1
    graph = api.get("/api/v1/services/graph").json()
    assert {("rca-gateway", "rca-payment"), ("rca-payment", "rca-database")} <= {
        (edge["source"], edge["target"]) for edge in graph["edges"]
    }
    capture = os.getenv("TRACEFORGE_TEST_TIMING_CAPTURE")
    if capture:
        Path(capture).write_text(json.dumps(captures))
    print("Three-service timing fixtures: " + ", ".join(
        f"{name} {len(bundle['detail']['spans'])} spans / {bundle['analysis']['graph']['duration_ms']:.2f} ms"
        for name, bundle in captures.items()
    ))
