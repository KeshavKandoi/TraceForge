from evidence import rank, ranking_engine
import asyncio
import tinybird_store
import logging
import math
import os
import resource
import secrets
import sys
import time
from contextlib import asynccontextmanager
from typing import Annotated, Any

import httpx
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

import accounts
import native
from intelligence import ANALYSIS_RUN
from intelligence_api import create_router

from queries import (
    GRAPH_QUERY, REMOTE_DEPENDENCIES_QUERY, LITE_METRICS_QUERY, OVERVIEW_OPERATIONS_QUERY, OVERVIEW_QUERY,
    OVERVIEW_SERVICES_QUERY, OVERVIEW_TRENDS_QUERY, SPAN_QUERY, TRACE_ID, WORKSPACE_FILTER, trace_search,
)

bearer = HTTPBearer(auto_error=False)
analysis_log = logging.getLogger("uvicorn.error.intelligence")


@asynccontextmanager
async def lifespan(app: FastAPI):
    backend = os.getenv("TELEMETRY_STORAGE_BACKEND", "clickhouse").strip().lower()
    if backend not in {"tinybird", "clickhouse"}:
        raise RuntimeError("Choose tinybird or clickhouse for TELEMETRY_STORAGE_BACKEND")
    app.state.storage_backend = backend
    app.state.tinybird = tinybird_store.Tinybird() if backend == "tinybird" else None
    # Tinybird uses the existing authenticated direct OTLP decoder in either deployment.
    app.state.mode = "lite" if app.state.tinybird else os.getenv("TRACEFORGE_MODE", "standard")
    if app.state.mode not in {"standard", "lite"}:
        raise RuntimeError("TRACEFORGE_MODE must be standard or lite")
    if app.state.mode == "lite":
        if not app.state.tinybird:
            native.validate_config()
        app.state.sampling_ratio = native.sampling_ratio()
    app.state.ingestion_slots = asyncio.Semaphore(4)
    token = os.environ.get("TRACEFORGE_TOKEN", "")
    if len(token) < 32 or token.startswith("replace-with-"):
        raise RuntimeError("Set TRACEFORGE_TOKEN to a random secret of at least 32 characters")
    ingestion_key = os.getenv("TRACEFORGE_INGESTION_KEY", "")
    if ingestion_key and (len(ingestion_key) < 32 or ingestion_key == token):
        raise RuntimeError("Use a separate random TRACEFORGE_INGESTION_KEY of at least 32 characters")
    if app.state.mode == "lite" and not ingestion_key:
        raise RuntimeError("Set TRACEFORGE_INGESTION_KEY in Lite mode")
    app.state.multi_user = os.getenv("TRACEFORGE_MULTI_USER") == "1"
    if app.state.multi_user:
        if not os.getenv("DATABASE_URL"):
            raise RuntimeError("Set DATABASE_URL for account storage")
        if not ingestion_key:
            raise RuntimeError("Set TRACEFORGE_INGESTION_KEY to sign workspace credentials")
        await accounts.initialize()
        if app.state.tinybird and app.state.tinybird.shared:
            await asyncio.to_thread(app.state.tinybird.shared.initialize)
    app.state.delivery = {}
    app.state.last_ingestion_ack = None
    app.state.last_ingestion_failure = None
    app.state.token = token
    app.state.ingestion_key = ingestion_key
    async with httpx.AsyncClient(timeout=8, limits=httpx.Limits(max_connections=20)) as client:
        app.state.client = client
        store = app.state.tinybird
        replay = asyncio.create_task(store.recover(client)) if store and store.journal else None
        worker = None
        if (app.state.multi_user and os.getenv("TRACEFORGE_MONITOR_WORKSPACES")
                and os.getenv("TRACEFORGE_INTELLIGENCE","1") == "1"):
            worker = asyncio.create_task(investigation_router.monitor_workspaces(app))
        try:
            yield
        finally:
            if replay:
                replay.cancel()
                await asyncio.gather(replay,return_exceptions=True)
            if worker:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)


