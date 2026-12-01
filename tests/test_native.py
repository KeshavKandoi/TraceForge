import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

import native
from main import app


def batch():
    request = ExportTraceServiceRequest()
    group = request.resource_spans.add()
    group.resource.attributes.add(key=native.WORKSPACE).value.string_value = "spoofed"
    group.resource.attributes.add(key="service.name").value.string_value = "checkout"
    scope = group.scope_spans.add()
    scope.scope.name = "test"
    span = scope.spans.add(
        name="checkout", kind=2, trace_id=b"a" * 16, span_id=b"b" * 8,
        parent_span_id=b"c" * 8, start_time_unix_nano=1700000000000000123,
        end_time_unix_nano=1700000000000000129,
    )
    span.attributes.add(key="http.request.header.authorization").value.string_value = "secret"
    event = span.events.add(name="retry", time_unix_nano=1700000000000000124)
    event.attributes.add(key="password").value.string_value = "secret"
    scope.spans.add().CopyFrom(span)
    return request


def test_decode_preserves_clock_and_parent_and_removes_sensitive_data():
    rows = native.decode_traces(batch().SerializeToString(), "verified").splitlines()
    assert len(rows) == 1
    row = json.loads(rows[0])
    assert row["Timestamp"].endswith(".000000123")
    assert row["Duration"] == 6
    assert row["ParentSpanId"] == (b"c" * 8).hex()
    assert row["ResourceAttributes"][native.WORKSPACE] == "verified"
    assert row["SpanAttributes"] == {}
    assert row["Events.Attributes"] == [{}]


def test_invalid_id_rejected():
    request = batch()
    request.resource_spans[0].scope_spans[0].spans[0].trace_id = bytes(16)
    with pytest.raises(ValueError):
        native.decode_traces(request.SerializeToString(), "")


def test_lite_ingestion_acknowledges_only_confirmed_writes(monkeypatch, caplog):
    key = "b" * 48
    for name, value in {
        "TRACEFORGE_MODE": "lite",
        "TRACEFORGE_MULTI_USER": "0",
        "TRACEFORGE_TOKEN": "a" * 48,
        "TRACEFORGE_INGESTION_KEY": key,
        "CLICKHOUSE_URL": "http://localhost:8123",
        "CLICKHOUSE_READER_PASSWORD": "reader",
        "CLICKHOUSE_WRITER_PASSWORD": "writer",
    }.items():
        monkeypatch.setenv(name, value)
    replies = iter((
        httpx.Response(500, text="private-storage-response"),
        httpx.Response(200, headers={"X-ClickHouse-Exception-Code": "497"}),
        httpx.Response(200),
    ))

    async def insert(client, url, **kwargs):
        assert kwargs["params"]["query"].startswith("INSERT INTO otel_traces_lite")
        return next(replies)

    monkeypatch.setattr(httpx.AsyncClient, "post", insert)
    headers = {"content-type": "application/x-protobuf", "authorization": f"Bearer {key}"}
    with TestClient(app) as client:
        assert client.post("/v1/traces", content=b"\xff", headers=headers).status_code == 400
        assert client.post("/v1/traces", content=bytes(native.MAX_BYTES + 1), headers=headers).status_code == 413
        payload = batch().SerializeToString()
        assert client.post("/v1/traces", content=payload, headers=headers).status_code == 503
        assert client.post("/v1/traces", content=payload, headers=headers).status_code == 503
        assert client.post("/v1/traces", content=payload, headers=headers).status_code == 200
    assert "ClickHouse code 497" in caplog.text
    assert "private-storage-response" not in caplog.text


def test_deterministic_sampling_keeps_or_drops_whole_trace():
    request = batch()
    request.resource_spans[0].scope_spans[0].spans[1].span_id = b"d" * 8
    payload = request.SerializeToString()
    assert native.decode_traces(payload, "verified", 0) == b""
    assert len(native.decode_traces(payload, "verified", 1).splitlines()) == 2
    retained = native.decode_traces(payload, "verified", 0.5)
    assert len(retained.splitlines()) in {0, 2}
    assert retained == native.decode_traces(payload, "verified", 0.5)
