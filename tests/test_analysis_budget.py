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
        "link_traces": [], "link_spans": [], "database_span": False, "http_client": False,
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
    monkeypatch.setattr(intelligence, "ENRICHMENT_SECONDS", .06)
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
                assert body["historical_incomplete"] and "Historical query reached its time limit." in body["partial_reasons"]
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
    monkeypatch.setattr(intelligence, "ENRICHMENT_SECONDS", .05)

    @asynccontextmanager
    async def database():
        raise intelligence.HTTPException(503, "Unavailable")
        yield

    monkeypatch.setattr(intelligence.accounts, "database", database)

    async def query(_request, sql, **_params):
        if sql == intelligence.GRAPH_SPAN_QUERY:
            return [span()]
        return [history_sample(i, _params["end"]) for i in range(45)]

    async def run():
        async with application(query) as client:
            try:
                for workspace in ("one", "one", "two"):
                    response = await client.post(PATH, headers={"fixture-workspace": workspace})
                    assert response.status_code == 200
                    assert response.json()["model"]["state"] == "preparing"
                assert started.is_set() and calls == 1
            finally:
                finished.set()

    asyncio.run(run())


def test_model_features_match_rollup_rules_for_duplicates_and_client_spans():
    root = span(0, failed=True)
    child = {**span(1, failed=False), "kind": "Client", "service": "payment", "http_client": True}
    database = {**span(2, failed=True), "database_span": True}
    assert intelligence.feature_from_spans([root, child, child, database]) == {
        "duration_ms": 1.0, "spans": 3, "services": 2, "errors": 2,
        "database_ms": .999998, "external_ms": .999999,
    }


def test_cold_history_completes_and_warm_history_is_reused(monkeypatch):
    calls = []
    model = SimpleNamespace(decision_function=lambda values: [.25])
    monkeypatch.setattr(intelligence, "fit", lambda *_args: model)

    @asynccontextmanager
    async def database():
        async def execute(*_args):
            async def fetchall():
                return []
            return SimpleNamespace(fetchall=fetchall)
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(intelligence.accounts, "database", database)

    async def query(_request, sql, **params):
        calls.append(sql)
        if sql == intelligence.GRAPH_SPAN_QUERY:
            return [span(failed=False)]
        await asyncio.sleep(.05)
        assert params["end"] <= START // 1_000_000
        return [history_sample(i, params["end"]) for i in range(45)]

    async def run():
        async with application(query) as client:
            initial = await client.post(PATH)
            assert initial.json()["model"]["state"] == "preparing"
            await wait_for_model(client)
            response = await client.post(PATH)
            assert response.json()["anomaly_score"] == .25
            assert response.json()["partial_reasons"] == []
        assert calls.count(intelligence.FEATURE_QUERY) == 1

    asyncio.run(run())


