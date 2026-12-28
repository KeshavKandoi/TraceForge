import asyncio
import os
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from intelligence_api import create_router, persist
from intelligence import incident_groups
from test_intelligence import feature


@pytest.mark.skipif(not os.getenv("TF_DISPOSABLE_PG"), reason="Only run against disposable PostgreSQL")
def test_operator_resolution(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["TF_DISPOSABLE_PG"])
    events = [feature(10, 300, 1), feature(11, 320, 1)]
    groups = list(incident_groups(events))
    item = asyncio.run(persist("first", groups))[0]
    app = FastAPI()
    app.state.multi_user = True

    async def authorize(request: Request):
        request.state.workspace = "first"

    app.include_router(create_router(authorize, None))
    path = "/api/v1/intelligence/incidents/" + item["id"] + "/state"
    body = dict(state="resolved", resolution=dict(cause="slow query", action="optimize query",
                                                 recovery="latency recovered"))
    with TestClient(app) as client:
        assert client.post(path, json=body).status_code == 200
        assert client.post(path, json=dict(body, state="open")).status_code == 422
        assert client.post(path, json=dict(body, resolution={"cause": "untrusted"})).status_code == 422
        assert asyncio.run(persist("first", []))[0]["resolution"]["method"] == "operator"
        assert not asyncio.run(persist("second", []))
        assert client.post(path, json={"state": "open"}).status_code == 200
        assert asyncio.run(persist("first", []))[0]["resolution"] is None


@pytest.mark.skipif(not os.getenv("TF_DISPOSABLE_PG"), reason="Only use disposable PostgreSQL")
def test_deployment_order(monkeypatch):
    import accounts
    import repository
    monkeypatch.setenv("DATABASE_URL", os.environ["TF_DISPOSABLE_PG"])

    async def run():
        async with accounts.database() as conn:
            first = ("tenant", "org/app", "stage", "2024-01-01T00:00:00Z", 1, "a"*40)
            assert await repository.record(conn, first)
            assert not await repository.record(conn, first)
            assert await repository.record(conn, (*first[:4], 2, "b"*40))
            assert not await repository.record(conn, first)
    asyncio.run(run())
