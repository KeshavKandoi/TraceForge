"""Bounded OTLP/HTTP trace ingestion for Lite deployments."""
import asyncio
import hashlib
import json
import logging
import os
import random
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import httpx
from fastapi import HTTPException
from google.protobuf.message import DecodeError
from google.rpc.status_pb2 import Status
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status as SpanStatus
from starlette.responses import Response

logger = logging.getLogger(__name__)

RAW_TARGET_ATTRIBUTES = {
    "url.full", "url.original", "url.path", "url.query", "http.url", "http.target", "http.request.target",
}
HEADER_PREFIXES = ("http.request.header.", "http.response.header.")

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


def otlp_error(status, message, headers=None):
    response = protobuf_response(Status(code={400: 3, 401: 16, 404: 5, 413: 8, 415: 3,
                                          429: 8, 503: 14}[status], message=message), status)
    if headers and "Retry-After" in headers:
        response.headers["Retry-After"] = headers["Retry-After"]
    return response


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


def private_target_attribute(key):
    key = key.lower()
    return key in RAW_TARGET_ATTRIBUTES or key.startswith(HEADER_PREFIXES)


def allowed(key):
    return key != WORKSPACE and not SENSITIVE.search(key) and not private_target_attribute(key)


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
    whole_second = datetime.fromtimestamp(seconds, timezone.utc).isoformat(" ", timespec="seconds")[:-6]
    return f"{whole_second}.{nanos:09d}"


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
    sanitized = attributes(span.attributes)
    if span.kind == Span.SpanKind.SPAN_KIND_SERVER and (
        sanitized.get("http.request.method") or sanitized.get("http.method")
    ) == "OPTIONS":
        header_keys = {item.key.lower() for item in span.attributes[:128] if item.value.ByteSize()}
        if {"http.request.header.origin", "http.request.header.access_control_request_method"} <= header_keys:
            sanitized["traceforge.http.preflight"] = "true"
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
        "SpanAttributes": sanitized,
        "Duration": span.end_time_unix_nano - span.start_time_unix_nano,
        "StatusCode": SpanStatus.StatusCode.Name(span.status.code).removeprefix("STATUS_CODE_").title(),
        "Events.Timestamp": [timestamp(event.time_unix_nano) for event in span.events],
        "Events.Name": [event.name[:512] for event in span.events],
        "Events.Attributes": [attributes(event.attributes) for event in span.events],
        "Links.TraceId": [identifier(link.trace_id, 16) for link in span.links],
        "Links.SpanId": [identifier(link.span_id, 8) for link in span.links],
        "Links.Attributes": [attributes(link.attributes) for link in span.links],
    }


@dataclass(frozen=True)
class Batch:
    payload: bytes
    decoded: int
    sampled_out: int
    retained: int
    duplicates: int


def normalize_traces(payload, workspace, ratio=1):
    batch = ExportTraceServiceRequest.FromString(payload)
    rows = {}
    total_bytes = 0
    count = sampled_out = duplicates = 0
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
                    sampled_out += 1
                    continue
                encoded = json.dumps(row, separators=(",", ":")).encode() + b"\n"
                identity = (row["TraceId"], row["SpanId"])
                duplicates += int(identity in rows)
                total_bytes += len(encoded) - len(rows.get(identity, b""))
                if total_bytes > 2 * MAX_BYTES:
                    raise ValueError("Normalized batch exceeds limit")
                rows[identity] = encoded
    return Batch(b"".join(rows.values()), count, sampled_out, len(rows), duplicates)


def decode_traces(payload, workspace, ratio=1):
    return normalize_traces(payload, workspace, ratio).payload


async def writer_ready(client):
    try:
        response = await writer_query(client, "CHECK GRANT INSERT ON otel_traces_lite")
        return response.is_success and response.text.strip() == "1"
    except httpx.HTTPError:
        return False


async def writer_query(client, query, **options):
    return await client.post(
        os.environ["CLICKHOUSE_URL"],
        auth=(os.getenv("CLICKHOUSE_WRITER_USER", "trace_ingest"), os.environ["CLICKHOUSE_WRITER_PASSWORD"]),
        params={"database": os.getenv("CLICKHOUSE_DATABASE", "traceforge"), "query": query,
                "wait_end_of_query": 1, **options.pop("parameters", {})},
        **options,
    )


async def write_batch(client, payload, stats):
    for attempt in range(3):
        stats["insert_attempts"] = attempt + 1
        stats["clickhouse_status"] = stats["clickhouse_exception_code"] = None
        try:
            response = await writer_query(
                client, "INSERT INTO otel_traces_lite FORMAT JSONEachRow",
                parameters={"async_insert": 0}, content=payload,
            )
            exception_code = response.headers.get("x-clickhouse-exception-code", "0")
            stats["clickhouse_status"] = response.status_code
            stats["clickhouse_exception_code"] = (
                int(exception_code) if re.fullmatch(r"[0-9]{1,6}", exception_code) else None
            )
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
    stats["storage_failure"] = failure
    return False