app = FastAPI(title="TraceForge", version="0.1.0", lifespan=lifespan)
app.include_router(accounts.router)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if request.url.path == "/api/v1/auth/password":
        return JSONResponse({"detail": "Enter your current password and a new password of at least 12 characters."}, status_code=422)
    if request.url.path == "/api/v1/auth/signup" and any(
        item["loc"] == ("body", "username") for item in error.errors()
    ):
        return JSONResponse({"detail": "Use 2–40 characters for your username. Start with a letter or number."}, status_code=422)
    if request.url.path.startswith("/api/v1/auth/"):
        return JSONResponse({"detail": "Enter a valid email and a password of at least 12 characters."}, status_code=422)
    return await request_validation_exception_handler(request, error)


async def authorize(request: Request, credential: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if request.app.state.multi_user:
        request.state.workspace = await accounts.workspace_for_session(request)
        return
    request.state.workspace = ""
    if credential is None or not secrets.compare_digest(
        credential.credentials.encode(), request.app.state.token.encode()
    ):
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})


async def clickhouse(request: Request, sql: str, **parameters):
    store = getattr(request.app.state, "tinybird", None)
    if store:
        deadline = getattr(request.state, "query_deadline", None)
        if deadline is None:
            hint = getattr(request, "headers", {}).get("x-traceforge-timeout-ms", "11000")
            milliseconds = int(hint) if hint.isascii() and hint.isdecimal() and len(hint) <= 5 else 11000
            deadline = asyncio.get_running_loop().time() + min(milliseconds, 11000) / 1000
            request.state.query_deadline = deadline
        try:
            async with asyncio.timeout_at(deadline):
                return await store.query(request.app.state.client, sql, parameters, request.state.workspace)
        except TimeoutError:
            raise HTTPException(503, "Telemetry request deadline exceeded") from None
    lite = getattr(request.app.state, "mode", "standard") == "lite"
    if lite:
        # Query text is internal and all user inputs are ClickHouse parameters.
        sql = sql.replace("otel_traces", "otel_traces_lite_read").replace(
            "ResourceAttributes['traceforge.workspace_id']", "WorkspaceId"
        )
    run = ANALYSIS_RUN.get()
    profile = run != "-" and analysis_log.isEnabledFor(logging.INFO)
    started = time.monotonic()
    connect_started = None
    connect_ms = 0.0

    async def trace_connection(event, _info):
        nonlocal connect_started, connect_ms
        if event in {"connection.connect_tcp.started", "connection.start_tls.started"}:
            connect_started = time.monotonic()
        elif connect_started is not None and event in {"connection.connect_tcp.complete", "connection.start_tls.complete"}:
            connect_ms += (time.monotonic() - connect_started) * 1000

    try:
        response = await request.app.state.client.post(
            os.getenv("CLICKHOUSE_URL", "http://localhost:8123"),
            auth=(os.getenv("CLICKHOUSE_READER_USER", "trace_reader") if lite else "trace_reader",
                  os.getenv("CLICKHOUSE_READER_PASSWORD", "")),
            params={
                "database": os.getenv("CLICKHOUSE_DATABASE", "traceforge") if lite else "traceforge",
                "max_execution_time": 5,
                "max_rows_to_read": 5000000,
                "max_memory_usage": 268435456,
                "readonly": 1,
                **{f"param_{name}": value for name, value in parameters.items()},
            },
            content=f"{sql} FORMAT JSON",
            **({"extensions": {"trace": trace_connection}} if profile else {}),
        )
        response.raise_for_status()
        payload = response.json()
        if profile:
            stats = payload.get("statistics", {})
            analysis_log.info(
                "intelligence_stage run=%s stage=clickhouse_http duration_ms=%.1f connect_ms=%.1f "
                "server_ms=%.1f rows_read=%d bytes_read=%d",
                run, (time.monotonic() - started) * 1000, connect_ms, stats.get("elapsed", 0) * 1000,
                stats.get("rows_read", 0), stats.get("bytes_read", 0),
            )
        return payload["data"]
    except (httpx.HTTPError, ValueError, KeyError):
        raise HTTPException(503, "Trace storage temporarily unavailable") from None


