"""Verify real application requests reach Lite storage from installed SDK packages."""

from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import time

import httpx
import pytest

import setup_clickhouse as setup

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def server(command, directory, env, log_path):
    with log_path.open("w") as log, subprocess.Popen(
        command, cwd=directory, env=env, stdout=log, stderr=subprocess.STDOUT,
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()


def await_response(client, url, process, log):
    for _ in range(100):
        assert process.poll() is None, log.read_text()
        try:
            response = client.get(url)
            if response.status_code != 404:
                response.raise_for_status()
                return response
        except httpx.ConnectError:
            pass
        time.sleep(0.15)
    pytest.fail(log.read_text())


@pytest.fixture(scope="module")
def clean_environment():
    inputs = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT", "TEMP")
    return {key: os.environ[key] for key in inputs if key in os.environ}


@pytest.fixture
def lite_backend(request, clean_environment, tmp_path):
    admin, url, _, reader, writer = request.getfixturevalue("disposable_clickhouse")
    setup.apply_migrations(admin, setup.discover(setup.MIGRATIONS))
    for user, password, grants in (
        ("trace_reader", reader, (f"SELECT ON {setup.TABLE}", f"SELECT ON {setup.VIEW}")),
        ("trace_ingest", writer, (f"INSERT ON {setup.TABLE}",)),
    ):
        setup.provision_user(admin, setup.ClickHouse(url, user, password), user, password, grants, "CREATE")
    token, key = secrets.token_hex(32), secrets.token_hex(32)
    env = dict(clean_environment, TRACEFORGE_MODE="lite", TRACEFORGE_TOKEN=token,
               TRACEFORGE_INGESTION_KEY=key, CLICKHOUSE_URL=url,
               CLICKHOUSE_READER_PASSWORD=reader, CLICKHOUSE_WRITER_PASSWORD=writer)
    cert, private_key = tmp_path / "local.pem", tmp_path / "local.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
         "-keyout", str(private_key), "-out", str(cert)], check=True, capture_output=True,
    )
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    log = tmp_path / "lite.log"
    with server([sys.executable, "-m", "uvicorn", "main:app", "--port", str(port),
                 "--ssl-certfile", str(cert), "--ssl-keyfile", str(private_key)],
                ROOT / "apps/api", env, log) as process:
        with httpx.Client(base_url=f"https://127.0.0.1:{port}",
                          verify=ssl.create_default_context(cafile=str(cert)), trust_env=False) as client:
            await_response(client, "/health/ready", process, log)
            yield client, key, {"Authorization": "Bearer " + token}, cert


