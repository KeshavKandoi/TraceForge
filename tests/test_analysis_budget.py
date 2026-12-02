"""Exercise investigation deadlines with controlled dependencies and an ASGI client."""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request

import intelligence_api as intelligence

TRACE = "1" * 32
START = 1700000000000000000


def span(index=0, failed=True):
    return {
        "span_id": f"{index + 1:016x}", "parent_id": f"{index:016x}" if index else "",
        "start_ns": str(START + index), "end_ns": str(START + 1000000),
        "service": "test-service", "operation": "GET", "failed": failed, "kind": "Server",
        "exception_observed": failed, "http_status_class": 5 if failed else 2,
        "link_traces": [], "link_spans": [], "database_span": False,
    }


def application(query):
    app = FastAPI()
    app.state.multi_user = True

    async def authorize(request: Request):
        request.state.workspace = request.headers.get("fixture-workspace", "workspace-one")

    app.include_router(intelligence.create_router(authorize, query))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture")


PATH = f"/api/v1/intelligence/traces/{TRACE}/analyze"


def test_slow_enrichments_return_recorded_graph_and_release_admission(monkeypatch, caplog):
    monkeypatch.setattr(intelligence, "OPTIONAL_SECONDS", .06)
    monkeypatch.setattr(intelligence, "INCIDENT_SECONDS", .03)

    async def query(_request, sql, **_params):
        if sql == intelligence.GRAPH_SPAN_QUERY:
            return [span(index) for index in range(1000)]
        await asyncio.sleep(2)

    @asynccontextmanager
    async def connection():
        await asyncio.sleep(2)
        yield None

    monkeypatch.setattr(intelligence.accounts, "database", connection)
    caplog.set_level("INFO", logger=intelligence.LOG.name)

    async def run():
        async with application(query) as client:
            for _ in range(2):
                response = await client.post(PATH)
                assert response.status_code == 200
                body = response.json()
                assert body["significant_issue"] and len(body["graph"]["exclusive_ms"]) == 1000
                assert len(body["partial_reasons"]) == 2
                assert body["anomaly_score"] is None

    asyncio.run(run())
    assert all(f"stage={stage}" in caplog.text for stage in ("trace_query", "graph", "history_query",
                                                            "postgres_connect", "incidents", "analysis_total"))
    assert TRACE not in caplog.text and "workspace-one" not in caplog.text


def test_storage_retries_after_failed_bootstrap_and_history_cache_respects_workspace(monkeypatch):
    history_workspaces = []
    initializations = 0

    async def query(request, sql, **params):
        if sql == intelligence.GRAPH_SPAN_QUERY:
            return [span(failed=False)]
        assert params["end"] <= START // 1_000_000
        history_workspaces.append(request.state.workspace)
        return []

    async def execute(sql, _params=None):
        nonlocal initializations
        if sql == intelligence.INCIDENT_SCHEMA:
            initializations += 1
            if initializations == 1:
                raise intelligence.HTTPException(503, "Unavailable")

        async def fetchall():
            return []

        return SimpleNamespace(fetchall=fetchall)

    @asynccontextmanager
    async def connection():
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(intelligence.accounts, "database", connection)

    async def run():
        async with application(query) as first:
            for workspace in ("workspace-one", "workspace-one", "workspace-two"):
                response = await first.post(PATH, headers={"fixture-workspace": workspace})
                assert response.status_code == 200
                assert response.json()["model"]["state"] == "insufficient_data"
                assert not response.json()["significant_issue"]
            assert initializations == 2
            assert history_workspaces == ["workspace-one", "workspace-two"]
        # A recreated router has fresh cache and bootstrap state.
        async with application(query) as restarted:
            assert (await restarted.post(PATH)).status_code == 200
        assert initializations == 3
        assert history_workspaces.count("workspace-one") == 2

    asyncio.run(run())


def test_workspace_admission_rejects_concurrent_analysis(monkeypatch):
    @asynccontextmanager
    async def connection():
        raise intelligence.HTTPException(503, "Unavailable")
        yield

    monkeypatch.setattr(intelligence.accounts, "database", connection)

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def query(_request, sql, **_params):
            if sql == intelligence.GRAPH_SPAN_QUERY:
                entered.set()
                await release.wait()
                return [span()]
            return []

        async with application(query) as client:
            work = asyncio.create_task(client.post(PATH))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                assert (await client.post(PATH)).status_code == 429
            finally:
                release.set()
                assert (await work).status_code == 200

    asyncio.run(run())


def test_expired_cache_reloads_the_same_historical_cutoff(monkeypatch):
    history_queries = []
    clock = [100.0]
    monkeypatch.setattr(intelligence, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    @asynccontextmanager
    async def database():
        async def execute(*_args):
            async def fetchall():
                return []
            return SimpleNamespace(fetchall=fetchall)
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(intelligence.accounts, "database", database)

    async def query(_request, sql, **params):
        if sql == intelligence.GRAPH_SPAN_QUERY:
            return [span(failed=False)]
        history_queries.append((params["start"], params["end"]))
        return []

    async def run():
        async with application(query) as client:
            assert (await client.post(PATH)).status_code == 200
            clock[0] += intelligence.CACHE_SECONDS - 1
            assert (await client.post(PATH)).status_code == 200
            assert len(history_queries) == 1
            clock[0] += 2
            assert (await client.post(PATH)).status_code == 200
            assert history_queries == [history_queries[0]] * 2

    asyncio.run(run())


def test_timed_out_training_keeps_cpu_admission_bounded(monkeypatch):
    import threading

    started = threading.Event()
    finished = threading.Event()
    calls = 0

    def slow_fit(*_args):
        nonlocal calls
        calls += 1
        started.set()
        finished.wait(3)

    monkeypatch.setattr(intelligence, "fit", slow_fit)
    monkeypatch.setattr(intelligence, "OPTIONAL_SECONDS", .05)

    @asynccontextmanager
    async def database():
        raise intelligence.HTTPException(503, "Unavailable")
        yield

    monkeypatch.setattr(intelligence.accounts, "database", database)

    async def query(_request, sql, **_params):
        return [span()] if sql == intelligence.GRAPH_SPAN_QUERY else []

    async def run():
        async with application(query) as client:
            try:
                for index in range(2):
                    response = await client.post(PATH, headers={"fixture-workspace": str(index)})
                    assert response.status_code == 200
                    assert response.json()["partial_reasons"]
                assert started.is_set() and calls == 2
                assert (await client.post(PATH, headers={"fixture-workspace": "third"})).status_code == 429
            finally:
                finished.set()

    asyncio.run(run())