def test_training_over_ten_seconds_returns_baseline_and_reuses_model(monkeypatch):
    import threading

    import native
    from main import app as ingestion_app
    from test_native import batch

    key = "k" * 48
    for name, value in {
        "TRACEFORGE_MODE": "lite", "TRACEFORGE_MULTI_USER": "0", "TRACEFORGE_SAMPLING_RATIO": "1",
        "TRACEFORGE_TOKEN": "t" * 48, "TRACEFORGE_INGESTION_KEY": key,
        "CLICKHOUSE_URL": "http://localhost:8123", "CLICKHOUSE_READER_PASSWORD": "reader",
        "CLICKHOUSE_WRITER_PASSWORD": "writer",
    }.items():
        monkeypatch.setenv(name, value)

    async def confirm_write(_client, payload, _stats):
        assert payload
        return True

    monkeypatch.setattr(native, "write_batch", confirm_write)

    release = threading.Event()
    fits = []
    queries = []
    model = SimpleNamespace(decision_function=lambda values: [.25])

    def delayed_fit(history, _features):
        fits.append(len(history))
        assert release.wait(20)
        return model

    monkeypatch.setattr(intelligence, "fit", delayed_fit)
    monkeypatch.setattr(intelligence, "ENRICHMENT_SECONDS", .06)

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
        queries.append(params)
        return [
            dict(trace_id=f"{index + 2:032x}", start_ms=params["end"] - index - 1,
                 service="test-service", operation="GET", duration_ms=23,
                 spans=1, services=1, errors=0, external_ms=0, database_ms=0)
            for index in range(45)
        ]

    async def run():
        async with application(query) as client:
            try:
                for _ in range(2):
                    first = (await client.post(PATH)).json()
                    assert first["baseline"]["p95"] == 23
                    assert first["anomaly_score"] is None
                    assert first["model"]["state"] == "preparing"
                    assert not first["partial_reasons"]
                assert fits == [45] and len(queries) == 1
                async with ingestion_app.router.lifespan_context(ingestion_app), httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=ingestion_app), base_url="http://fixture",
                ) as ingest:
                    response = await ingest.post("/v1/traces", content=batch().SerializeToString(), headers={
                        "content-type": "application/x-protobuf", "authorization": f"Bearer {key}",
                    })
                    assert response.status_code == 200
                    assert response.headers["X-TraceForge-Stored-Spans"] == "1"
                    assert not release.is_set()
                await asyncio.sleep(10.1)
                assert (await client.post(PATH)).json()["model"]["state"] == "preparing"
            finally:
                release.set()
            for _ in range(2):
                later = await wait_for_model(client)
                assert later["anomaly_score"] == .25 and not later["partial_reasons"]
            assert fits == [45] and len(queries) == 1
            assert queries[0]["end"] <= START // 1_000_000

    asyncio.run(run())


def history_sample(index, end):
    return dict(trace_id=f"{index + 2:032x}", start_ms=end - index - 1,
                service="test-service", operation="GET", duration_ms=23,
                spans=1, services=1, errors=0, external_ms=0, database_ms=0)


async def wait_for_model(client):
    async with asyncio.timeout(3):
        while True:
            response = await client.post(PATH)
            assert response.status_code == 200
            result = response.json()
            if result["model"]["state"] != "preparing":
                return result
            await asyncio.sleep(.01)


def test_failed_training_retains_baseline_and_can_recover(monkeypatch):
    attempts = []

    def fit(_rows, _features):
        attempts.append(True)
        if len(attempts) == 1:
            raise RuntimeError("fixture fit failed")
        return SimpleNamespace(decision_function=lambda _values: [.25])

    @asynccontextmanager
    async def skip_storage(*_args):
        raise intelligence.HTTPException(503, "fixture storage unavailable")
        yield

    monkeypatch.setattr(intelligence, "fit", fit)
    monkeypatch.setattr(intelligence.accounts, "database", skip_storage)

    async def query(_request, sql, **params):
        if sql == intelligence.GRAPH_SPAN_QUERY:
            return [span(failed=False)]
        return [history_sample(index, params["end"]) for index in range(45)]

    async def run():
        async with application(query) as client:
            assert (await client.post(PATH)).json()["model"]["state"] == "preparing"
            failed = await wait_for_model(client)
            assert failed["model"]["state"] == "training_failed"
            assert failed["baseline"]["p95"] == 23
            assert (await client.post(PATH)).json()["model"]["state"] == "training_failed"
            assert len(attempts) == 1
            monkeypatch.setattr(intelligence, "TRAIN_RETRY_SECONDS", 0)
            assert (await client.post(PATH)).json()["model"]["state"] == "preparing"
            assert (await wait_for_model(client))["anomaly_score"] == .25
            assert len(attempts) == 2

    asyncio.run(run())


