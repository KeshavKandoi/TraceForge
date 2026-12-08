"""Configure the official OTel SDK and export only bounded, allowlisted metadata."""
import importlib.util
import os
import random
import re
import signal
import sys
import time
from functools import wraps
from contextvars import ContextVar
from threading import current_thread, main_thread
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.util.instrumentation import InstrumentationScope

from .metadata import handler_name, path_shape, safe_attributes, static_name

request_scope = ContextVar("traceforge_request_scope", default=None)

INSTRUMENTATION = (
    ("fastapi", "fastapi", "FastAPIInstrumentor"),
    ("flask", "flask", "FlaskInstrumentor"),
    ("django", "django", "DjangoInstrumentor"),
    ("requests", "requests", "RequestsInstrumentor"),
    ("httpx", "httpx", "HTTPXClientInstrumentor"),
    ("sqlalchemy", "sqlalchemy", "SQLAlchemyInstrumentor"),
    ("psycopg", "psycopg", "PsycopgInstrumentor"),
    ("psycopg2", "psycopg2", "Psycopg2Instrumentor"),
    ("redis", "redis", "RedisInstrumentor"),
)


def connection(dsn):
    source = urlsplit(dsn)
    key = unquote(source.fragment)
    endpoint = source._replace(fragment="").geturl()
    if (not source.hostname or source.username is not None or source.query or source.path != "/v1/traces"
            or (source.scheme != "https" and endpoint != "http://127.0.0.1:8000/v1/traces")
            or not re.fullmatch(r"[A-Za-z0-9._~-]{32,256}", key)):
        raise ValueError("Invalid workspace DSN")
    return endpoint, key


def safe_context(context):
    if context is None:
        return None
    return trace.SpanContext(context.trace_id, context.span_id, context.is_remote, context.trace_flags)


class Sanitize(SpanProcessor):
    def __init__(self, processor, resource):
        self.processor = processor
        self.resource = resource

    def on_end(self, span):
        scope_name = span.instrumentation_scope.name if span.instrumentation_scope else ""
        product = scope_name.rsplit(".", 1)[-1]
        approved = {module for _, module, _ in INSTRUMENTATION} | {"apscheduler"}
        product = product if product in approved else "application"
        attributes = safe_attributes(span.attributes or {}, span.kind.name, product, request_scope.get())
        method = attributes.get("http.request.method", attributes.get("http.method"))
        route = attributes.get("http.route")
        explicit = (span.attributes or {}).get("traceforge.operation.source") == "explicit"
        if explicit and static_name(span.name):
            name = span.name
            attributes["traceforge.operation.source"] = "explicit"
        elif method and span.name in (method, f"HTTP {method}", f"{method} {route}" if route else method):
            name = f"HTTP {method}"
            attributes["traceforge.span.original_name"] = span.name
        elif attributes.get("asgi.event.type") and span.name.endswith((" http receive", " http send")):
            name = "ASGI request receive" if span.name.endswith(" http receive") else "ASGI response send"
            attributes["traceforge.framework.operation"] = "asgi.receive" if name.endswith("receive") else "asgi.send"
        elif product == "apscheduler":
            name = "APScheduler job"
        elif product == "application" and not method and not attributes.get("db.system.name") and static_name(span.name):
            name = span.name
        else:
            name = "HTTP " + method if method else product + " operation"
        safe = ReadableSpan(
            name,
            context=safe_context(span.context), parent=safe_context(span.parent),
            resource=self.resource, attributes=attributes, events=(),
            links=tuple(trace.Link(safe_context(link.context)) for link in span.links[:128] if link.context.is_valid),
            kind=span.kind, status=trace.Status(span.status.status_code),
            start_time=span.start_time, end_time=span.end_time,
            instrumentation_scope=InstrumentationScope(f"traceforge.{product}"),
        )
        self.processor.on_end(safe)

    def force_flush(self, timeout_millis=30000):
        return self.processor.force_flush(timeout_millis)

    def shutdown(self):
        self.processor.shutdown()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Exporter(SpanExporter):
    def __init__(self, endpoint, key, timeout):
        self.endpoint = endpoint
        self.key = key
        self.timeout = timeout
        self.opener = build_opener(NoRedirect())

    def export(self, spans):
        try:
            self.deliver(spans)
        except Exception as failure:
            reason = str(failure) if isinstance(failure, ExportFailure) else "transport or serialization error"
            print(f"[TraceForge] OTLP export failed: {reason}; {len(spans)} span(s)", file=sys.stderr)
            return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    def deliver(self, spans):
        payload = encode_spans(spans).SerializeToString()
        if not payload or len(payload) > 4 * 1024 * 1024:
            raise ExportFailure("invalid OTLP batch size")
        request = Request(self.endpoint, data=payload, headers={
            "Authorization": f"Bearer {self.key}", "Content-Type": "application/x-protobuf",
        })
        deadline = time.monotonic() + self.timeout
        for attempt in range(3):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ExportFailure("request timed out")
            retry_after = ""
            try:
                with self.opener.open(request, timeout=remaining) as response:
                    return check_receipt(response, len(spans))
            except HTTPError as error:
                with error:
                    if error.code not in {429, 502, 503, 504} or attempt == 2:
                        raise ExportFailure(f"HTTP {error.code}") from None
                    retry_after = error.headers.get("Retry-After", "")
            except (TimeoutError, URLError, OSError):
                if attempt == 2:
                    raise ExportFailure("transport unavailable") from None
            delay = int(retry_after) if re.fullmatch(r"[0-9]{1,5}", retry_after) else 0.25 * 2**attempt + random.random() * 0.15
            if time.monotonic() + delay >= deadline:
                raise ExportFailure("retry budget exhausted")
            time.sleep(delay)