@pytest.mark.parametrize("runtime", ["python", "flask", "django", "node", "otel"])
def test_installed_sdk_stores_request_trace(runtime, request, clean_environment, tmp_path):
    python_bin = os.getenv("TRACEFORGE_TEST_PYTHON_BIN")
    node_project = os.getenv("TRACEFORGE_TEST_NODE_PROJECT")
    if runtime == "node" and not node_project:
        pytest.skip("Requires an installed Node tarball")
    if runtime != "node" and not python_bin:
        pytest.skip("Requires an installed Python wheel")
    if runtime == "otel" and os.getenv("TRACEFORGE_TEST_OTEL_EXPORTER") != "1":
        pytest.skip("Requires the standard OpenTelemetry HTTP exporter in the fixture environment")

    backend, key, authorization, cert = request.getfixturevalue("lite_backend")
    service = f"artifact-{runtime}"
    endpoint = str(backend.base_url.join("/v1/traces"))
    env = dict(clean_environment, OTEL_SERVICE_NAME=service, TRACEFORGE_LOG_EXPORTS="1",
               SSL_CERT_FILE=str(cert), NODE_EXTRA_CA_CERTS=str(cert), OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE=str(cert))
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    directory = tmp_path
    route = "/health"
    if runtime == "node":
        # Resolve the SDK and the already-installed application framework from
        # the consumer project rather than from the SDK source checkout.
        env.update(NODE_OPTIONS="--require=@traceforge-cloud/node", TRACEFORGE_DSN=f"{endpoint}#{key}")
        directory = Path(node_project)
        framework = os.getenv("TRACEFORGE_TEST_NODE_FRAMEWORK", "express")
        if framework == "fastify":
            program = f'const app = require("fastify")(); app.get("{route}", () => "ok"); app.listen({{port: {port}, host: "127.0.0.1"}});'
        else:
            program = f'const app = require("express")(); app.get("{route}", (_, res) => res.send("ok")); app.listen({port}, "127.0.0.1");'
        command = ["node", "-e", program]
    elif runtime in {"flask", "django"}:
        launcher = shutil.which("traceforge-run", path=python_bin)
        env["TRACEFORGE_DSN"] = f"{endpoint}#{key}"
        if runtime == "flask":
            (directory / "fixture_app.py").write_text(
                'from flask import Flask\napp = Flask(__name__)\n@app.get("/health")\ndef health():\n    return "ok"\n'
            )
            command = [launcher, "python", "-m", "flask", "--app", "fixture_app", "run", "--port", str(port)]
        else:
            (directory / "fixture_app.py").write_text(
                'from django.http import HttpResponse\nfrom django.urls import path\n'
                'SECRET_KEY = "fixture"\nROOT_URLCONF = __name__\nALLOWED_HOSTS = ["127.0.0.1"]\n'
                'urlpatterns = [path("health", lambda _: HttpResponse("ok"))]\n'
            )
            env["DJANGO_SETTINGS_MODULE"] = "fixture_app"
            command = [launcher, "python", "-m", "django", "runserver", "--noreload", f"127.0.0.1:{port}"]
    else:
        launcher = shutil.which("traceforge-run", path=python_bin)
        python = shutil.which("python", path=python_bin)
        fixture = 'from fastapi import FastAPI\napp = FastAPI()\n@app.get("/health")\ndef health():\n    return {"status": "ok"}\n'
        if runtime == "otel":
            fixture = (
                "from opentelemetry import trace\n"
                "from opentelemetry.sdk.resources import Resource\n"
                "from opentelemetry.sdk.trace import TracerProvider\n"
                "from opentelemetry.sdk.trace.export import BatchSpanProcessor\n"
                "from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter\n"
                "provider = TracerProvider(resource=Resource.create())\n"
                "provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))\n"
                "trace.set_tracer_provider(provider)\n"
            ) + fixture
            env.update(OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=endpoint,
                       OTEL_EXPORTER_OTLP_TRACES_HEADERS=f"authorization=Bearer%20{key}",
                       OTEL_EXPORTER_OTLP_TRACES_COMPRESSION="none",
                       FASTAPI_OTEL_AUTO_CONFIGURE="false", OTEL_BSP_SCHEDULE_DELAY="500")
            command = [python]
        else:
            env["TRACEFORGE_DSN"] = f"{endpoint}#{key}"
            command = [launcher, "python"]
        target = "fixture_app:app"
        options = []
        memorae = os.getenv("TRACEFORGE_TEST_MEMORAE") if runtime == "python" else None
        if memorae:
            directory = Path(memorae)
            target = "app.main:app"
            options = ["--lifespan", "off"]
        else:
            (directory / "fixture_app.py").write_text(fixture)
        command += ["-m", "uvicorn", target, "--port", str(port), *options]

    log = tmp_path / f"{runtime}.log"
    trace_id = secrets.token_hex(16)
    parent = secrets.token_hex(8)
    with server(command, directory, env, log) as process, httpx.Client(
        base_url=f"http://127.0.0.1:{port}", trust_env=False,
        headers={"traceparent": f"00-{trace_id}-{parent}-01"},
    ) as app:
        await_response(app, route, process, log)
        detail = None
        for _ in range(100):
            response = backend.get(f"/api/v1/traces/{trace_id}", headers=authorization)
            if response.status_code != 404:
                response.raise_for_status()
                detail = response.json()
                break
            assert process.poll() is None, log.read_text()
            time.sleep(0.15)
        assert detail, log.read_text()
        assert detail["trace_id"] == trace_id
        server_spans = [span for span in detail["spans"] if span["kind"] == "Server"]
        assert len(server_spans) == 1, detail
        assert server_spans[0]["service"] == service
        assert server_spans[0]["parent_id"] == parent


@pytest.mark.parametrize("runtime", ["python", "node"])
def test_installed_sdk_respects_head_sampler(runtime, request, clean_environment, tmp_path):
    project = os.getenv("TRACEFORGE_TEST_NODE_PROJECT")
    python_bin = os.getenv("TRACEFORGE_TEST_PYTHON_BIN")
    if not project or not python_bin:
        pytest.skip("Requires installed SDK artifacts")
    backend, key, authorization, cert = request.getfixturevalue("lite_backend")
    env = dict(clean_environment, TRACEFORGE_DSN=f"{backend.base_url.join('/v1/traces')}#{key}",
               SSL_CERT_FILE=str(cert), NODE_EXTRA_CA_CERTS=str(cert),
               OTEL_TRACES_SAMPLER="parentbased_traceidratio")
    for ratio in ("0", "1"):
        name = f"sampler-{runtime}-{ratio}"
        env.update(OTEL_TRACES_SAMPLER_ARG=ratio, OTEL_SERVICE_NAME=name)
        if runtime == "python":
            command = [str(Path(python_bin) / "traceforge-run"), "python", "-c",
                       "from opentelemetry import trace; "
                       "span = trace.get_tracer('fixture').start_span('sampler.fixture'); "
                       "print(int(span.is_recording())); span.end(); trace.get_tracer_provider().force_flush()"]
            cwd = tmp_path
        else:
            command = ["node", "--require=@traceforge-cloud/node", "-e",
                       "const http = require('node:http');"
                       "const child = require('node:child_process');"
                       "const srv = http.createServer((req, res) => res.end('ok'));"
                       "srv.listen(0, '127.0.0.1', () => { "
                       "const url = 'http://127.0.0.1:' + srv.address().port;"
                       "child.execFile(process.execPath, ['-e', 'fetch(process.argv[1])', url],"
                       "err => { if (err) process.exitCode = 1; setTimeout(() => srv.close(), 1500); }); });"]
            cwd = project
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr
        traces = backend.get("/api/v1/traces", params={"service": name}, headers=authorization)
        assert traces.is_success
        assert bool(traces.json()["items"]) == (ratio == "1")
