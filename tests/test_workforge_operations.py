"""Trace a scheduled HTTP request and its real APScheduler execution to Lite."""

import os
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import uvicorn
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

import setup_clickhouse as setup
from main import app

FIXTURE = Path(__file__).parent / "fixtures" / "workforge"


@pytest.mark.parametrize("mode", ["async", "sync"])
def test_workforge_style_schedule_delivery(disposable_clickhouse, monkeypatch, tmp_path, mode):
    directory = os.getenv("TRACEFORGE_TEST_PYTHON_BIN")
    launcher = shutil.which("traceforge-run", path=directory) if directory else None
    if not launcher:
        pytest.skip("Requires the packaged Python SDK and WorkForge fixture dependencies")
    admin, url, _, reader, writer = disposable_clickhouse
    setup.apply_migrations(admin, setup.discover(setup.MIGRATIONS))
    for user, password, grants in (
        ("trace_reader", reader, (f"SELECT ON {setup.TABLE}", f"SELECT ON {setup.VIEW}")),
        ("trace_ingest", writer, (f"INSERT ON {setup.TABLE}",)),
    ):
        setup.provision_user(admin, setup.ClickHouse(url, user, password), user, password, grants, "CREATE")
    token, key = "v" * 48, "x" * 48
    for name, value in {
        "TRACEFORGE_MODE": "lite", "TRACEFORGE_MULTI_USER": "0",
        "TRACEFORGE_TOKEN": token, "TRACEFORGE_INGESTION_KEY": key, "TRACEFORGE_SAMPLING_RATIO": "1",
        "CLICKHOUSE_URL": url, "CLICKHOUSE_DATABASE": "traceforge", "CLICKHOUSE_READER_USER": "trace_reader",
        "CLICKHOUSE_READER_PASSWORD": reader, "CLICKHOUSE_WRITER_USER": "trace_ingest",
        "CLICKHOUSE_WRITER_PASSWORD": writer,
    }.items():
        monkeypatch.setenv(name, value)

    requests = []

    class GitHubFixture(BaseHTTPRequestHandler):
        def respond(self, status):
            requests.append((self.path, self.headers.get("traceparent")))
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            self.respond(201)

        def do_GET(self):
            self.respond(200)

        do_PATCH = do_GET

        def log_message(self, *_):
            pass

    tls_cert, tls_key = tmp_path / "local.pem", tmp_path / "local.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
         "-keyout", str(tls_key), "-out", str(tls_cert)], check=True, capture_output=True,
    )
    with ThreadingHTTPServer(("127.0.0.1", 0), GitHubFixture) as github, socket.socket() as ingest, socket.socket() as web:
        github_worker = threading.Thread(target=github.serve_forever, daemon=True)
        github_worker.start()
        ingest.bind(("127.0.0.1", 0))
        web.bind(("127.0.0.1", 0))
        traceforge = f"https://127.0.0.1:{ingest.getsockname()[1]}"
        port = web.getsockname()[1]
        workforge = f"http://127.0.0.1:{port}"
        web.close()
        uvicorn_server = uvicorn.Server(uvicorn.Config(
            app, ssl_certfile=str(tls_cert), ssl_keyfile=str(tls_key), access_log=False, log_level="error",
        ))
        ingest_worker = threading.Thread(target=uvicorn_server.run, kwargs={"sockets": [ingest]}, daemon=True)
        ingest_worker.start()
        env = {name: value for name, value in os.environ.items() if not name.startswith(("TRACEFORGE_", "OTEL_"))}
        env.update(
            TRACEFORGE_DSN=f"{traceforge}/v1/traces#{key}", OTEL_SERVICE_NAME="workforge-fixture",
            SSL_CERT_FILE=str(tls_cert), FIXTURE_GITHUB_PROXY=f"http://127.0.0.1:{github.server_port}",
        )
        log_path = tmp_path / "workforge.log"
        with log_path.open("w") as log:
            process = subprocess.Popen(
                [launcher, "python", "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
                cwd=FIXTURE, env=env, stdout=log, stderr=log, start_new_session=True,
            )
            try:
                with httpx.Client(verify=ssl.create_default_context(cafile=str(tls_cert)), timeout=2, trust_env=False) as client:
                    verify_schedule(client, traceforge, workforge, token, key, requests, process, log_path, mode)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=20)
                uvicorn_server.should_exit = True
                ingest_worker.join(timeout=10)
                github.shutdown()
                github_worker.join(timeout=10)