class TraceRow(BaseModel):
    trace_id: str
    start_ns: str
    operation: str
    span_name: str | None = None
    operation_category: str | None = None
    operation_source: str | None = None
    route: str | None = None
    destination: str | None = None
    http_status: int | None = None
    http_method: str | None = None
    handler: str | None = None
    operation_outcome: str | None = None
    business_outcome: str | None = None
    root_service: str | None = None
    services: list[str]
    duration_ms: float
    span_count: int
    failed: bool


class TracePage(BaseModel):
    items: list[TraceRow]
    next_cursor: str | None


class TraceDetail(BaseModel):
    evidence: list[dict[str, Any]] = []
    trace_id: str
    spans: list[dict[str, Any]]
    truncated: bool


@app.get("/api/v1/integrations/ingestion-key", dependencies=[Depends(authorize)])
async def integration_key(request: Request, response: Response):
    key = (accounts.workspace_key(request.state.workspace, request.app.state.ingestion_key,
                                  await accounts.ingestion_version(request.state.workspace))
           if request.app.state.multi_user else request.app.state.ingestion_key)
    if not key:
        raise HTTPException(404, "Remote ingestion is disabled")
    response.headers["Cache-Control"] = "no-store"
    return {"key": key}


@app.post("/api/v1/integrations/rotate", dependencies=[Depends(authorize)])
async def rotate_ingestion(request: Request, response: Response):
    accounts.enabled(request)
    workspace = request.state.workspace
    version = await accounts.ingestion_version(workspace, rotate=True)
    response.headers["Cache-Control"] = "no-store"
    return {"key": accounts.workspace_key(workspace, request.app.state.ingestion_key, version)}


@app.get("/api/v1/ingestion/status", dependencies=[Depends(authorize)])
async def delivery_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return native.delivery_status(request.app.state, request.state.workspace)


@app.get("/api/v1/integrations/status", dependencies=[Depends(authorize)])
async def integration_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    latest = await clickhouse(
        request,
        "SELECT toString(toUnixTimestamp64Milli(Timestamp)) AS timestamp_ms "
        "FROM otel_traces WHERE " + WORKSPACE_FILTER + " ORDER BY Timestamp DESC LIMIT 1",
        workspace=request.state.workspace,
    )
    return {"connected": bool(latest), "latest_span_start_ms": latest[0]["timestamp_ms"] if latest else None}


async def ingestion_workspace(request: Request):
    key = request.app.state.ingestion_key
    multi_user = request.app.state.multi_user
    if not multi_user and not key:
        raise HTTPException(404, "Remote ingestion is disabled")
    scheme, _, credential = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        raise HTTPException(401, "Invalid ingestion key")
    if multi_user:
        return await accounts.workspace_for_ingestion(credential, key)
    if not secrets.compare_digest(credential.encode(), key.encode()):
        raise HTTPException(401, "Invalid ingestion key")
    return ""


@app.post("/v1/traces")
async def ingest_traces(request: Request):
    lite = getattr(request.app.state, "mode", "standard") == "lite"
    if not lite:
        response = await receive_traces(request, lite)
        response.headers["X-TraceForge-Ingestion-Mode"] = "standard"
        return response
    started = native.begin_ingestion(request)
    response = None
    try:
        response = await receive_traces(request, lite)
        return response
    finally:
        native.finish_ingestion(request, started, response)


async def receive_traces(request: Request, lite: bool):
    try:
        workspace = await ingestion_workspace(request)
        request.state.ingestion_workspace = workspace
    except HTTPException as error:
        if lite and error.status_code in {401, 404, 503}:
            return native.otlp_error(error.status_code, str(error.detail))
        raise
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    encoding = request.headers.get("content-encoding", "identity").lower()
    if content_type != "application/x-protobuf" or encoding != "identity":
        message = "Use uncompressed OTLP/HTTP protobuf"
        if lite:
            return native.otlp_error(415, message)
        raise HTTPException(415, message)
    if lite:
        return await native.ingest(request, workspace)
    slots = request.app.state.ingestion_slots
    if slots.locked():
        raise HTTPException(429, "Ingestion capacity reached")
    async with slots:
        return await forward_standard_traces(request, workspace, content_type)