async def ingest(request, workspace):
    stats = request.state.ingestion_stats
    slots = request.app.state.ingestion_slots
    if slots.locked():
        return otlp_error(429, "Ingestion capacity reached")
    async with slots:
        payload = bytearray()
        try:
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    stats["payload_bytes"] += len(chunk)
                    if stats["payload_bytes"] > MAX_BYTES:
                        return otlp_error(413, "Trace batch exceeds 4 MiB")
                    payload.extend(chunk)
        except TimeoutError:
            return otlp_error(503, "Trace upload timed out")
        try:
            batch = await asyncio.to_thread(
                normalize_traces, bytes(payload), workspace, stats["sampling_ratio"]
            )
        except (DecodeError, ValueError, OverflowError):
            stats["outcome"] = "invalid_payload"
            return otlp_error(400, "Invalid OTLP trace batch")
        stats.update(decoded=batch.decoded, sampled_out=batch.sampled_out,
                     retained=batch.retained, deduplicated=batch.duplicates)
        if batch.retained:
            stats["attempted_rows"] = batch.retained
            store = getattr(request.app.state, "tinybird", None)
            if store:
                from tinybird_store import TRACES
                try:
                    stored = await store.write(request.app.state.client, TRACES, batch.payload, workspace)
                except HTTPException as error:
                    stats.update(outcome="storage_error", rejected=batch.retained)
                    return otlp_error(error.status_code, error.detail, error.headers)
            else:
                stored = await write_batch(request.app.state.client, batch.payload, stats)
            if not stored:
                stats.update(outcome="storage_failed", rejected=batch.retained)
                return otlp_error(503, "Trace storage temporarily unavailable")
            stats.update(outcome="stored", storage_acknowledged=True)
        else:
            stats["outcome"] = "sampled_out" if batch.decoded else "empty"
        response = protobuf_response(ExportTraceServiceResponse())
        response.headers["X-TraceForge-Decoded-Spans"] = str(batch.decoded)
        response.headers["X-TraceForge-Stored-Spans"] = str(batch.retained)
        return response


def begin_ingestion(request):
    request.state.ingestion_stats = {
        "request_id": uuid.uuid4().hex, "payload_bytes": 0, "decoded": 0,
        "sampling_ratio": request.app.state.sampling_ratio,
        "sampled_out": 0, "retained": 0, "deduplicated": 0, "attempted_rows": 0,
        "insert_attempts": 0, "storage_acknowledged": False, "rejected": 0,
        "clickhouse_status": None, "clickhouse_exception_code": None,
    }
    return time.monotonic()


def record_delivery(state, workspace, success):
    if not hasattr(state, "delivery"):
        state.delivery = {}
    if workspace not in state.delivery and len(state.delivery) >= 1024:
        state.delivery.pop(next(iter(state.delivery)))
    state.delivery[workspace] = (time.time(), success)


def delivery_status(state, workspace):
    stamp, ok = getattr(state, "delivery", {}).get(workspace, (None, False))
    if stamp is None:
        status = "unknown"
    elif time.time() - stamp > 3600:
        status = "stale"
    else:
        status = "acknowledged" if ok else "failed"
    return {"status": status, "timestamp": stamp, "writerUnavailable": status == "failed"}


def finish_ingestion(request, started, response=None):
    stats = request.state.ingestion_stats
    status = response.status_code if response is not None else 500
    if response is not None:
        response.headers["X-TraceForge-Request-ID"] = stats["request_id"]
        response.headers["X-TraceForge-Ingestion-Mode"] = "lite"
    stats.update(http_status=status, duration_ms=round((time.monotonic() - started) * 1000, 1))
    stats.setdefault("outcome", "rejected")
    state = request.app.state
    workspace = getattr(request.state, "ingestion_workspace", None)
    if workspace is not None and stats["attempted_rows"] and (stats["storage_acknowledged"] or status >= 429):
        record_delivery(state, workspace, stats["storage_acknowledged"])
    if stats["storage_acknowledged"]:
        state.last_ingestion_ack = time.time()
    if status >= 500:
        state.last_ingestion_failure = time.time()
    log_enabled = os.getenv("TRACEFORGE_INGESTION_DIAGNOSTICS") == "1" or status >= 500
    now = time.monotonic()
    throttle = "last_ingestion_error_log" if status >= 500 else "last_ingestion_log"
    if log_enabled and now - getattr(state, throttle, -1) >= 1:
        setattr(state, throttle, now)
        logger.log(logging.WARNING if status >= 500 else logging.INFO,
                   "traceforge.ingestion %s", json.dumps(stats, separators=(",", ":")))
