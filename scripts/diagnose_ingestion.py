#!/usr/bin/env python3
"""Check the configured TraceForge pipeline. Synthetic writes require --live-test."""
import argparse
import json
import re
import secrets
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit, urlunsplit
from urllib.request import Request, build_opener

from setup_clickhouse import ClickHouse, NoRedirect, ROOT, SetupError, checked_url, load_env

COOKIE = "__Host-traceforge-session"
WORKSPACE_KEY = re.compile(r"tf_([a-f0-9]{32})\.[a-f0-9]{64}")


def request(url, *, payload=None, headers=None):
    try:
        with build_opener(NoRedirect()).open(Request(url, data=payload, headers=headers or {}), timeout=65) as response:
            return response.status, response.headers, response.read(1024 * 1024 + 1)
    except HTTPError as error:
        with error:
            return error.code, error.headers, b""
    except (OSError, URLError, TimeoutError, ValueError):
        raise SetupError("Transport or TLS failure") from None


def require(env, key):
    if not env.get(key):
        raise SetupError(f"Set {key} in the root .env")
    return env[key]


def diagnostic_url(value, name):
    url = checked_url(value, name, {"https", "http"})
    if url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1", "clickhouse"}:
        raise SetupError(f"Use HTTPS for remote {name}")
    return url


def endpoint_and_key(env):
    dsn = require(env, "TRACEFORGE_DSN")
    try:
        parsed = urlsplit(dsn)
        key = unquote(parsed.fragment)
    except ValueError:
        raise SetupError("Invalid TRACEFORGE_DSN") from None
    endpoint = urlunsplit(parsed._replace(fragment=""))
    if not parsed.fragment or parsed.path != "/v1/traces" or (
        parsed.scheme != "https" and endpoint != "http://127.0.0.1:8000/v1/traces"
    ):
        raise SetupError("Invalid TRACEFORGE_DSN")
    checked_url(endpoint, "TRACEFORGE_DSN endpoint", {"http", "https"})
    expected = env.get("TRACEFORGE_INGESTION_ENDPOINT") or require(env, "TRACEFORGE_API_URL").rstrip("/") + "/v1/traces"
    if endpoint != expected:
        raise SetupError("TRACEFORGE_DSN endpoint differs from the configured ingress")
    workspace = WORKSPACE_KEY.fullmatch(key)
    if env.get("TRACEFORGE_MULTI_USER") == "1" and not workspace:
        raise SetupError("TRACEFORGE_DSN must contain the workspace credential from Integrations")
    if not re.fullmatch(r"[A-Za-z0-9._~-]{32,256}", key):
        raise SetupError("Invalid TRACEFORGE_DSN credential")
    return endpoint, key, workspace[1] if workspace else ""


def synthetic_batch():
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    batch = ExportTraceServiceRequest()
    resource = batch.resource_spans.add()
    resource.resource.attributes.add(key="service.name").value.string_value = "traceforge-diagnostic"
    scope = resource.scope_spans.add()
    scope.scope.name = "traceforge.diagnose"
    trace_id = secrets.token_bytes(16)
    root_id = secrets.token_bytes(8)
    now = time.time_ns() - 100_000_000
    scope.spans.add(trace_id=trace_id, span_id=root_id, name="diagnostic root", kind=2,
                    start_time_unix_nano=now, end_time_unix_nano=now + 50_000_000)
    for index in range(2):
        start = now + (index + 1) * 1_000_000
        scope.spans.add(trace_id=trace_id, span_id=secrets.token_bytes(8), parent_span_id=root_id,
                        name=f"diagnostic child {index + 1}", kind=1,
                        start_time_unix_nano=start, end_time_unix_nano=start + 1_000_000)
    return trace_id.hex(), root_id.hex(), batch.SerializeToString()


def receipt(result, expected=None):
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse

    status, headers, payload = result
    if status != 200:
        raise SetupError(f"OTLP HTTP {status}")
    if headers.get("Content-Type", "").split(";")[0].strip() != "application/x-protobuf":
        raise SetupError("Unexpected OTLP response content type")
    try:
        response = ExportTraceServiceResponse.FromString(payload)
    except Exception:
        raise SetupError("Invalid OTLP response protobuf") from None
    if response.partial_success.rejected_spans:
        raise SetupError("OTLP response rejected part of the batch")
    decoded = headers.get("X-TraceForge-Decoded-Spans")
    stored = headers.get("X-TraceForge-Stored-Spans")
    lite = headers.get("X-TraceForge-Ingestion-Mode", "") == "lite"
    if expected is not None and (lite or decoded is not None or stored is not None):
        if decoded != str(expected) or stored != str(expected):
            raise SetupError("Lite receipt did not confirm all diagnostic spans were stored")
    return lite


