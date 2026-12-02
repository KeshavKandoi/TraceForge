import sys
from pathlib import Path

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from main import app
from queries import trace_search

TOKEN = "0" * 48
TRACE = "a" * 32


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TRACEFORGE_TOKEN", TOKEN)
    with TestClient(app) as client:
        yield client


def get(client, path):
    return client.get(path, headers={"Authorization": f"Bearer {TOKEN}"})


def test_authentication(client):
    assert client.get("/api/v1/traces").status_code == 401
    assert client.get("/api/v1/traces", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_postgres_health_without_database_url(client, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    result = client.get("/health/postgres")
    assert result.status_code == 503
    assert result.json() == {"detail": "PostgreSQL is not configured"}


def test_postgres_health_hides_connection_details(client, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://db.invalid/traceforge")

    async def fail(*args, **kwargs):
        raise psycopg.OperationalError("private connection details")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", fail)
    result = client.get("/health/postgres")
    assert result.status_code == 503
    assert result.json() == {"detail": "PostgreSQL temporarily unavailable"}


def test_remote_ingestion_disabled_without_key(client):
    assert client.post("/v1/traces").status_code == 404
    assert get(client, "/api/v1/integrations/ingestion-key").status_code == 404


def test_remote_ingestion_checks_key_and_forwards_otlp(monkeypatch):
    key = "ingest-" + "1" * 32
    monkeypatch.setenv("TRACEFORGE_TOKEN", TOKEN)
    monkeypatch.setenv("TRACEFORGE_INGESTION_KEY", key)
    with TestClient(app) as client:
        assert client.get("/api/v1/integrations/ingestion-key").status_code == 401
        connection = get(client, "/api/v1/integrations/ingestion-key")
        assert connection.json() == {"key": key}
        assert connection.headers["cache-control"] == "no-store"

        async def export(url, *, content, headers):
            assert url.endswith("/v1/traces")
            assert content == b"batch"
            assert headers == {"content-type": "application/x-protobuf"}
            return httpx.Response(200, content=b"")

        monkeypatch.setattr(app.state.client, "post", export)
        assert client.post("/v1/traces", headers={"authorization": f"Bearer {TOKEN}"}).status_code == 401
        headers = {"authorization": f"Bearer {key}"}
        assert client.post("/v1/traces", headers=headers).status_code == 415
        headers["content-type"] = "application/x-protobuf"
        assert client.post("/v1/traces", headers=headers, content=b"0" * (4 * 1024 * 1024 + 1)).status_code == 413
        response = client.post("/v1/traces", headers=headers, content=b"batch")
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/x-protobuf"


@pytest.mark.parametrize("target", ["/traces?minutes=0", "/traces?limit=101", "/traces?cursor=ZZ",
                                    "/traces?minimum_ms=-1", "/traces/invalid"])
def test_validation(client, target):
    assert get(client, "/api/v1" + target).status_code == 422


def test_search_binds_user_input():
    sql, params = trace_search(15, 2, "a' OR 1", "lookup", False, (42, TRACE), 10)
    assert "a' OR 1" not in sql
    assert "ServiceName = {service:String}" in sql
    assert params == {"minutes": 15, "limit": 3, "minimum_ms": 10, "service": "a' OR 1",
                      "operation": "lookup", "error": 0, "start": 42, "cursor_id": TRACE}


def test_cursor(client, monkeypatch):
    item = dict(start_ns="1700000000000000000", trace_id=TRACE, operation="root", failed=0,
                services=["demo"], duration_ms=2.0, span_count=3)

    async def post(*args, **kwargs):
        assert kwargs["params"]["param_limit"] == 2
        return httpx.Response(200, request=httpx.Request("POST", "http://localhost"),
                              json={"data": [item, {**item, "trace_id": "b" * 32}]})

    monkeypatch.setattr(app.state.client, "post", post)
    result = get(client, "/api/v1/traces?limit=1")
    assert result.status_code == 200
    assert result.json()["next_cursor"] == f"{item['start_ns']}.{TRACE}"


def test_storage_errors_are_private(client, monkeypatch):
    async def fail(*args, **kwargs):
        raise httpx.ConnectError("internal host and database credentials")

    monkeypatch.setattr(app.state.client, "post", fail)
    result = get(client, "/api/v1/traces")
    assert result.status_code == 503
    assert result.json() == {"detail": "Trace storage temporarily unavailable"}


def test_detail_deduplicates_spans(client, monkeypatch):
    async def post(*args, **kwargs):
        assert kwargs["params"]["param_trace_id"] == TRACE
        return httpx.Response(200, request=httpx.Request("POST", "http://localhost"),
                              json={"data": [{"span_id": "one"}, {"span_id": "one"}, {"span_id": "two"}]})

    monkeypatch.setattr(app.state.client, "post", post)
    assert [item["span_id"] for item in get(client, f"/api/v1/traces/{TRACE}").json()["spans"]] == ["one", "two"]


def test_attribute_filter_requires_key_and_value(client):
    assert get(client, "/api/v1/traces?attribute_key=http.route").status_code == 422


def test_http_and_attribute_filters_use_parameters():
    sql, params = trace_search(15, 2, None, None, None, None, 0, route="/orders/{id}",
                              method="GET", attribute_key="customer.tier", attribute_value="")
    assert "mapContains(SpanAttributes, {attribute_key:String})" in sql
    assert params["attribute_value"] == ""
    assert params["route"] == "/orders/{id}"
    assert params["method"] == "GET"


def test_password_hash_capacity_stays_reserved_until_worker_finishes(monkeypatch):
    import asyncio
    import threading

    import accounts
    from fastapi import HTTPException

    entered = threading.Event()
    finish = threading.Event()

    def hash_in_worker(*_):
        entered.set()
        assert finish.wait(5)
        return "done"

    async def run():
        semaphore = asyncio.Semaphore(1)
        monkeypatch.setattr(accounts, "password_slots", semaphore)
        monkeypatch.setattr(accounts, "password_hash", hash_in_worker)
        request = asyncio.create_task(accounts.hash_password("fixture", b"salt"))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            with pytest.raises(HTTPException) as busy:
                await accounts.hash_password("fixture", b"salt")
            assert busy.value.status_code == 429
        finally:
            finish.set()
        async with asyncio.timeout(3):
            while semaphore.locked():
                await asyncio.sleep(.01)
        assert await accounts.hash_password("fixture", b"salt") == "done"

    asyncio.run(run())
