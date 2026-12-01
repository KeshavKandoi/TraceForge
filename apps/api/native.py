"""Bounded OTLP/HTTP trace ingestion for Lite deployments."""
import asyncio
import hashlib
import json
import logging
import os
import random
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import httpx
from google.protobuf.message import DecodeError
from google.rpc.status_pb2 import Status
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status as SpanStatus
from starlette.responses import Response

logger = logging.getLogger(__name__)

MAX_BYTES = 4 * 1024 * 1024
WORKSPACE = "traceforge.workspace_id"
SENSITIVE = re.compile(
    r"authorization|cookie|password|passwd|secret|token|api[._-]?key|"
    r"db[._-](?:statement|query)|url[._-]query|gen_ai[._-](?:input|output)|"
    r"prompt|completion|(?:request|response)[._-]body",
    re.IGNORECASE,
)


def validate_config():
    url = urlsplit(os.environ.get("CLICKHOUSE_URL", ""))
    if (not url.hostname or url.username or url.password or url.query or url.fragment
            or (url.scheme != "https" and not (
                url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "clickhouse"}
            ))):
        raise RuntimeError("Set CLICKHOUSE_URL to an HTTPS endpoint or a local ClickHouse URL")
    for name in ("CLICKHOUSE_WRITER_PASSWORD", "CLICKHOUSE_READER_PASSWORD"):
        if not os.getenv(name):
            raise RuntimeError(f"Set {name} in Lite mode")
    if os.getenv("CLICKHOUSE_WRITER_USER", "trace_ingest") == os.getenv("CLICKHOUSE_READER_USER", "trace_reader"):
        raise RuntimeError("Lite mode requires separate ClickHouse reader and writer users")


def sampling_ratio():
    try:
        ratio = float(os.getenv("TRACEFORGE_SAMPLING_RATIO", "1"))
    except ValueError:
        ratio = float("nan")
    if not 0 <= ratio <= 1:
        raise RuntimeError("TRACEFORGE_SAMPLING_RATIO must be a number from 0 to 1")
    return ratio


def keep_trace(workspace, trace_id, ratio):
    if ratio == 1:
        return True
    digest = hashlib.blake2b(workspace.encode() + trace_id, digest_size=8).digest()
    return int.from_bytes(digest, "big") < int(ratio * 2**64)


def protobuf_response(message, status=200):
    headers = {"Retry-After": "1"} if status in {429, 503} else {}
    return Response(message.SerializeToString(), status, headers, "application/x-protobuf")


def otlp_error(status, message):
    return protobuf_response(Status(code={400: 3, 401: 16, 404: 5, 413: 8, 415: 3,
                                          429: 8, 503: 14}[status], message=message), status)


def safe_text(text, limit=4096):
    text = text[:limit]
    if "://" in text or text.startswith("/"):
        parsed = urlsplit(text)
        return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], parsed.path, "", ""))
    return text


def any_value(value, depth=0):
    if depth > 8:
        raise ValueError("Attribute nesting exceeds limit")
    field = value.WhichOneof("value")
    if field == "kvlist_value":
        return {item.key: any_value(item.value, depth + 1)
                for item in value.kvlist_value.values if allowed(item.key)}
    if field == "array_value":
        return [any_value(item, depth + 1) for item in value.array_value.values]
    if field == "bytes_value":
        return value.bytes_value.hex()
    if field == "string_value":
        return safe_text(value.string_value)
    return getattr(value, field) if field else None


def allowed(key):
    return key != WORKSPACE and not SENSITIVE.search(key)


def attributes(items):
    result = {}
    for item in items[:128]:
        if allowed(item.key) and len(item.key) <= 256:
            value = any_value(item.value)
            result[item.key] = (value if isinstance(value, str) else json.dumps(
                value, sort_keys=True, separators=(",", ":")
            ))[:4096]
    return result


def timestamp(ns):
    if not 0 < ns <= 2**63 - 1:
        raise ValueError("Invalid timestamp")
    seconds, nanos = divmod(ns, 1_000_000_000)
    return f"{datetime.fromtimestamp(seconds, timezone.utc):%Y-%m-%d %H:%M:%S}.{nanos:09d}"


def identifier(value, length):
    if len(value) != length or not any(value):
        raise ValueError("Invalid span or trace ID")
    return value.hex()


