"""Exercise the installed SDK diagnostics against a local OTLP receiver."""

import json
import os
import re
import secrets
import signal
import socket
import ssl
import time
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import repeat
from pathlib import Path

import httpx
import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

KEY = "test-only." + "k" * 40


@pytest.fixture
def receiver(monkeypatch, request, tmp_path):
    calls = []
    replies = iter(["lite", "standard", "partial", "unauthorized"])
    if any(family in request.keywords for family in (
        "test_python_runtime_library_delivery", "test_node_framework_http_delivery", "test_python_server_workers",
    )):
        replies = repeat("standard")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = ExportTraceServiceRequest.FromString(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers.get("Authorization"), request))
            reply = next(replies)
            body = ExportTraceServiceResponse()
            if reply == "partial":
                body.partial_success.rejected_spans = 1
            self.send_response(401 if reply == "unauthorized" else 200)
            self.send_header("Content-Type", "application/x-protobuf")
            if reply == "lite":
                self.send_header("X-TraceForge-Ingestion-Mode", "lite")
                self.send_header("X-TraceForge-Decoded-Spans", "1")
                self.send_header("X-TraceForge-Stored-Spans", "1")
            self.end_headers()
            self.wfile.write(body.SerializeToString())

        def log_message(self, *args):
            pass

    cert, key = tmp_path / "receiver.pem", tmp_path / "receiver.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
         "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True,
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    monkeypatch.setenv("NODE_EXTRA_CA_CERTS", str(cert))
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.setenv("OTEL_SERVICE_NAME", "artifact-test")
    monkeypatch.delenv("NODE_OPTIONS", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        monkeypatch.setenv("TRACEFORGE_DSN", f"https://127.0.0.1:{server.server_port}/v1/traces#{KEY}")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield calls
        finally:
            server.shutdown()
            thread.join()


def run(command, directory, *args):
    return subprocess.run(
        [*command, "doctor", *args], cwd=directory, capture_output=True,
        text=True, timeout=15,
    )


@pytest.mark.parametrize("runtime", ["python", "node"])
def test_installed_doctor(runtime, request, tmp_path):
    if runtime == "python":
        directory = os.getenv("TRACEFORGE_TEST_PYTHON_BIN")
        if not directory:
            pytest.skip("Requires an installed Python wheel")
        executable = shutil.which("traceforge", path=directory)
        assert executable, "Installed wheel is missing the doctor entry point"
        command = [executable]
    else:
        project = os.getenv("TRACEFORGE_TEST_NODE_PROJECT")
        if not project:
            pytest.skip("Requires an installed Node tarball")
        package = Path(project) / "node_modules" / "@traceforge-cloud" / "node"
        bin_path = json.loads((package / "package.json").read_text())["bin"]["traceforge"]
        command = ["node", str(package / bin_path)]

    receiver = request.getfixturevalue("receiver")
    checked = run(command, tmp_path)
    assert checked.returncode == 0, checked.stderr
    assert "Export configuration valid" in checked.stdout
    assert not receiver

    ids = set()
    for index, (code, expected) in enumerate([
        (0, "storage acknowledged"), (0, "storage unverified"),
        (1, "OTLP partial rejection"), (1, "HTTP 401"),
    ]):
        result = run(command, tmp_path, "--send")
        combined = result.stdout + result.stderr
        assert KEY not in combined
        assert result.returncode == code, combined
        assert expected.lower() in combined.lower()
        path, auth, payload = receiver[index]
        assert path == "/v1/traces"
        assert auth == "Bearer " + KEY
        resource_spans, = payload.resource_spans
        assert {item.key: item.value.string_value for item in resource_spans.resource.attributes} == {
            "service.name": "artifact-test",
        }
        scope_spans, = resource_spans.scope_spans
        span, = scope_spans.spans
        trace_id = re.search(r"diagnostic trace ([a-f0-9]{32})", combined).group(1)
        assert span.name == "traceforge.diagnostic"
        assert span.trace_id.hex() == trace_id
        assert span.trace_id not in ids
        ids.add(span.trace_id)


def test_python_keeps_preinstalled_provider(tmp_path):
    directory = os.getenv("TRACEFORGE_TEST_PYTHON_BIN")
    if not directory:
        pytest.skip("Requires an installed Python wheel")
    python = shutil.which("python", path=directory)
    result = subprocess.run(
        [python, "-c", """
import os
from opentelemetry import propagate, trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from traceforge_observability.runtime import start

provider = TracerProvider()
propagator = TraceContextTextMapPropagator()
trace.set_tracer_provider(provider)
propagate.set_global_textmap(propagator)
os.environ["TRACEFORGE_DSN"] = "http://127.0.0.1:8000/v1/traces#" + "k" * 48
start()
assert trace.get_tracer_provider() is provider
assert propagate.get_global_textmap() is propagator
with trace.get_tracer(__name__).start_as_current_span("still recording") as span:
    assert span.is_recording()
    assert trace.get_current_span() is span
"""], cwd=tmp_path, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert "Existing OpenTelemetry provider detected" in result.stderr
    assert "Overriding of current TracerProvider" not in result.stderr


def test_python_launcher_keeps_existing_sitecustomize(tmp_path):
    directory = os.getenv("TRACEFORGE_TEST_PYTHON_BIN")
    if not directory:
        pytest.skip("Requires an installed Python wheel")
    hook_dir = tmp_path / "existing"
    hook_dir.mkdir()
    (hook_dir / "sitecustomize.py").write_text(
        "from opentelemetry import trace\n"
        "from opentelemetry.sdk.trace import TracerProvider\n"
        "trace.set_tracer_provider(TracerProvider())\n"
    )
    launcher = shutil.which("traceforge-run", path=directory)
    env = {**os.environ, "PYTHONPATH": str(hook_dir), "TRACEFORGE_DSN": "http://127.0.0.1:8000/v1/traces#" + KEY}
    result = subprocess.run(
        [launcher, "python", "-c", "import sitecustomize; print(sitecustomize.__file__)"],
        env=env, cwd=tmp_path, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()).resolve() == (hook_dir / "sitecustomize.py").resolve()
    assert "Existing OpenTelemetry provider detected" in result.stderr
    assert "Python tracing enabled" not in result.stderr


@pytest.mark.parametrize("framework", ["express", "fastify"])
def test_node_framework_http_delivery(framework, request):
    project = os.getenv("TRACEFORGE_TEST_NODE_PROJECT")
    if not project:
        pytest.skip("Requires an installed Node tarball and framework packages")
    framework_entry = Path(project) / "node_modules" / framework / "package.json"
    if not framework_entry.exists():
        pytest.skip(f"Requires {framework} in the artifact test project")
    calls = request.getfixturevalue("receiver")
    server = {
        "express": "const app = require('express')(); app.get('/check/:id', (_, res) => res.send('ok')); "
                   "app.options('/check/:id', (_, res) => res.sendStatus(204)); "
                   "const server = app.listen(0, '127.0.0.1', () => check(server));",
        "fastify": "const app = require('fastify')(); app.get('/check/:id', () => 'ok'); "
                   "app.options('/check/:id', (_, reply) => reply.status(204).send()); "
                   "app.listen({ port: 0, host: '127.0.0.1' }).then(() => check(app.server));",
    }[framework]
    program = r"""
const { connect } = require("node:net");
const { trace, SpanKind } = require("@opentelemetry/api");
async function check(server) {
  for (const method of ["GET", "OPTIONS"]) {
    await new Promise((resolve, reject) => {
      const socket = connect(server.address().port, "127.0.0.1", () => {
        const preflight = method === "OPTIONS" ? "Origin: https://fixture.example\r\nAccess-Control-Request-Method: GET\r\n" : "";
        socket.write(`${method} /check/private-fixture-segment?auth=private-fixture-query HTTP/1.1\r\nHost: localhost\r\n${preflight}Connection: close\r\n\r\n`);
      });
      let response = "";
      socket.on("data", chunk => { response += chunk; });
      socket.on("error", reject);
      socket.on("end", () => response.startsWith(method === "GET" ? "HTTP/1.1 200" : "HTTP/1.1 204") ?
        resolve() : reject(new Error("fixture request failed")));
    });
  }
  for (const [method, path, status] of [
    ["POST", "commits", 201], ["GET", "ref/heads/private-fixture-reference", "200"],
  ]) {
    trace.getTracer("fixture").startSpan(method, {
      kind: SpanKind.CLIENT,
      attributes: { "http.request.method": method, "http.response.status_code": status,
        "url.full": `https://api.github.com/repos/private-fixture-owner/private-fixture-repo/git/${path}?token=private-fixture-token` },
    }).end();
  }
  server.close();
}
""" + server
    env = {**os.environ, "NODE_OPTIONS": "--require=@traceforge-cloud/node"}
    outcome = subprocess.run(["node", "-e", program], cwd=project, env=env,
                             capture_output=True, text=True, timeout=15)
    assert outcome.returncode == 0, outcome.stderr
    assert KEY not in outcome.stderr
    scopes = {
        scope.scope.name
        for _, _, batch in calls
        for resource in batch.resource_spans
        for scope in resource.scope_spans
    }
    assert "@opentelemetry/instrumentation-http" in scopes
    metadata = [
        {attribute.key: attribute.value for attribute in span.attributes}
        for _, _, batch in calls for resource in batch.resource_spans for scope in resource.scope_spans for span in scope.spans
    ]
    assert any(attrs.get("traceforge.http.preflight", None) and attrs["traceforge.http.preflight"].bool_value
               for attrs in metadata)
    assert any(attrs.get("traceforge.http.path_template", None)
               and attrs["traceforge.http.path_template"].string_value == "/repos/{owner}/{repo}/git/commits"
               and attrs["server.address"].string_value == "api.github.com"
               for attrs in metadata)
    assert any(attrs.get("traceforge.http.path_template", None)
               and attrs["traceforge.http.path_template"].string_value == "/repos/{owner}/{repo}/git/ref/{ref}"
               and attrs["http.response.status_code"].int_value == 200
               for attrs in metadata)
    assert all(b"private-fixture" not in batch.SerializeToString() for _, _, batch in calls)
    if framework == "express":
        assert "@opentelemetry/instrumentation-express" in scopes
        assert any(attrs.get("http.route", None) and attrs["http.route"].string_value == "/check/:id"
                   for attrs in metadata)


def test_python_runtime_library_delivery(request, tmp_path):
    directory = os.getenv("TRACEFORGE_TEST_PYTHON_BIN")
    if not directory or os.getenv("TRACEFORGE_TEST_CLICKHOUSE") != "1":
        pytest.skip("Requires the installed Python wheel and disposable Docker services")
    postgres = request.getfixturevalue("disposable_postgres")
    receiver = request.getfixturevalue("receiver")
    name = "traceforge-redis-fixture-" + secrets.token_hex(6)
    subprocess.run(
        ["docker", "run", "--rm", "-d", "--name", name, "-p", "127.0.0.1::6379", "redis:7.4.5-alpine"],
        check=True, capture_output=True,
    )
    try:
        redis = subprocess.check_output(["docker", "port", name, "6379/tcp"], text=True).strip()
        env = {**os.environ, "FIXTURE_POSTGRES": postgres, "FIXTURE_REDIS": redis}
        launcher = shutil.which("traceforge-run", path=directory)
        result = subprocess.run(
            [launcher, "python", "-c", """
import os
import psycopg
import psycopg2
import redis

for driver in (psycopg, psycopg2):
    connection = driver.connect(os.environ["FIXTURE_POSTGRES"])
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 'sql-sensitive-fixture'")
            assert cursor.fetchone()[0] == "sql-sensitive-fixture"
    finally:
        connection.close()
with redis.Redis.from_url("redis://" + os.environ["FIXTURE_REDIS"]) as client:
    assert client.set("redis-sensitive-fixture", "fixture")
    assert client.get("redis-sensitive-fixture") == b"fixture"
"""], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=15,
        )
        assert result.returncode == 0, result.stderr
        scopes = {
            scope.scope.name
            for _, _, batch in receiver
            for resource in batch.resource_spans
            for scope in resource.scope_spans
        }
        assert {"traceforge.psycopg", "traceforge.psycopg2", "traceforge.redis"} <= scopes
        assert all(b"sensitive-fixture" not in batch.SerializeToString() for _, _, batch in receiver)
    finally:
        subprocess.run(["docker", "stop", name], check=True, capture_output=True)


@pytest.mark.parametrize("server", ["uvicorn", "gunicorn"])
@pytest.mark.skipif(os.name != "posix", reason="Uses POSIX worker lifecycle commands")
def test_python_server_workers(server, request, tmp_path):
    directory = os.getenv("TRACEFORGE_TEST_PYTHON_BIN")
    if not directory or not shutil.which(server, path=directory):
        pytest.skip(f"Requires the installed wheel and {server}")
    receiver = request.getfixturevalue("receiver")
    launcher = shutil.which("traceforge-run", path=directory)
    (tmp_path / "app.py").write_text(
        "from os import getpid\nfrom fastapi import FastAPI\n"
        "app = FastAPI()\n@app.get('/')\ndef worker():\n    return {'pid': getpid()}\n"
    )
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    options = {
        "uvicorn": ["--reload", "--port", str(port)],
        "gunicorn": ["--workers", "2", "-k", "uvicorn.workers.UvicornWorker", "--bind", f"127.0.0.1:{port}"],
    }[server]
    log_path = tmp_path / "server.log"
    env = {**os.environ, "XDG_RUNTIME_DIR": str(tmp_path)}
    with log_path.open("w") as log:
        process = subprocess.Popen(
            [launcher, "python", "-m", server, *options, "app:app"], cwd=tmp_path, env=env,
            stdout=log, stderr=log, start_new_session=True,
        )
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3,
                              headers={"Connection": "close"}, trust_env=False) as client:
                for _ in range(80):
                    assert process.poll() is None, log_path.read_text()
                    try:
                        if client.get("/").is_success:
                            break
                    except httpx.ConnectError:
                        time.sleep(0.25)
                else:
                    pytest.fail(log_path.read_text())
                expected_workers = 2 if server == "gunicorn" else 1
                workers = set()
                ids = set()

                def send(trace_id):
                    response = client.get("/", headers={"traceparent": f"00-{trace_id}-1111111111111111-01"})
                    response.raise_for_status()
                    return response.json()["pid"]

                # A ready worker can serve requests while the second one is
                # still booting. Keep sending independent connections until
                # both have actually exercised the application.
                with ThreadPoolExecutor(max_workers=8) as pool:
                    for _ in range(15):
                        batch = [secrets.token_hex(16) for _ in range(16)]
                        ids.update(batch)
                        workers.update(pool.map(send, batch))
                        if len(workers) == expected_workers:
                            break
                        time.sleep(0.2)
            assert len(workers) == expected_workers, log_path.read_text()
            for _ in range(80):
                observed = {
                    span.trace_id.hex() for _, _, batch in list(receiver)
                    for resource in batch.resource_spans for scope in resource.scope_spans
                    for span in scope.spans if span.kind == 2 and span.parent_span_id.hex() == "1111111111111111"
                }
                if ids <= observed:
                    break
                time.sleep(0.125)
            else:
                pytest.fail(f"Missing {len(ids - observed)} request traces. {log_path.read_text()}")
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
