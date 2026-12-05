"""Exercise the public Next.js setup against a local OTLP receiver."""
import json
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

ROOT = Path(__file__).resolve().parents[1]
WEB_MODULES = ROOT / "apps/web/node_modules"
RUNTIME = ROOT / "runtimes/node"


@pytest.mark.parametrize(("mode", "setup", "manager"), [
    ("dev", "hook", None),
    ("start", "hook", None),
    ("dev", "preload", "npm"),
    ("dev", "preload", "pnpm"),
    ("start", "preload", "npm"),
])
def test_next_sdk(mode, setup, manager, tmp_path):
    if os.getenv("TRACEFORGE_TEST_NEXT") != "1":
        pytest.skip("Next SDK fixture is opt-in")
    fixture = tmp_path / "fixture"
    shutil.copytree(ROOT / "tests/fixtures/next", fixture)
    web_modules = Path(os.getenv("TRACEFORGE_TEST_NEXT_MODULES", WEB_MODULES)).resolve()
    if manager and not shutil.which(manager):
        pytest.skip(f"{manager} is unavailable")
    version = json.loads((web_modules / "next/package.json").read_text())["version"]
    # Turbopack cannot resolve the test's symlinked dependencies outside its root.
    bundler = " --webpack" if int(version.split(".")[0]) >= 16 else ""
    if setup == "preload":
        (fixture / "instrumentation.ts").unlink()
        config = fixture / "next.config.mjs"
        config.write_text(config.read_text().replace('"@traceforge-cloud/node", ', ""))
        package = fixture / "package.json"
        manifest = json.loads(package.read_text())
        manifest["scripts"] = {"dev": f"next dev{bundler}", "build": f"next build{bundler}", "start": "next start"}
        package.write_text(json.dumps(manifest))
    modules = fixture / "node_modules"
    modules.mkdir()
    for package in ("next", "react", "react-dom", "typescript", "@types"):
        (modules / package).symlink_to(web_modules / package)
    (modules / ".bin").mkdir()
    (modules / ".bin/next").symlink_to(web_modules / "next/dist/bin/next")
    (modules / "@traceforge-cloud").mkdir()
    sdk = modules / "@traceforge-cloud/node"
    sdk.mkdir()
    for name in ("package.json", "preload.cjs", "preload.d.cts"):
        shutil.copy2(RUNTIME / name, sdk / name)
    (sdk / "node_modules").symlink_to(RUNTIME / "node_modules")
    (modules / "@opentelemetry").mkdir()
    (modules / "@opentelemetry/api").symlink_to(RUNTIME / "node_modules/@opentelemetry/api")
    cert, key = (tmp_path / name for name in ("local.pem", "key.pem"))
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
         "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True,
    )
    batches, downstream_headers, exporter_headers = [], [], []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/v1/traces"
            exporter_headers.append(self.headers.get("traceparent"))
            batches.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.end_headers()

        def do_GET(self):
            downstream_headers.append(self.headers.get("traceparent"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"fixture downstream")

        def log_message(self, *_):
            pass

    receiver = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    receiver.socket = tls.wrap_socket(receiver.socket, server_side=True)
    threading.Thread(target=receiver.serve_forever, daemon=True).start()
    env = {key: value for key, value in os.environ.items() if not key.startswith(("TRACEFORGE_", "OTEL_", "NODE_OPTIONS"))}
    env.update(NODE_EXTRA_CA_CERTS=str(cert), NEXT_TELEMETRY_DISABLED="1")
    upstream = f"https://127.0.0.1:{receiver.server_port}"
    dsn = f'{upstream}/v1/traces#{"k" * 48}'
    if setup == "preload":
        env.update(TRACEFORGE_DSN=dsn, OTEL_SERVICE_NAME="next-sdk-fixture", TRACEFORGE_LOG_EXPORTS="1",
                   NODE_OPTIONS="--require=@traceforge-cloud/node", FIXTURE_DOWNSTREAM=f"{upstream}/downstream")
        env["pnpm_config_verify_deps_before_run"] = "false"
        commands = {"dev": ["pnpm", "dev"] if manager == "pnpm" else ["npm", "run", "dev", "--"],
                    "start": ["npm", "run", "start", "--"],
                    "build": ["npm", "run", "build"]}
    else:
        (fixture / ".env.local").write_text(
            f'TRACEFORGE_DSN="{dsn}"\nFIXTURE_DOWNSTREAM={upstream}/downstream\n'
            'OTEL_SERVICE_NAME=next-sdk-fixture\nTRACEFORGE_LOG_EXPORTS=1\n'
        )
        commands = {command: ["node", str(web_modules / "next/dist/bin/next"), command]
                    for command in ("dev", "start", "build")}
        if bundler:
            commands["dev"].append("--webpack")
            commands["build"].append("--webpack")
    process = None
    log_path = tmp_path / "next.log"
    try:
        with log_path.open("w+") as log:
            if mode == "start":
                build = subprocess.run(commands["build"], cwd=fixture, env=env,
                                       stdout=log, stderr=log, timeout=150)
                assert build.returncode == 0, log_path.read_text()
                if setup == "preload":
                    assert "[TraceForge]" not in log_path.read_text()
                    assert not batches
            with socket.socket() as port_reservation:
                port_reservation.bind(("127.0.0.1", 0))
                port = port_reservation.getsockname()[1]
            process = subprocess.Popen([*commands[mode], "--hostname", "127.0.0.1", "--port", str(port)],
                                       cwd=fixture, env=env, stdout=log, stderr=log, start_new_session=True)
            origin = f"http://127.0.0.1:{port}"
            with httpx.Client(timeout=35, trust_env=False) as client:
                for _ in range(250):
                    assert process.poll() is None, log_path.read_text()
                    try:
                        result = client.get(origin + "/api/check")
                        break
                    except httpx.ConnectError:
                        time.sleep(0.1)
                else:
                    pytest.fail(log_path.read_text())
                assert result.status_code == 200, log_path.read_text()
                assert result.json() == {"clean": True, "downstream": "fixture downstream"}
                assert "Rendered on the server: " in client.get(origin).text
            deadline = time.monotonic() + 10
            while not batches and time.monotonic() < deadline:
                time.sleep(0.1)
        payload = b"".join(batches)
        assert payload, log_path.read_text()
        assert b"private.user-398" not in payload and b"api.token.read" not in payload
        spans = [span for batch in batches for group in ExportTraceServiceRequest.FromString(batch).resource_spans
                 for scope in group.scope_spans for span in scope.spans]
        operation = next(span for span in spans if span.name == "cache.lease.acquire")
        traceparent = next(header for header in downstream_headers
                           if header and operation.trace_id.hex() in header)
        client_id = bytes.fromhex(traceparent.split("-")[2])
        client_span = next(span for span in spans if span.span_id == client_id)
        assert client_span.kind == 3
        framework_span = next(span for span in spans if span.span_id == client_span.parent_span_id)
        assert framework_span.name == "Next.js fetch" and framework_span.kind == 1
        assert framework_span.parent_span_id == operation.span_id
        assert sum(span.kind == 3 and span.trace_id == operation.trace_id for span in spans) == 1
        assert all(header is None for header in exporter_headers)
    finally:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, 15)
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, 9)
                process.wait()
        receiver.shutdown()
        receiver.server_close()