async def forward_standard_traces(request, workspace, content_type):
    multi_user = request.app.state.multi_user
    payload = bytearray()
    try:
        async with asyncio.timeout(10):
            async for chunk in request.stream():
                if len(payload) + len(chunk) > native.MAX_BYTES:
                    raise HTTPException(413, "Trace batch exceeds 4 MiB")
                payload.extend(chunk)
    except TimeoutError:
        raise HTTPException(503, "Trace upload timed out") from None
    # The storage reader includes only the authenticated workspace. Never let
    # single-user SDKs shadow it with a resource property either.
    if multi_user or native.WORKSPACE.encode() in payload:
        batch = ExportTraceServiceRequest()
        try:
            batch.ParseFromString(bytes(payload))
        except DecodeError:
            raise HTTPException(400, "Invalid OTLP trace batch") from None
        for item in batch.resource_spans:
            attributes = item.resource.attributes
            for index in reversed(range(len(attributes))):
                if attributes[index].key == "traceforge.workspace_id":
                    del attributes[index]
            attributes.add(key="traceforge.workspace_id").value.string_value = workspace
        payload = batch.SerializeToString()
    try:
        upstream = await request.app.state.client.post(
            os.getenv("TRACEFORGE_COLLECTOR_URL", "http://localhost:4318") + "/v1/traces",
            content=bytes(payload),
            headers={"content-type": content_type},
        )
    except httpx.HTTPError:
        raise HTTPException(503, "Trace ingestion temporarily unavailable") from None
    if upstream.status_code == 400:
        raise HTTPException(400, "Invalid OTLP trace batch")
    if upstream.status_code != 200:
        raise HTTPException(503, "Trace ingestion temporarily unavailable")
    return Response(content=upstream.content, media_type="application/x-protobuf")


investigation_router = create_router(authorize, clickhouse)
app.include_router(investigation_router)


@app.get("/health")
async def health(request: Request):
    if request.app.state.tinybird:
        # Health checks have no tenant and must never expose telemetry.
        await request.app.state.tinybird.query(request.app.state.client,
            "SELECT count() AS n FROM (SELECT 1 FROM otel_traces LIMIT 1)", {}, "")
    else:
        await clickhouse(request, "SELECT 1 FROM otel_traces LIMIT 1")
    return {"status": "ready"}


def current_rss_mib() -> float:
    try:
        with open("/proc/self/statm", "r", encoding="utf-8") as handle:
            pages = int(handle.read().split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024), 2)
    except OSError:
        raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(raw / (1024 * 1024) if sys.platform == "darwin" else raw / 1024, 2)


@app.get("/health/live")
async def live():
    return {"status": "live"}


@app.get("/health/resources")
async def health_resources():
    rss = current_rss_mib()
    budget = float(os.getenv("TRACEFORGE_MAX_RSS_MIB", "384"))
    low_mem = os.getenv("TRACEFORGE_LOW_MEMORY_MODE") == "1" or rss >= budget
    return {
        "rss_mib": rss,
        "budget_mib": budget,
        "low_memory_mode": low_mem,
        "degraded": rss >= budget,
        "rca_engine": ranking_engine(),
        "max_payload_bytes": native.MAX_BYTES,
    }


@app.get("/health/ready")
async def ready(request: Request):
    await health(request)
    if request.app.state.multi_user:
        await postgres_health()
    return {"status": "ready"}