class ExportFailure(Exception):
    pass


def check_receipt(response, count):
    if response.status != 200 or response.headers.get_content_type() != "application/x-protobuf":
        raise ExportFailure("unexpected OTLP acknowledgement")
    body = response.read(65537)
    if len(body) > 65536:
        raise ExportFailure("OTLP response exceeded limit")
    receipt = ExportTraceServiceResponse.FromString(body)
    if receipt.partial_success.rejected_spans:
        raise ExportFailure("OTLP partial rejection")
    retained = None
    result = "storage unverified"
    if response.headers.get("X-TraceForge-Ingestion-Mode") == "lite":
        decoded = response.headers.get("X-TraceForge-Decoded-Spans")
        stored = response.headers.get("X-TraceForge-Stored-Spans", "")
        if decoded != str(count) or not re.fullmatch(r"[0-9]{1,4}", stored) or int(stored) > count:
            raise ExportFailure("inconsistent Lite ingestion receipt")
        retained = int(stored)
        result = f"storage acknowledged for {retained} span(s)" if retained else "zero spans retained"
    if result == "zero spans retained" or os.getenv("TRACEFORGE_LOG_EXPORTS") == "1":
        print(f"[TraceForge] OTLP export acknowledged: {count} span(s); {result}", file=sys.stderr)

    return retained

def timeout(name, default):
    value = int(os.getenv(name, default))
    if not 1000 <= value <= 300_000:
        raise ValueError("Invalid timeout")
    return value


def service_resource():
    service = os.getenv("OTEL_SERVICE_NAME") or os.path.basename(os.getcwd()) or "python-app"
    return Resource({"service.name": service[:256]})


def instrument(dependency, module, name, provider):
    if importlib.util.find_spec(dependency) is None:
        return
    try:
        # FastAPI 0.142+ instruments requests against the active provider.
        # Adding contrib ASGI middleware here would record another server span.
        if dependency == "fastapi" and importlib.util.find_spec("fastapi.telemetry") is not None:
            return
        try:
            instrumentation = importlib.import_module(f"opentelemetry.instrumentation.{module}")
        except ModuleNotFoundError as exc:
            if exc.name in {"opentelemetry.instrumentation", f"opentelemetry.instrumentation.{module}"}:
                return
            raise
        instrumentor = getattr(instrumentation, name)()
        if not instrumentor.is_instrumented_by_opentelemetry:
            instrumentor.instrument(tracer_provider=provider)
    except Exception:
        print(f"[TraceForge] {module} instrumentation unavailable", file=sys.stderr)


def instrument_asgi_evidence():
    if importlib.util.find_spec("fastapi") is None:
        return
    from fastapi import FastAPI

    original = FastAPI.__call__
    if getattr(original, "_traceforge_evidence", False):
        return

    @wraps(original)
    async def handle(self, scope, receive, send):
        if scope.get("type") != "http":
            return await original(self, scope, receive, send)
        evidence = {"path": path_shape(scope.get("path"))}
        if scope.get("method") == "OPTIONS":
            names = {key.lower() for key, value in scope.get("headers", ()) if value}
            evidence["preflight"] = {b"origin", b"access-control-request-method"} <= names

        async def observe(message):
            if message.get("type") == "http.response.start":
                endpoint = scope.get("endpoint")
                if callable(endpoint):
                    evidence["handler"] = handler_name(getattr(endpoint, "__name__", None))
            await send(message)

        token = request_scope.set(evidence)
        try:
            return await original(self, scope, receive, observe)
        finally:
            evidence.clear()
            request_scope.reset(token)

    handle._traceforge_evidence = True
    FastAPI.__call__ = handle


def start():
    value = os.getenv("TRACEFORGE_DSN")
    if not value:
        return
    if os.getenv("OTEL_SDK_DISABLED", "").strip().lower() == "true":
        return
    if not isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider):
        print("[TraceForge] Existing OpenTelemetry provider detected; configure its OTLP exporter for TraceForge.",
              file=sys.stderr)
        return
    endpoint, key = connection(value)
    export_timeout = timeout("OTEL_EXPORTER_OTLP_TRACES_TIMEOUT", 60000)
    batch_timeout = timeout("OTEL_BSP_EXPORT_TIMEOUT", export_timeout + 5000)
    if batch_timeout <= export_timeout:
        raise ValueError("Batch timeout must exceed transport timeout")
    resource = service_resource()
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(Sanitize(BatchSpanProcessor(
        Exporter(endpoint, key, export_timeout / 1000), max_queue_size=2048,
        max_export_batch_size=256, schedule_delay_millis=1000, export_timeout_millis=batch_timeout,
    ), resource))
    trace.set_tracer_provider(provider)
    if trace.get_tracer_provider() is not provider:
        provider.shutdown()
        return
    for dependency, module, name in INSTRUMENTATION:
        instrument(dependency, module, name, provider)
    try:
        instrument_asgi_evidence()
        if importlib.util.find_spec("apscheduler") is not None:
            from .scheduler import instrument as instrument_scheduler

            instrument_scheduler()
    except Exception:
        print("[TraceForge] Optional job or preflight instrumentation unavailable", file=sys.stderr)

    def flush_on_term(signum, frame):
        signal.signal(signum, signal.SIG_DFL)
        provider.shutdown()
        os.kill(os.getpid(), signum)

    if current_thread() is main_thread() and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:
        signal.signal(signal.SIGTERM, flush_on_term)
    print("[TraceForge] Python tracing enabled", file=sys.stderr)
