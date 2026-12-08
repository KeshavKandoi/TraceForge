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
        def do_POST(self):
            requests.append((self.path, self.headers.get("traceparent")))
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.end_headers()

        def do_GET(self):
            requests.append((self.path, self.headers.get("traceparent")))
            self.send_response(200)
            self.end_headers()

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
                    verify_schedule(client, traceforge, workforge, token, requests, process, log_path, mode)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=20)
                uvicorn_server.should_exit = True
                ingest_worker.join(timeout=10)
                github.shutdown()
                github_worker.join(timeout=10)


def verify_schedule(client, traceforge, workforge, token, requests, process, log_path, mode):
    schedule, preflight, options = (secrets.token_hex(16) for _ in range(3))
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
    auth = {"Authorization": f"Bearer {token}"}

    for _ in range(60):
        response = client.get(traceforge + "/api/v1/traces", headers=auth)
        if response.status_code == 200:
            rows = {row["trace_id"]: row for row in response.json()["items"]}
            if {schedule, preflight, options} <= rows.keys() and requests:
                job = requests[0][1].split("-")[1]
                if rows.get(job, {}).get("operation_category") == "Background job":
                    break
        time.sleep(0.25)
    else:
        pytest.fail(f"Missing scheduled fixture traces. {log_path.read_text()}")
    assert job != schedule
    assert rows[schedule]["operation"] == "POST /schedules/{schedule_id}"
    assert rows[schedule]["http_status"] == 202
    assert rows[schedule]["operation_category"] == "Incoming HTTP"
    expected_job = "execute_commit_sync" if mode == "sync" else "execute_commit"
    assert rows[job]["operation"] == f"APScheduler · {expected_job}"
    assert rows[job]["operation_category"] == "Background job"

    route = client.get(traceforge + "/api/v1/traces", headers=auth, params={"route": "/schedules/{schedule_id}"})
    assert {row["trace_id"] for row in route.json()["items"]} == {schedule, options}
    for filters in ({"destination": "api.github.com"}, {"operation": "create git commit"}):
        filtered = client.get(traceforge + "/api/v1/traces", headers=auth, params=filters)
        assert [row["trace_id"] for row in filtered.json()["items"]] == [job]
    filtered = client.get(traceforge + "/api/v1/traces", headers=auth, params={"hide_preflight": True})
    assert {row["trace_id"] for row in filtered.json()["items"]} == {job, schedule, options}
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
    assert github["span_id"] == requests[0][1].split("-")[2]
    assert github["parent_id"] == database["parent_id"] == root["span_id"]
    assert database["operation"] == "SELECT · sqlite"
    scheduled_detail = client.get(f"{traceforge}/api/v1/traces/{schedule}", headers=auth)
    assert "fixture-private" not in scheduled_detail.text
    scheduled = scheduled_detail.json()["spans"]
    registration = next(span for span in scheduled if span["operation"] == "schedule.register")
    assert registration["operation_source"] == "explicit"
    linked = next(span for span in spans if span["operation"] == "commit.prepare")
    assert linked["link_traces"] == [schedule]
    assert linked["link_spans"] == [registration["span_id"]]
    assert linked["parent_id"] == root["span_id"]