def test_expired_model_scores_while_refreshing_but_never_for_older_cutoff(monkeypatch):
    import threading

    clock = [0.0]
    fits = []
    refresh = threading.Event()
    real_monotonic = intelligence.time.monotonic

    def fit(rows, _features):
        fits.append(rows[-1]["start_ms"])
        if len(fits) > 1:
            assert refresh.wait(3)
        return SimpleNamespace(decision_function=lambda _values: [.25])

    @asynccontextmanager
    async def skip_storage():
        raise intelligence.HTTPException(503, "fixture storage unavailable")
        yield

    monkeypatch.setattr(intelligence, "fit", fit)
    monkeypatch.setattr(intelligence, "time", SimpleNamespace(monotonic=lambda: real_monotonic() + clock[0]))
    monkeypatch.setattr(intelligence.accounts, "database", skip_storage)

    async def query(request, sql, **params):
        if sql == intelligence.GRAPH_SPAN_QUERY:
            row = span(failed=False)
            if request.url.path.endswith(f"/{'2' * 32}/analyze"):
                offset = intelligence.CACHE_SECONDS * 1_000_000_000
                for key in ("start_ns", "end_ns"):
                    row[key] = str(int(row[key]) - offset)
            return [row]
        return [history_sample(index, params["end"]) for index in range(45)]

    async def run():
        async with application(query) as client:
            await client.post(PATH)
            assert (await wait_for_model(client))["anomaly_score"] == .25
            clock[0] = intelligence.CACHE_SECONDS + 1
            try:
                stale = (await client.post(PATH)).json()
                assert stale["model"]["state"] == "preparing"
                assert stale["anomaly_score"] == .25
                older = (await client.post(PATH.replace(TRACE, "2" * 32))).json()
                assert older["model"]["state"] == "preparing"
                assert older["anomaly_score"] is None
            finally:
                refresh.set()
            assert (await wait_for_model(client))["model"]["state"] == "ready"
            assert len(fits) == 2

    asyncio.run(run())


def test_overview_single_flight_cache_refresh_and_workspace_isolation(monkeypatch):
    import time

    calls = []
    entered, release = asyncio.Event(), asyncio.Event()
    clock = [0]
    monkeypatch.setattr(intelligence, "time", SimpleNamespace(
        monotonic=lambda: time.monotonic() + clock[0], time=time.time,
    ))

    async def query(_request, _sql, **params):
        calls.append(params)
        if len(calls) >= 2:
            entered.set()
        await release.wait()
        return []

    async def persist(*_args):
        return []

    async def ignore_model_metadata(*_args):
        return None

    monkeypatch.setattr(intelligence, "persist", persist)
    monkeypatch.setattr(intelligence, "initialize_storage", ignore_model_metadata)

    @asynccontextmanager
    async def database():
        async def execute(*_args):
            async def fetchone():
                return ("fixture-signature", {})
            return SimpleNamespace(rowcount=1, fetchone=fetchone)
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(intelligence.accounts, "database", database)
    path = "/api/v1/intelligence/overview"

    async def run():
        async with application(query) as client:
            first = asyncio.create_task(client.get(path))
            await asyncio.wait_for(entered.wait(), 2)
            joined = asyncio.create_task(client.get(path))
            await asyncio.sleep(.01)
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            release.set()
            response = await joined
            assert response.status_code == 200
            assert response.json()["cache_state"] == "joined"
            assert len(calls) == 2
            current = next(call for call in calls if call["limit"] == intelligence.WINDOW_LIMIT)
            history = next(call for call in calls if call["limit"] == intelligence.TRAIN_LIMIT)
            assert history["end"] <= current["start"]
            cached = (await client.get(path)).json()
            assert cached["cache_state"] == "hit"
            assert cached["generated_at"] == response.json()["generated_at"]
            separate = await client.get(path, headers={"fixture-workspace": "workspace-two"})
            assert separate.json()["cache_state"] == "computed"
            assert {call["workspace"] for call in calls} == {"workspace-one", "workspace-two"}
            refresh = (await client.get(path + "?refresh=true")).json()
            assert refresh["cache_state"] == "computed" and len(calls) == 5
            clock[0] += intelligence.OVERVIEW_SECONDS + 1
            refreshed = await client.get(path)
            assert refreshed.json()["cache_state"] == "computed" and len(calls) == 6
            await client.get(path, headers={"fixture-workspace": "workspace-two"})
            updated = await client.post("/api/v1/intelligence/incidents/fixture/state", json={"state": "resolved"})
            assert updated.status_code == 200
            unaffected = await client.get(path, headers={"fixture-workspace": "workspace-two"})
            assert unaffected.json()["cache_state"] == "hit"
            assert (await client.get(path)).json()["cache_state"] == "computed"

    asyncio.run(run())