def format_span(span, scope, resource):
    start = timestamp(span.start_time_unix_nano)
    if not span.start_time_unix_nano <= span.end_time_unix_nano <= 2**63 - 1:
        raise ValueError("Invalid span duration")
    if len(span.events) > 128 or len(span.links) > 128:
        raise ValueError("Too many events or links")
    return {
        "Timestamp": start,
        "TraceId": identifier(span.trace_id, 16),
        "SpanId": identifier(span.span_id, 8),
        "ParentSpanId": identifier(span.parent_span_id, 8) if span.parent_span_id else "",
        "SpanName": safe_text(span.name, 512),
        "SpanKind": Span.SpanKind.Name(span.kind).removeprefix("SPAN_KIND_").title(),
        "ServiceName": resource.get("service.name") or "unknown_service",
        "ResourceAttributes": resource,
        "ScopeName": scope.name[:256],
        "ScopeVersion": scope.version[:128],
        "SpanAttributes": attributes(span.attributes),
        "Duration": span.end_time_unix_nano - span.start_time_unix_nano,
        "StatusCode": SpanStatus.StatusCode.Name(span.status.code).removeprefix("STATUS_CODE_").title(),
        "Events.Timestamp": [timestamp(event.time_unix_nano) for event in span.events],
        "Events.Name": [event.name[:512] for event in span.events],
        "Events.Attributes": [attributes(event.attributes) for event in span.events],
        "Links.TraceId": [identifier(link.trace_id, 16) for link in span.links],
        "Links.SpanId": [identifier(link.span_id, 8) for link in span.links],
        "Links.Attributes": [attributes(link.attributes) for link in span.links],
    }


def decode_traces(payload, workspace, ratio=1):
    batch = ExportTraceServiceRequest.FromString(payload)
    rows = {}
    total_bytes = 0
    count = 0
    for group in batch.resource_spans:
        resource = attributes(group.resource.attributes)
        resource[WORKSPACE] = workspace
        for scope in group.scope_spans:
            for span in scope.spans:
                count += 1
                if count > 500:
                    raise ValueError("Too many spans")
                row = format_span(span, scope.scope, resource)
                if not keep_trace(workspace, span.trace_id, ratio):
                    continue
                encoded = json.dumps(row, separators=(",", ":")).encode() + b"\n"
                identity = (row["TraceId"], row["SpanId"])
                total_bytes += len(encoded) - len(rows.get(identity, b""))
                if total_bytes > 2 * MAX_BYTES:
                    raise ValueError("Normalized batch exceeds limit")
                rows[identity] = encoded
    return b"".join(rows.values())


async def write_batch(client, payload):
    for attempt in range(3):
        try:
            response = await client.post(
                os.environ["CLICKHOUSE_URL"],
                auth=(os.getenv("CLICKHOUSE_WRITER_USER", "trace_ingest"),
                      os.environ["CLICKHOUSE_WRITER_PASSWORD"]),
                params={"database": os.getenv("CLICKHOUSE_DATABASE", "traceforge"),
                        "query": "INSERT INTO otel_traces_lite FORMAT JSONEachRow",
                        "async_insert": 0, "wait_end_of_query": 1},
                content=payload,
            )
            exception_code = response.headers.get("x-clickhouse-exception-code", "0")
            if response.is_success and exception_code == "0":
                return True
            failure = f"HTTP {response.status_code}"
            if (len(exception_code) <= 6 and exception_code.isascii()
                    and exception_code.isdigit() and exception_code != "0"):
                failure += f", ClickHouse code {int(exception_code)}"
            if response.status_code not in {408, 429, 502, 503, 504}:
                break
        except httpx.TimeoutException:
            failure = "transport timeout"
        except httpx.TransportError:
            failure = "transport error"
        if attempt < 2:
            await asyncio.sleep(0.15 * 2**attempt + random.uniform(0, 0.1))
    logger.warning("ClickHouse trace insert failed after %d attempt(s): %s", attempt + 1, failure)
    return False


async def ingest(request, workspace):
    slots = request.app.state.ingestion_slots
    if slots.locked():
        return otlp_error(429, "Ingestion capacity reached")
    async with slots:
        payload = bytearray()
        try:
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    if len(payload) + len(chunk) > MAX_BYTES:
                        return otlp_error(413, "Trace batch exceeds 4 MiB")
                    payload.extend(chunk)
        except TimeoutError:
            return otlp_error(503, "Trace upload timed out")
        try:
            rows = await asyncio.to_thread(
                decode_traces, bytes(payload), workspace, request.app.state.sampling_ratio
            )
        except (DecodeError, ValueError, OverflowError):
            return otlp_error(400, "Invalid OTLP trace batch")
        if rows and not await write_batch(request.app.state.client, rows):
            return otlp_error(503, "Trace storage temporarily unavailable")
        return protobuf_response(ExportTraceServiceResponse())