@app.get("/health/ingestion")
async def ingestion_health(request: Request):
    state = request.app.state
    if state.mode == "standard":
        return {"mode": "standard", "status": "collector_managed"}
    if state.tinybird:
        if state.multi_user:
            return {"mode": "lite", "storage": "tinybird", "status": "unknown"}
        return {"mode": "lite", "storage": "tinybird", "status": "reader_ready",
                "last_storage_ack": state.last_ingestion_ack, "last_storage_failure": state.last_ingestion_failure}
    await ready(request)
    writer = bool(state.ingestion_key) and await native.writer_ready(state.client)
    return JSONResponse({
        "mode": "lite",
        "status": "ready" if writer else "unavailable",
        "writer": writer,
        "last_storage_ack": getattr(state, "last_ingestion_ack", None),
        "last_storage_failure": getattr(state, "last_ingestion_failure", None),
    }, status_code=200 if writer else 503)


@app.get("/health/postgres")
async def postgres_health():
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise HTTPException(503, "PostgreSQL is not configured")
    try:
        async with await psycopg.AsyncConnection.connect(database_url, connect_timeout=5) as connection:
            await connection.execute("SELECT 1")
    except psycopg.Error:
        raise HTTPException(503, "PostgreSQL temporarily unavailable") from None
    return {"status": "ready"}


def decode_cursor(value):
    if value is None:
        return None
    start, separator, trace_id = value.partition(".")
    if not separator or not start.isascii() or not start.isdigit() or len(start) > 19:
        raise HTTPException(422, "Invalid cursor")
    timestamp = int(start)
    if timestamp >= 2**63 or not TRACE_ID.fullmatch(trace_id):
        raise HTTPException(422, "Invalid cursor")
    return timestamp, trace_id


