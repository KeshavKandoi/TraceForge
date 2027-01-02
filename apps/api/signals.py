"""Independent OTLP signals. Discard arbitrary payloads and dimensions."""
import asyncio
import hashlib
import json
import math
import os
import re
import time

import httpx
from fastapi import HTTPException
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from starlette.responses import Response

import native

TYPES = {"logs": ExportLogsServiceRequest, "metrics": ExportMetricsServiceRequest}


def label(value):
    return value if re.fullmatch(r"[a-zA-Z0-9_.:-]{1,96}", value) and native.allowed(value) else "unknown"


def records(batch, kind):
    for resource in getattr(batch, "resource_" + kind):
        attrs = native.attributes(resource.resource.attributes)
        service = label(attrs.get("service.name", ""))
        version = label(attrs.get("service.version", ""))
        for scope in getattr(resource, "scope_" + kind):
            if kind == "logs":
                for log in scope.log_records:
                    fields = native.attributes(log.attributes)
                    name = label(fields.get("exception.type") or fields.get("event.name", "log"))
                    trace = log.trace_id.hex() if len(log.trace_id) == 16 and any(log.trace_id) else ""
                    span = log.span_id.hex() if len(log.span_id) == 8 and any(log.span_id) else ""
                    yield service, version, log.time_unix_nano or log.observed_time_unix_nano, trace, span, "log", name, log.severity_number, 0
            else:
                for metric in scope.metrics:
                    mode = metric.WhichOneof("data")
                    if mode not in ("gauge", "sum", "histogram", "exponential_histogram"):
                        raise ValueError
                    for point in getattr(metric, mode).data_points:
                        if point.flags & 1:
                            continue
                        if mode in ("histogram", "exponential_histogram"):
                            base = (service, version, point.time_unix_nano, "", "")
                            yield *base, mode+".count", label(metric.name), 0, point.count
                            if point.HasField("sum"):
                                yield *base, mode+".sum", label(metric.name), 0, point.sum
                            continue
                        if not point.WhichOneof("value"):
                            raise ValueError
                        yield service, version, point.time_unix_nano, "", "", mode, label(metric.name), 0, getattr(point, point.WhichOneof("value"))


def normalize(payload, kind, workspace):
    batch = TYPES[kind].FromString(payload)
    rows = []
    now = time.time_ns()
    for service, version, stamp, trace, span, signal, name, severity, value in records(batch, kind):
        if len(rows) >= 1000 or not math.isfinite(value) or not 0 <= severity <= 24:
            raise ValueError
        stamp = stamp or now
        if not now - 604800_000_000_000 <= stamp <= now + 300_000_000_000:
            raise ValueError
        fingerprint = hashlib.sha256(f"{workspace}|{service}|{signal}|{name}".encode()).hexdigest()[:24]
        rows.append(json.dumps(dict(Workspace=workspace, Recorded=native.timestamp(stamp)[:23],
                                    Service=service, Revision=version, Trace=trace, Span=span,
                                    Signal=signal, Label=name, Severity=severity, Reading=value,
                                    Fingerprint=fingerprint)))
    return "\n".join(rows).encode()


async def ingest(request, workspace, kind):
    headers = request.headers
    if headers.get("content-type", "").split(";")[0].lower() != "application/x-protobuf" or headers.get("content-encoding", "identity") != "identity":
        return native.otlp_error(415, "Use uncompressed OTLP protobuf")
    slots = request.app.state.ingestion_slots
    if slots.locked():
        return native.otlp_error(429, "Busy")
    async with slots:
        data = bytearray()
        try:
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > 262144:
                        return native.otlp_error(413, "Batch exceeds 256 KiB")
                    data.extend(chunk)
            body = await asyncio.to_thread(normalize, bytes(data), kind, workspace)
            if body:
                store = getattr(request.app.state, "tinybird", None)
                if store:
                    from tinybird_store import SIGNALS
                    await store.write(request.app.state.client, SIGNALS, body, workspace)
                else:
                    if not os.getenv("CLICKHOUSE_WRITER_PASSWORD"):
                        return native.otlp_error(503, "Signal writer unavailable")
                    result = await native.writer_query(request.app.state.client,
                        "INSERT INTO tf_signals FORMAT JSONEachRow", content=body)
                    if not result.is_success or result.headers.get("x-clickhouse-exception-code", "0") != "0":
                        raise HTTPException(503, "Signal storage unavailable")
            if body:
                native.record_delivery(request.app.state, workspace, True)
        except HTTPException as error:
            native.record_delivery(request.app.state, workspace, False)
            return native.otlp_error(error.status_code, error.detail, error.headers)
        except (DecodeError, ValueError, OverflowError):
            return native.otlp_error(400, "Invalid or unsupported signal batch")
        except (TimeoutError, httpx.HTTPError, KeyError):
            native.record_delivery(request.app.state, workspace, False)
            return native.otlp_error(503, "Signal storage unavailable")
    return Response(content=b"", media_type="application/x-protobuf")


async def explore(request, query, trace_id, severity):
    params = dict(tenant=request.state.workspace, severity=severity)
    condition = "Recorded >= now() - INTERVAL 1 HOUR"
    if trace_id:
        params["selected"] = trace_id
        condition = """(Trace = {selected:String} OR (Signal != 'log' AND
          (Service, toStartOfMinute(Recorded)) IN (
            SELECT ServiceName, toStartOfMinute(Timestamp) FROM otel_traces
            WHERE TraceId = {selected:String} AND ResourceAttributes['traceforge.workspace_id'] = {tenant:String}
            LIMIT 5000)))"""
    return await query(request, """
        SELECT Service, Revision, Trace, Span, Signal, Label, Severity, Fingerprint,
               toStartOfMinute(Recorded) AS minute, count() AS samples,
               min(Reading) AS low, max(Reading) AS high, avg(Reading) AS mean
        FROM tf_signals WHERE Workspace = {tenant:String}
        AND (Signal != 'log' OR Severity >= {severity:UInt8}) AND """ + condition + """
        GROUP BY Service, Revision, Trace, Span, Signal, Label, Severity, Fingerprint, minute
        ORDER BY minute DESC LIMIT 101""", **params)