class Report:
    failed = False

    def check(self, label, operation):
        try:
            result = operation()
        except (SetupError, OSError, ValueError, KeyError, ImportError) as error:
            print(f"FAIL {label} — {str(error) if isinstance(error, SetupError) else 'check could not complete'}")
            self.failed = True
            return None
        print(f"PASS {label}")
        return result

    def skip(self, label, reason):
        print(f"SKIP {label} — {reason}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-test", action="store_true", help="Explicitly permit writing three synthetic spans")
    options = parser.parse_args()
    report = Report()
    env = report.check("Root .env", lambda: load_env(ROOT / ".env"))
    if env is None:
        return 1
    origin = report.check("Backend URL", lambda: diagnostic_url(require(env, "TRACEFORGE_API_URL"),
                                                                "TRACEFORGE_API_URL"))

    def health(path):
        status, _, _ = request(origin.geturl().rstrip("/") + path)
        if status != 200:
            raise SetupError(f"HTTP {status}")

    lite = env.get("TRACEFORGE_MODE", "standard") == "lite"
    if origin:
        report.check("Backend liveness", lambda: health("/health/live"))
        report.check("Backend readiness", lambda: health("/health/ready"))
        if env.get("TRACEFORGE_MULTI_USER") == "1":
            report.check("Backend Neon/PostgreSQL connectivity", lambda: health("/health/postgres"))
        try:
            status, _, _ = request(origin.geturl().rstrip("/") + "/health/ingestion")
        except SetupError:
            status = None
        if status == 404:
            report.skip("Deployed writer readiness", "this deployment does not expose /health/ingestion")
        else:
            report.check("Deployed ingestion readiness", lambda: health("/health/ingestion"))

    database = env.get("CLICKHOUSE_DATABASE", "traceforge")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", database):
        report.check("ClickHouse database name", lambda: require({}, "a valid CLICKHOUSE_DATABASE"))
        return 1
    table = "otel_traces_lite" if lite else "otel_traces"
    view = "otel_traces_lite_read" if lite else table

    def connect(user, password):
        url = require(env, "CLICKHOUSE_URL")
        diagnostic_url(url, "CLICKHOUSE_URL")
        client = ClickHouse(url, env.get(user, "trace_reader" if user.endswith("READER_USER") else "trace_ingest"),
                            require(env, password))
        if client.execute("SELECT 1", "ClickHouse connectivity").strip() != "1":
            raise SetupError("Unexpected ClickHouse response")
        return client

    reader = report.check("ClickHouse reader authentication",
                          lambda: connect("CLICKHOUSE_READER_USER", "CLICKHOUSE_READER_PASSWORD"))
    if reader:
        for name in dict.fromkeys((table, view)):
            report.check(f"ClickHouse {name} schema", lambda: reader.execute(
                f"SELECT TraceId, SpanId, ParentSpanId, ResourceAttributes FROM {database}.{name} LIMIT 0", "Read schema"))
    if lite:
        def writer_grant():
            writer = connect("CLICKHOUSE_WRITER_USER", "CLICKHOUSE_WRITER_PASSWORD")
            if writer.execute(f"CHECK GRANT INSERT ON {database}.{table}", "Check writer grant").strip() != "1":
                raise SetupError("The writer lacks the trace table INSERT grant")
        report.check("Configured ClickHouse writer authentication and INSERT grant", writer_grant)

    connection = None
    if not env.get("TRACEFORGE_DSN") and not options.live_test:
        report.skip("Workspace authentication", "set TRACEFORGE_DSN in root .env using the workspace Integrations URL")
    else:
        connection = report.check("Workspace DSN configuration", lambda: endpoint_and_key(env))
    if connection:
        endpoint, key, workspace = connection
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/x-protobuf"}
        report.check("Workspace authentication (empty OTLP probe)", lambda: receipt(request(endpoint, payload=b"", headers=headers), 0))
    if not options.live_test:
        report.skip("Synthetic trace storage", "read-only mode")
        return int(report.failed)
    if report.failed or not (connection and reader and origin):
        report.skip("Synthetic trace storage", "preflight did not pass")
        return 1

    batch = report.check("Construct synthetic protobuf trace", synthetic_batch)
    if not batch:
        return 1
    trace_id, root_id, payload = batch
    print(f"Diagnostic trace ID {trace_id}")
    report.check("Non-empty OTLP acknowledgement", lambda: receipt(request(endpoint, payload=payload, headers=headers), 3))

    for name in dict.fromkeys((table, view)):
        def exact_trace():
            for attempt in range(10):
                rows = reader.execute(
                    f"SELECT SpanId, ParentSpanId, ResourceAttributes['traceforge.workspace_id'] AS workspace "
                    f"FROM {database}.{name} WHERE TraceId = {{trace_id:String}} FORMAT JSONEachRow",
                    "Verify diagnostic trace", param_trace_id=trace_id,
                )
                spans = {span["SpanId"]: span for span in map(json.loads, rows.splitlines())}
                if len(spans) == 3:
                    if root_id not in spans or spans[root_id]["ParentSpanId"] or any(
                        span["workspace"] != workspace or (span_id != root_id and span["ParentSpanId"] != root_id)
                        for span_id, span in spans.items()
                    ):
                        raise SetupError("Trace workspace or parent-child links do not match")
                    return
                if attempt < 9:
                    time.sleep(1)
            raise SetupError("Expected three spans were not readable by exact trace ID")
        report.check(f"Exact trace and workspace in {name}", exact_trace)

    session = env.get("TRACEFORGE_SESSION_COOKIE")
    if not session:
        report.skip("Authenticated dashboard detail", "set TRACEFORGE_SESSION_COOKIE to a current workspace session value")
    else:
        def dashboard():
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}", session):
                raise SetupError("Invalid TRACEFORGE_SESSION_COOKIE value")
            status, _, body = request(origin.geturl().rstrip("/") + f"/api/v1/traces/{trace_id}",
                                      headers={"Cookie": f"{COOKIE}={session}"})
            if status != 200:
                raise SetupError(f"Dashboard API HTTP {status}")
            result = json.loads(body)
            if result["trace_id"] != trace_id or len(result["spans"]) != 3:
                raise SetupError("Dashboard API did not return the expected trace")
        report.check("Authenticated dashboard detail", dashboard)
    return int(report.failed)


if __name__ == "__main__":
    sys.exit(main())