def verify_schedule(client, traceforge, workforge, token, key, requests, process, log_path, mode):
    schedule, preflight, options, login, bad_login, logout, dashboard, calendar, workflow = (
        secrets.token_hex(16) for _ in range(9)
    )
    path = workforge + "/schedules/fixture-private-id?token=fixture-private-query"

    def headers(trace_id):
        return {"traceparent": f"00-{trace_id}-1111111111111111-01"}

    for _ in range(60):
        assert process.poll() is None, log_path.read_text()
        try:
            response = client.options(path, headers={**headers(preflight), "Origin": "https://fixture.example",
                "Access-Control-Request-Method": "POST"})
            assert response.status_code == 200
            break
        except httpx.TransportError:
            time.sleep(0.2)
    else:
        pytest.fail(log_path.read_text())
    assert client.options(path, headers=headers(options)).status_code == 204
    assert client.post(path, headers=headers(schedule), params={"mode": mode}).status_code == 202
    for trace_id, password, code in (
        (login, "fixture-private-valid", 204), (bad_login, "fixture-private-invalid", 401),
    ):
        assert client.post(workforge + "/auth/login", headers=headers(trace_id),
                           json={"password": password}).status_code == code
    assert client.post(workforge + "/auth/logout", headers=headers(logout)).status_code == 204
    assert client.get(workforge + "/dashboard", headers=headers(dashboard)).status_code == 200
    assert client.get(workforge + "/calendars/fixture-private-calendar/events", headers=headers(calendar)).status_code == 200
    assert client.post(workforge + "/workflows/fixture-private-workflow/execute", headers=headers(workflow)).status_code == 202
    legacy = secrets.token_hex(16)
    packet = ExportTraceServiceRequest()
    resource = packet.resource_spans.add()
    resource.resource.attributes.add(key="service.name").value.string_value = "legacy-fixture"
    now = time.time_ns()
    resource.scope_spans.add().spans.add(
        name="HTTP OPTIONS", kind=2, trace_id=bytes.fromhex(legacy), span_id=secrets.token_bytes(8),
        start_time_unix_nano=now, end_time_unix_nano=now + 1000,
    )
    assert client.post(traceforge + "/v1/traces", content=packet.SerializeToString(), headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/x-protobuf",
    }).status_code == 200
    application_traces = {schedule, preflight, options, login, bad_login, logout, dashboard, calendar, workflow, legacy}

    auth = {"Authorization": f"Bearer {token}"}

    for _ in range(60):
        response = client.get(traceforge + "/api/v1/traces", headers=auth)
        if response.status_code == 200:
            rows = {row["trace_id"]: row for row in response.json()["items"]}
            if application_traces <= rows.keys() and requests:
                commit = next((item for item in requests if "/git/commits?" in item[0]), None)
                job = commit[1].split("-")[1] if commit else ""
                if rows.get(job, {}).get("operation_category") == "Background job":
                    break
        time.sleep(0.25)
    else:
        pytest.fail(f"Missing scheduled fixture traces. {log_path.read_text()}")
    assert job != schedule
    assert rows[schedule]["operation"] == "Create schedule"
    assert rows[schedule]["http_status"] == 202
    assert rows[schedule]["operation_outcome"] == "accepted"
    assert rows[login]["operation"] == rows[bad_login]["operation"] == "Sign-in request"
    assert rows[login]["operation_outcome"] == "http_ok"
    assert rows[bad_login]["operation_outcome"] == "failed"
    assert rows[bad_login]["handler"] == "login"
    assert rows[logout]["operation"] == "Sign-out request"
    assert rows[dashboard]["operation"] == "Request dashboard"
    dashboard_detail = client.get(f"{traceforge}/api/v1/traces/{dashboard}", headers=auth)
    assert "fixture-private" not in dashboard_detail.text
    assert {
        "Supabase · Request authentication token", "Supabase · Retrieve records",
        "Google Calendar · Fetch events", "Gmail · Send email", "Gemini · Generate response",
    } <= {span["operation"] for span in dashboard_detail.json()["spans"]}
    if os.getenv("TRACEFORGE_TEST_EXPECT_ASGI") == "1":
        login_detail = client.get(f"{traceforge}/api/v1/traces/{login}", headers=auth).json()
        assert {"ASGI request receive", "ASGI response send"} <= {span["operation"] for span in login_detail["spans"]}
    graph = client.get(traceforge + "/api/v1/services/graph", headers=auth)
    assert graph.is_success, graph.text
    assert {("fixture.supabase.co", "http"), ("api.github.com", "http"), ("www.googleapis.com", "http"),
            ("sqlite", "database")} <= {(edge["destination"], edge["dependency_kind"]) for edge in graph.json()["remote"]}
    assert "fixture-private" not in graph.text
    assert rows[calendar]["operation"] == "Fetch calendar events"
    assert rows[workflow]["operation"] == "Execute workflow"
    assert rows[workflow]["operation_outcome"] == "accepted"
    assert rows[legacy]["operation"] == "Check endpoint options"
    assert rows[legacy]["operation_outcome"] == "unconfirmed"
    assert "fixture-private" not in client.get(f"{traceforge}/api/v1/traces/{bad_login}", headers=auth).text
    assert rows[schedule]["operation_category"] == "Incoming HTTP"
    expected_job = "execute_commit_sync" if mode == "sync" else "execute_commit"
    assert rows[job]["operation"] == expected_job.replace("_", " ").capitalize()
    assert rows[job]["operation_category"] == "Background job"
    assert rows[job]["operation_outcome"] == "execution_completed"
    assert rows[job]["business_outcome"] == "completed"
    print(f"Scheduled commit {mode}: registration {schedule}; execution {job}")

    route = client.get(traceforge + "/api/v1/traces", headers=auth, params={"route": "/schedules/{schedule_id}", "hide_preflight": True})
    assert {row["trace_id"] for row in route.json()["items"]} == {schedule, options}
    for filters in ({"destination": "api.github.com"}, {"operation": "create git commit"}):
        filtered = client.get(traceforge + "/api/v1/traces", headers=auth, params=filters)
        assert [row["trace_id"] for row in filtered.json()["items"]] == [job]
    filtered = client.get(traceforge + "/api/v1/traces", headers=auth, params={"hide_preflight": True})
    visible = {row["trace_id"] for row in filtered.json()["items"]}
    assert visible & (application_traces | {job}) == (application_traces - {preflight, legacy}) | {job}
    detail = client.get(f"{traceforge}/api/v1/traces/{job}", headers=auth)
    assert "fixture-private" not in detail.text
    spans = detail.json()["spans"]
    root = next(span for span in spans if not span["parent_id"])
    github = next(span for span in spans if span["operation"] == "GitHub · Create Git commit")
    reference = next(span for span in spans if span["operation"] == "GitHub · Get Git reference")
    database = next(span for span in spans if span["operation"] == "SELECT · sqlite")
    assert github["destination"] == reference["destination"] == "api.github.com"
    assert reference["parent_id"] == root["span_id"] and reference["http_status"] == 200
    assert github["http_status"] == 201
    commit_request = next(item for item in requests if "/git/commits?" in item[0])
    assert github["span_id"] == commit_request[1].split("-")[2]
    assert github["parent_id"] == root["span_id"]
    assert any(span["operation"] == "GitHub · Update Git reference" and span["parent_id"] == root["span_id"] for span in spans)
    assert any(span["operation"] == "UPDATE · sqlite" for span in spans)
    assert database["operation"] == "SELECT · sqlite"
    scheduled_detail = client.get(f"{traceforge}/api/v1/traces/{schedule}", headers=auth)
    assert "fixture-private" not in scheduled_detail.text
    scheduled = scheduled_detail.json()["spans"]
    registration = next(span for span in scheduled if span["operation"] == "schedule.register")
    assert registration["operation_source"] == "explicit"
    assert any(span["operation"] == "INSERT · sqlite" for span in scheduled)
    linked = next(span for span in spans if span["operation"] == "commit.prepare")
    assert linked["link_traces"] == [schedule]
    assert linked["link_spans"] == [registration["span_id"]]
    assert linked["parent_id"] == root["span_id"]