@app.get("/api/v1/overview", dependencies=[Depends(authorize)])
async def overview(request: Request, minutes: Annotated[int, Query(ge=1, le=10080)] = 60):
    workspace = request.state.workspace
    limit = 5
    sql, parameters = trace_search(minutes, limit, None, None, None, None, 0, workspace=workspace)
    bucket_ms = max(1, (minutes + 23) // 24) * 60000
    lite = getattr(request.app.state, "mode", "standard") == "lite"
    queries = [
        clickhouse(request, OVERVIEW_QUERY, workspace=workspace, minutes=minutes),
        clickhouse(request, sql, **parameters),
        clickhouse(request, OVERVIEW_TRENDS_QUERY, workspace=workspace, minutes=minutes, bucket_ms=bucket_ms),
        clickhouse(request, OVERVIEW_SERVICES_QUERY, workspace=workspace, minutes=minutes),
        clickhouse(request, OVERVIEW_OPERATIONS_QUERY, workspace=workspace, minutes=minutes),
    ]
    if lite:
        queries.append(metrics(request, minutes))
    summary, recent, trend, services, operations, *performance = await asyncio.gather(*queries)
    for row in recent[:limit]:
        row["start_ns"] = str(row["start_ns"])
    result = {"summary": summary[0], "recent": recent[:limit], "trend": trend, "bucket_ms": bucket_ms,
              "services": services, "slow_operations": operations}
    if lite:
        result["source"] = "retained_server_spans"
        result["performance"] = performance[0]
    return result


@app.get("/api/v1/traces", response_model=TracePage, dependencies=[Depends(authorize)])
async def traces(
    request: Request,
    minutes: Annotated[int, Query(ge=1, le=10080)] = 60,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    service: Annotated[str | None, Query(max_length=128)] = None,
    operation: Annotated[str | None, Query(max_length=256)] = None,
    error: bool | None = None,
    cursor: Annotated[str | None, Query(max_length=52)] = None,
    minimum_ms: Annotated[float, Query(ge=0, le=31536000000)] = 0,
    route: Annotated[str | None, Query(max_length=512)] = None,
    destination: Annotated[str | None, Query(max_length=253)] = None,
    hide_preflight: bool = False,
    method: Annotated[str | None, Query(pattern=r"^[A-Za-z]+$", max_length=32)] = None,
    attribute_key: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    attribute_value: Annotated[str | None, Query(max_length=512)] = None,
):
    if attribute_key and native.private_target_attribute(attribute_key):
        raise HTTPException(422, "Raw request targets and headers are unavailable for filtering")
    if (attribute_key is None) != (attribute_value is None):
        raise HTTPException(422, "Provide both attribute_key and attribute_value")
    sql, params = trace_search(
        minutes, limit, service, operation, error, decode_cursor(cursor), minimum_ms,
        route=route, method=method.upper() if method else None, destination=destination, hide_preflight=hide_preflight,
        attribute_key=attribute_key, attribute_value=attribute_value, workspace=request.state.workspace,
    )
    rows = await clickhouse(request, sql, **params)
    page = rows[:limit]
    for row in page:
        row["start_ns"] = str(row["start_ns"])
    last = page[-1] if len(rows) > limit else None
    return {"items": page, "next_cursor": f"{last['start_ns']}.{last['trace_id']}" if last else None}


@app.get("/api/v1/traces/{trace_id}", response_model=TraceDetail, dependencies=[Depends(authorize)])
async def trace(request: Request, trace_id: str):
    if not TRACE_ID.fullmatch(trace_id):
        raise HTTPException(422, "Invalid trace ID")
    rows = await clickhouse(request, SPAN_QUERY, trace_id=trace_id, workspace=request.state.workspace)
    if not rows:
        raise HTTPException(404, "Trace not found")
    seen = set()
    spans = []
    for row in rows[:5000]:
        if row["span_id"] not in seen:
            seen.add(row["span_id"])
            if "attributes" in row:
                row["attributes"] = {key: value for key, value in row["attributes"].items()
                                     if native.allowed(key)}
            for field in ("event_attributes", "link_attributes"):
                if field in row:
                    row[field] = [{key: value for key, value in attrs.items() if native.allowed(key)}
                                  for attrs in row[field]]
            spans.append(row)
    return {"trace_id": trace_id, "evidence": rank(spans, truncated=len(rows) > 5000), "spans": spans, "truncated": len(rows) > 5000}


@app.get("/api/v1/services/graph", dependencies=[Depends(authorize)])
async def graph(request: Request, minutes: Annotated[int, Query(ge=1, le=10080)] = 60):
    params = {"minutes": minutes, "workspace": request.state.workspace}
    edges, nodes, remote = await asyncio.gather(
        clickhouse(request, GRAPH_QUERY, **params),
        clickhouse(request, "SELECT DISTINCT ServiceName AS service FROM otel_traces "
                   f"WHERE {WORKSPACE_FILTER} AND Timestamp >= now() - toIntervalMinute({{minutes:UInt32}}) "
                   "ORDER BY service LIMIT 501", **params),
        clickhouse(request, REMOTE_DEPENDENCIES_QUERY, **params),
    )
    return {"nodes": nodes[:500], "edges": edges[:500], "remote": remote[:500],
            "truncated": max(len(nodes), len(edges), len(remote)) > 500}


@app.get("/api/v1/metrics", dependencies=[Depends(authorize)])
async def metrics(request: Request, minutes: Annotated[int, Query(ge=5, le=1440)] = 15):
    if getattr(request.app.state, "mode", "standard") == "lite":
        rows = await clickhouse(
            request, LITE_METRICS_QUERY, workspace=request.state.workspace, minutes=minutes,
        )
        values = rows[0]
        count = int(values["requests"])
        return {
            **values,
            "requests": count,
            "errors": int(values["errors"]),
            "successful_requests": int(values["successful_requests"]),
            "throughput": count / (minutes * 60),
            "error_rate": int(values["errors"]) / count if count else None,
            "source": "retained_server_spans",
        }
    if request.app.state.multi_user:
        raise HTTPException(404, "Workspace metrics are unavailable")
    window = f"{minutes}m"
    histogram = f"sum by (le)(rate(traceforge_http_duration_seconds_bucket[{window}]))"
    expressions = {
        "requests": f"sum(increase(traceforge_http_requests_total[{window}]))",
        "errors": f"sum(increase(traceforge_http_requests_total{{status=~\"5..\"}}[{window}]))",
        "throughput": f"sum(rate(traceforge_http_requests_total[{window}]))",
        "average_seconds": (
            f"sum(rate(traceforge_http_duration_seconds_sum[{window}])) / "
            f"sum(rate(traceforge_http_duration_seconds_count[{window}]))"
        ),
        "p50_seconds": f"histogram_quantile(0.5, {histogram})",
        "p95_seconds": f"histogram_quantile(0.95, {histogram})",
        "p99_seconds": f"histogram_quantile(0.99, {histogram})",
        "collector_up": 'up{job="collector"}',
    }
    async def value(expression):
        try:
            url = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
            response = await request.app.state.client.get(f"{url}/api/v1/query", params={"query": expression})
            response.raise_for_status()
            rows = response.json()["data"]["result"]
            number = float(rows[0]["value"][1]) if rows else None
            return number if number is not None and math.isfinite(number) else None
        except (httpx.HTTPError, KeyError, ValueError, IndexError):
            raise HTTPException(503, "Metrics temporarily unavailable") from None

    values = await asyncio.gather(*(value(expression) for expression in expressions.values()))
    return dict(zip(expressions, values))


@app.post("/v1/logs")
@app.post("/v1/metrics")
async def ingest_signal(request: Request):
    import signals
    workspace = await ingestion_workspace(request)
    return await signals.ingest(request, workspace, request.url.path.split("/")[-1])


@app.get("/api/v1/signals", dependencies=[Depends(authorize)])
async def signal_page(request: Request, trace_id: str = Query("", pattern="^([a-f0-9]{32})?$"),
                      severity: int = Query(0, ge=0, le=24)):
    import signals
    rows = await signals.explore(request, clickhouse, trace_id, severity)
    return {"items": rows[:100], "truncated": len(rows) > 100}


@app.get("/api/v1/source/review", dependencies=[Depends(authorize)])
async def source_review(request: Request, response: Response, commit: str = Query(min_length=40, max_length=40),
                        path: str = Query(max_length=200), line: int = Query(ge=1, le=64000),
                        seconds: int = Query(ge=1, le=300)):
    import repository
    response.headers["Cache-Control"] = "private, no-store"
    return await repository.review(request.app.state.client, request.state.workspace, commit, path, line, seconds)


@app.get("/api/v1/source/diff", dependencies=[Depends(authorize)])
async def source_diff(request: Request, response: Response, base: str = Query(min_length=40, max_length=40),
                      head: str = Query(min_length=40, max_length=40),
                      frame: str | None = Query(None,max_length=200),
                      line: int | None = Query(None,ge=1,le=64000)):
    import repository
    response.headers["Cache-Control"] = "private, no-store"
    return await repository.compare_commits(request.app.state.client, request.state.workspace, base, head, frame=frame, line=line)


@app.post("/webhooks/github")
async def github_delivery(request: Request):
    import repository
    if not os.getenv("DATABASE_URL") or request.headers.get("x-github-event") != "deployment_status":
        return Response(status_code=204)
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(body) + len(chunk) > 131072:
                    raise HTTPException(413, "Delivery too large")
                body.extend(chunk)
    except TimeoutError:
        raise HTTPException(408, "Delivery timed out") from None
    event = repository.deployment(
        body,
        request.headers.get("x-hub-signature-256", ""),
        delivery_id=request.headers.get("x-github-delivery"),
    )
    if event:
        async with accounts.database() as conn:
            await repository.record(conn, event)
    return Response(status_code=204)


@app.get("/api/v1/source/deployments", dependencies=[Depends(authorize)])
async def deployments(request: Request, response: Response):
    import repository
    response.headers["Cache-Control"] = "private, no-store"
    repo, _ = repository.binding(request.state.workspace)
    if not os.getenv("DATABASE_URL"):
        raise HTTPException(503, "Deployment storage unavailable")
    async with accounts.database() as conn:
        await conn.execute(repository.SCHEMA)
        cursor = await conn.execute(
            "SELECT environment,revision,observed FROM traceforge_deployments "
            "WHERE workspace=%s AND repository=%s ORDER BY observed DESC LIMIT 20",
            (request.state.workspace, repo))
        return [{"environment": env, "commit": sha, "observed": date} for env, sha, date in await cursor.fetchall()]


@app.post("/api/v1/advisor/{trace_id}", dependencies=[Depends(authorize)])
async def advise(trace_id: str, request: Request, response: Response):
    import advisor
    response.headers["Cache-Control"] = "private, no-store"
    if request.headers.get("x-traceforge-consent") != "diagnostic-rule-ids":
        raise HTTPException(403, "Explicit consent required")
    detail = await trace(request, trace_id)
    rules = [check["rule"] for entry in detail["evidence"] for check in entry["checks"]]
    evidence_refs = [entry["span_id"] for entry in detail["evidence"] if entry.get("span_id")]
    user_override = None
    user_key = request.headers.get("x-traceforge-provider-key")
    user_provider = request.headers.get("x-traceforge-provider")
    if user_key or user_provider or request.headers.get("x-traceforge-model"):
        if not (user_key and user_provider and request.headers.get("x-traceforge-model")):
            raise HTTPException(422, "Incomplete provider settings")
        user_override = {
            "provider": user_provider,
            "model": request.headers.get("x-traceforge-model") or "gpt-4o-mini",
            "key": user_key,
        }
        if not advisor.validate_user_config(user_override):
            raise HTTPException(422, "Invalid provider settings")
    decision = await advisor.investigate(
        request.app.state.client,
        request.state.workspace,
        rules,
        evidence_refs,
        True,
        user_override=user_override,
    )
    return {**decision, "diagnostics": advisor.local_checks(detail,decision)}


@app.get("/api/v1/knowledge", dependencies=[Depends(authorize)])
async def knowledge_catalog(q: Annotated[str, Query(max_length=128)] = "", verified_only: bool = True):
    import knowledge_base
    summary = knowledge_base.VALIDATION_SUMMARY
    entries = []
    for idx, entry in enumerate(knowledge_base.CATALOG):
        if verified_only and entry["validation_status"] != "experimentally_verified":
            continue
        score = knowledge_base.bm25_score(q, idx) if q.strip() else 1.0
        if q.strip() and score <= 0:
            continue
        entries.append({
            "id": entry["id"],
            "title": entry["title"],
            "category": entry["category"],
            "summary": entry["summary"],
            "validation_status": entry["validation_status"],
            "applicable_frameworks": entry["applicable_frameworks"],
            "trusted_references": entry["trusted_references"],
            "recommended_fixes": entry["recommended_fixes"],
            "known_limitations": entry["known_limitations"],
            "repair_pattern": entry.get("repair_pattern"),
            "score": round(score, 3),
        })
    if q.strip():
        entries.sort(key=lambda item: (-item["score"], item["id"]))
    return {
        "total_entries": summary["total_entries"],
        "verified_count": summary["verified_count"],
        "verification_scope": "Rule examples and control fixtures. No automated proof of incident recovery.",
        "documented_only_count": summary["documented_only_count"],
        "target_catalog_size": summary["target_catalog_size"],
        "items": entries,
    }

@app.get("/api/v1/storage/usage", dependencies=[Depends(authorize)])
async def storage_usage(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    store = request.app.state.tinybird
    if not store:
        return {"backend": "clickhouse"}
    # Never reveal other tenants' operations or workspace identifiers.
    report = await store.snapshot(request.state.workspace)
    read_cap, workspace_cap = store.ceilings("reads")
    spent = store.tenants[request.state.workspace]
    read_left = max(0, min(read_cap - report.get("attempts", 0), workspace_cap - spent))
    if request.app.state.multi_user:
        return {"backend": "tinybird", "day": report["day"], "budget": store.tenant_limit,
                "attempts": spent, "remaining": max(0, min(report["remaining"], store.tenant_limit-spent)),
                "read_remaining": read_left}
    report["read_remaining"] = read_left
    return report
