"""Workspace-scoped, on-demand Intelligence routes."""
import asyncio
import hashlib
import logging
import os
import re
import resource
import sys
import time
import uuid
from collections import Counter, OrderedDict
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
import psycopg
from psycopg.types.json import Jsonb

import accounts
import investigation
from learning import build_fingerprint, rerank_solutions
from intelligence import (
    ANALYSIS_RUN, FEATURES, MIN_SAMPLES, SCHEMA_VERSION, analyze_graph, baseline, evaluate_window, fit,
    incident_groups, operational_failure, operation_fields, operation_frequency, operation_key, safe_label, summarize, utc_now, vector,
)
from queries import (
    DURATION, ERROR, OPERATION_FIELDS, OPERATION_LABELS, ROOT_ORDER, STAMP, TRACE_END, TRACE_ID, WORKSPACE_FILTER,
)

LOG = logging.getLogger("uvicorn.error.intelligence")
TRAIN_LIMIT = 1200
WINDOW_LIMIT = 300
CACHE_LIMIT = 8
CACHE_SECONDS = 300
TRAIN_RETRY_SECONDS = 15
MAX_SPANS = 1000
ANALYSIS_SECONDS = 10
ESSENTIAL_SECONDS = 6
ENRICHMENT_SECONDS = 7
INCIDENT_SECONDS = 1.5
OVERVIEW_SECONDS = 45
# Keep this identity independent of display wording. A generic legacy HTTP
# method without a route or handler cannot identify a comparable operation.
IDENTITY = """
    multiIf(tf_has_business, tuple('business', tf_business, '', '', ''),
       tf_source = 'explicit', tuple('explicit', toString(SpanName), '', '', ''),
       tf_job, tuple('job', tf_job_function, '', '', ''),
       not empty(tf_db), tuple('database', tf_db, tf_db_verb, '', ''),
       not empty(tf_method), tuple(multiIf(tf_preflight, 'http.preflight', tf_kind IN ('server', 'span_kind_server'), 'http.server',
            tf_kind IN ('client', 'span_kind_client'), 'http.client', 'http'),
                                  tf_method, tf_route, tf_destination,
                                  if(empty(tf_route) AND lower(tf_handler) NOT IN
                                     ('handler', 'index', 'dispatch', 'handle', 'main',
                                      'get', 'post', 'put', 'delete', 'options', 'patch', 'head'), tf_handler, '')),
       tuple('recorded', toString(SpanName), tf_kind, '', ''))
"""
# Resolve route labels only after the bounded trace rollup selects its
# representative span. Keep the exact trace feature aggregates unchanged.
FEATURE_ROOTS = f"""
SELECT trace_id, start_ms, service, duration_ms, spans, services, errors, database_ms, external_ms,
       root.1 AS SpanName, root.2 AS SpanKind, root.3 AS SpanAttributes, root.4 AS StatusCode
FROM (
    SELECT TraceId AS trace_id, intDiv(min({STAMP}), 1000000) AS start_ms,
           argMin(toString(ServiceName), {ROOT_ORDER}) AS service,
           argMin(tuple(SpanName, SpanKind, SpanAttributes, StatusCode), {ROOT_ORDER}) AS root,
           (max({TRACE_END}) - min({STAMP})) / 1000000 AS duration_ms,
           uniqExact(SpanId) AS spans, uniqExact(ServiceName) AS services,
           uniqExactIf(SpanId, {ERROR}) AS errors,
           maxIf({DURATION}, mapContains(SpanAttributes, 'db.system') OR mapContains(SpanAttributes, 'db.system.name')) / 1000000 AS database_ms,
           maxIf({DURATION}, toString(SpanKind) = 'Client' AND (mapContains(SpanAttributes, 'http.method') OR mapContains(SpanAttributes, 'http.request.method'))) / 1000000 AS external_ms
    FROM otel_traces
    WHERE {WORKSPACE_FILTER} AND TraceId != ''
      AND Timestamp >= fromUnixTimestamp64Milli({{start:Int64}}) AND Timestamp < fromUnixTimestamp64Milli({{end:Int64}})
    GROUP BY TraceId
    ORDER BY start_ms DESC, trace_id DESC
    LIMIT {{limit:UInt16}}
)
"""
FEATURE_QUERY = f"""
WITH {OPERATION_LABELS}
SELECT trace_id, start_ms, service, duration_ms, spans, services, errors, database_ms, external_ms,
       tuple(tf_operation, {IDENTITY}, tf_recorded_name, tf_status, tf_preflight, {ERROR}) AS operation_context
FROM (SELECT *, {OPERATION_FIELDS} FROM ({FEATURE_ROOTS}))
ORDER BY start_ms DESC, trace_id DESC
"""
GRAPH_SPANS = f"""
SELECT SpanId AS span_id, ParentSpanId AS parent_id, ServiceName AS service,
       ResourceAttributes['service.version'] AS observed_release,
       SpanName, SpanKind, SpanAttributes, StatusCode, Timestamp, toString({STAMP}) AS start_ns, toString({TRACE_END}) AS end_ns, {ERROR} AS failed,
       toString(SpanKind) AS kind, has(Events.Name, 'exception') AS exception_observed,
       Links.TraceId AS link_traces, Links.SpanId AS link_spans,
       intDiv(toUInt16OrZero(coalesce(nullIf(SpanAttributes['http.response.status_code'], ''),
             SpanAttributes['http.status_code'])), 100) AS http_status_class,
       mapContains(SpanAttributes, 'db.system') OR mapContains(SpanAttributes, 'db.system.name') AS database_span,
       toString(SpanKind) = 'Client' AND (mapContains(SpanAttributes, 'http.method') OR
           mapContains(SpanAttributes, 'http.request.method')) AS http_client
FROM otel_traces WHERE {WORKSPACE_FILTER} AND TraceId = {{trace_id:String}}
ORDER BY Timestamp, SpanId LIMIT {MAX_SPANS + 1}
"""
GRAPH_SPAN_QUERY = f"""
WITH {OPERATION_LABELS}
SELECT span_id, parent_id, service, observed_release, start_ns, end_ns, failed, kind, exception_observed, link_traces, link_spans,
       http_status_class, database_span, http_client, tuple(tf_operation, {IDENTITY}, tf_recorded_name, tf_status, tf_preflight, {ERROR}) AS operation_context
FROM (SELECT *, {OPERATION_FIELDS} FROM ({GRAPH_SPANS}))
ORDER BY Timestamp, span_id
"""
INCIDENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS traceforge_monitor_state (
    workspace_id text NOT NULL, monitor_id text NOT NULL, firing boolean NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(workspace_id,monitor_id)
);
CREATE TABLE IF NOT EXISTS traceforge_intelligence_incidents (
    workspace_id text NOT NULL, incident_id text NOT NULL, signature text NOT NULL,
    first_ms bigint NOT NULL, last_ms bigint NOT NULL, state text NOT NULL DEFAULT 'open',
    payload jsonb NOT NULL, PRIMARY KEY (workspace_id, incident_id)
);
ALTER TABLE traceforge_intelligence_incidents ADD COLUMN IF NOT EXISTS resolution jsonb;
CREATE INDEX IF NOT EXISTS traceforge_intelligence_incidents_recent
    ON traceforge_intelligence_incidents (workspace_id, last_ms DESC);
CREATE TABLE IF NOT EXISTS traceforge_intelligence_models (
    workspace_id text PRIMARY KEY, metadata jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS traceforge_incident_solutions (
    workspace_id text NOT NULL,
    solution_id text NOT NULL,
    incident_id text NOT NULL,
    fingerprint text NOT NULL,
    signature text NOT NULL,
    service text NOT NULL,
    operation text NOT NULL,
    pattern text NOT NULL,
    cause text NOT NULL,
    action text NOT NULL,
    recovery text NOT NULL,
    patch_diff text,
    verification_level text NOT NULL DEFAULT 'operator_reported',
    framework_version text,
    preconditions jsonb NOT NULL DEFAULT '{}'::jsonb,
    accepted_count integer NOT NULL DEFAULT 0,
    rejected_count integer NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'operator_verified',
    created_ms bigint NOT NULL,
    updated_ms bigint NOT NULL,
    PRIMARY KEY (workspace_id, solution_id)
);
CREATE INDEX IF NOT EXISTS traceforge_incident_solutions_fp
    ON traceforge_incident_solutions (workspace_id, fingerprint, updated_ms DESC);
"""



def identified(row):
    context = row.get("operation_context")
    if not context:
        return {"operation": safe_label(row["operation"], 256)}
    label, identity, recorded, *evidence = context
    status, preflight, root_error = evidence or (0, False, False)
    kind, name, route, destination, handler = map(lambda part: safe_label(part, 256), identity)
    comparable = "Redacted" not in (kind, name, route, destination, handler) and bool(name)
    missing_http_route = kind.startswith("http") and not (route or handler)
    comparable = comparable and not missing_http_route and (kind != "database" or bool(route))
    return {"operation": safe_label(recorded if missing_http_route and not destination else label, 256),
            "http_status": status or None, "root_error": bool(root_error),
            "operation_class": "preflight" if preflight else "health" if label == "Health check" else
                "sign_in" if kind == "http.server" and label == "Sign-in request" else "job" if kind == "job" else "application",
            "operation_identity": (kind, name, route, destination, handler) if comparable else None}

def feature_from_spans(rows):
    durations = [(row, int(row["end_ns"]) - int(row["start_ns"])) for row in rows]
    return {
        "duration_ms": (max(int(row["end_ns"]) for row in rows) - min(int(row["start_ns"]) for row in rows)) / 1e6,
        "spans": len({row["span_id"] for row in rows}),
        "services": len({row["service"] for row in rows}),
        "errors": len({row["span_id"] for row in rows if row["failed"]}),
        "database_ms": max((duration for row, duration in durations if row["database_span"]), default=0) / 1e6,
        "external_ms": max((duration for row, duration in durations if row["http_client"]), default=0) / 1e6,
    }


class RunnerReceipt(BaseModel):
    revision: str = Field(pattern="^[0-9a-f]{40}$")
    image: str = Field(pattern="^sha256:[0-9a-f]{64}$")
    runs: str = Field(pattern="^[0-9a-f]{64}$")
    issued: int = Field(strict=True)
    signature: str = Field(pattern="^[0-9a-f]{64}$")


class Resolution(BaseModel):
    receipt: RunnerReceipt | None = None
    cause: Literal["dependency timeout", "connection exhaustion", "deployment regression",
                   "slow query", "retry storm", "resource saturation", "other"]
    action: Literal["rollback", "release resources", "adjust timeout", "bound retries",
                    "optimize query", "scale capacity", "other"]
    recovery: Literal["error rate recovered", "latency recovered", "reproduction passed", "operator observation"]
    patch_diff: str | None = Field(default=None, max_length=20000)
    verification_level: Literal["operator_reported", "syntax_only", "behaviorally_verified"] = "operator_reported"
    framework_version: str | None = Field(default=None, max_length=64)
    preconditions: dict[str, Any] = Field(default_factory=dict)
    knowledge_id: str | None = Field(default=None, max_length=64)


class SolutionFeedback(BaseModel):
    verdict: Literal["accepted", "rejected"]
    recovery: str = Field(min_length=3, max_length=256)
    reason: str | None = Field(default=None, max_length=512)


class IncidentState(BaseModel):
    resolution: Resolution | None = None
    state: Literal["open", "acknowledged", "resolved"]


class Investigation(BaseModel):
    trace_id: str
    report: list[dict[str, str]]
    graph: dict[str, Any]
    baseline: dict[str, Any]
    model: dict[str, Any]
    anomaly_score: float | None
    significant_issue: bool
    related_incidents: list[dict[str, Any]]
    historical_incomplete: bool = False
    partial_reasons: list[str] = Field(default_factory=list)


class Overview(BaseModel):
    reliability: list[dict[str, Any]] = Field(default_factory=list)
    model: dict[str, Any]
    generated_at: str
    cache_state: str
    summary: dict[str, Any]
    anomalies: list[dict[str, Any]]
    regressions: list[dict[str, Any]]
    incidents: list[dict[str, Any]]
    sampling: dict[str, Any]
    anomaly_trend: list[dict[str, int]]
    investigations: list[dict[str, str]]


async def burn_transition(conn, workspace, service, opened):
    """Exactly one database transition per episode even when monitors overlap."""
    monitor_id=hashlib.sha256(service.encode()).hexdigest()
    if opened:
        cursor=await conn.execute(
            "INSERT INTO traceforge_monitor_state(workspace_id,monitor_id,firing) VALUES (%s,%s,true) "
            "ON CONFLICT (workspace_id,monitor_id) DO UPDATE SET firing=true,changed_at=now() "
            "WHERE NOT traceforge_monitor_state.firing RETURNING monitor_id",
            (workspace,monitor_id))
    else:
        cursor=await conn.execute(
            "UPDATE traceforge_monitor_state SET firing=false,changed_at=now() "
            "WHERE workspace_id=%s AND monitor_id=%s AND firing RETURNING monitor_id",
            (workspace,monitor_id))
    return bool(await cursor.fetchone())


async def initialize_storage(database):
    async with database() as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(638150723)")
        await conn.execute(INCIDENT_SCHEMA)


async def persist(workspace, clusters, database=None):
    if database is None:
        await initialize_storage(accounts.database)
        database = accounts.database
    async with database() as conn:
        # The workspace lock also serializes reconciliation across API workers.
        if clusters:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 97))", (workspace,))
        cursor = await conn.execute(
            "SELECT incident_id, signature, first_ms, last_ms, state, payload, resolution FROM traceforge_intelligence_incidents "
            "WHERE workspace_id = %s ORDER BY last_ms DESC LIMIT 100", (workspace,),
        )
        incidents = {row[0]: {**row[5], "resolution": row[6], "id": row[0], "signature": row[1], "first_ms": row[2], "last_ms": row[3], "state": row[4]}
                     for row in await cursor.fetchall()}
        for signature, rows in clusters:
            signature = hashlib.sha256(repr(signature).encode()).hexdigest()
            trace_ids = sorted({row["trace_id"] for row in rows})
            first, last = min(r["start_ms"] for r in rows), max(r["start_ms"] for r in rows)
            existing = next((i for i in incidents.values() if i["signature"] == signature and
                             (set(i["traces"]) & set(trace_ids) or (i["state"] != "resolved"
                              and first <= i["last_ms"] + 1800000 and last >= i["first_ms"] - 1800000))), None)
            identifier = existing["id"] if existing else hashlib.sha256(f"{signature}:{trace_ids[0]}".encode()).hexdigest()[:24]
            all_traces = trace_ids if not existing else list(dict.fromkeys(existing["traces"] + trace_ids))[-300:]
            events = {event["trace_id"]: event for event in (existing or {}).get("timeline", [])}
            events.update({row["trace_id"]: {key: row[key] for key in ("trace_id", "start_ms", "duration_ms", "errors")}
                           for row in rows})
            timeline = sorted(events.values(), key=lambda event: event["start_ms"])[-64:]
            previous = [incident for incident in incidents.values()
                        if incident["signature"] == signature and incident["id"] != identifier
                        and incident["last_ms"] < first and incident["state"] == "resolved"]
            payload = {"timeline": timeline, **operation_fields(rows[0]),
                       "recurrence_of": max(previous,key=lambda item:item["last_ms"])["id"] if previous else None,
                       "severity": "high" if any(operational_failure(r) for r in rows) else "warning",
                       "pattern": "Failed traces" if any(operational_failure(r) for r in rows) else "Latency or feature anomalies",
                       "traces": all_traces, "retained_trace_count": len(all_traces)}
            if existing and all(existing.get(key) == value for key, value in payload.items()) and (
                first >= existing["first_ms"] and last <= existing["last_ms"]
            ):
                continue
            await conn.execute(
                "INSERT INTO traceforge_intelligence_incidents (workspace_id,incident_id,signature,first_ms,last_ms,payload) "
                "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (workspace_id,incident_id) DO UPDATE SET "
                "first_ms=LEAST(traceforge_intelligence_incidents.first_ms,excluded.first_ms), "
                "last_ms=GREATEST(traceforge_intelligence_incidents.last_ms,excluded.last_ms), payload=excluded.payload",
                (workspace, identifier, signature, first, last, Jsonb(payload)),
            )
            incidents[identifier] = {**payload, "id": identifier, "signature": signature,
                "first_ms": min(first, existing["first_ms"]) if existing else first,
                "last_ms": max(last, existing["last_ms"]) if existing else last,
                "state": existing["state"] if existing else "open"}
    return sorted(incidents.values(), key=lambda item: -item["last_ms"])[:100]


def create_router(authorize, query):
    async def available(request: Request):
        if os.getenv("TRACEFORGE_INTELLIGENCE", "1") != "1" or not request.app.state.multi_user:
            raise HTTPException(404, "Intelligence requires an enabled multi-user workspace")

    router = APIRouter(prefix="/api/v1/intelligence", dependencies=[Depends(authorize), Depends(available)])
    cache = OrderedDict()
    analyses = OrderedDict()
    overviews = OrderedDict()
    overview_flights = {}
    pending_overviews = set()
    slots = asyncio.Semaphore(2)
    active = set()
    cpu_slots = asyncio.Semaphore(2)
    training = {}
    training_failures = OrderedDict()
    histories = OrderedDict()
    storage_lock = asyncio.Lock()
    storage_ready = False

    async def measured(stage, operation, *args, **kwargs):
        started = time.monotonic()
        outcome = "ok"
        try:
            return await operation(*args, **kwargs)
        except BaseException:
            outcome = "interrupted"
            raise
        finally:
            LOG.info("intelligence_stage run=%s stage=%s outcome=%s duration_ms=%.1f",
                     ANALYSIS_RUN.get(), stage, outcome, (time.monotonic() - started) * 1000)

    async def cpu(operation, *args):
        if cpu_slots.locked():
            raise HTTPException(429, "Analysis CPU capacity is busy. Try again shortly")
        await cpu_slots.acquire()
        scheduled = time.monotonic()

        def invoke():
            if operation is fit:
                LOG.info("intelligence_stage run=%s stage=model_worker_schedule outcome=ok duration_ms=%.1f",
                         ANALYSIS_RUN.get(), (time.monotonic() - scheduled) * 1000)
            return operation(*args)

        task = asyncio.create_task(asyncio.to_thread(invoke))

        def release_cpu(finished):
            cpu_slots.release()
            if not finished.cancelled():
                finished.exception()

        task.add_done_callback(release_cpu)
        return await asyncio.shield(task)

    @asynccontextmanager
    async def connection():
        started = time.monotonic()
        outcome = "interrupted"
        try:
            async with accounts.database() as conn:
                outcome = "ok"
                LOG.info("intelligence_stage run=%s stage=postgres_connect outcome=ok duration_ms=%.1f",
                         ANALYSIS_RUN.get(), (time.monotonic() - started) * 1000)
                yield conn
        finally:
            if outcome != "ok":
                LOG.info("intelligence_stage run=%s stage=postgres_connect outcome=%s duration_ms=%.1f",
                         ANALYSIS_RUN.get(), outcome, (time.monotonic() - started) * 1000)

    @asynccontextmanager
    async def storage():
        nonlocal storage_ready
        if not storage_ready:
            async with storage_lock:
                if not storage_ready:
                    await measured("storage_init", initialize_storage, connection)
                    storage_ready = True
        async with connection() as conn:
            yield conn

    async def bounded(workspace, work):
        if workspace in active or slots.locked():
            raise HTTPException(429, "Analysis capacity is busy. Try again shortly")
        active.add(workspace)
        await slots.acquire()
        task = asyncio.create_task(work())
        def release(finished):
            active.discard(workspace)
            slots.release()
            if not finished.cancelled():
                finished.exception()
        task.add_done_callback(release)
        try:
            return await asyncio.wait_for(asyncio.shield(task), ANALYSIS_SECONDS)
        except TimeoutError:
            raise HTTPException(503, "Analysis exceeded its time budget") from None
        except HTTPException:
            raise
        except Exception:
            LOG.error("Intelligence analysis failed")
            raise HTTPException(503, "Intelligence temporarily unavailable") from None

    async def extract(request, start, end, limit):
        params = {"workspace": request.state.workspace, "start": start, "end": end, "limit": limit}
        rows = await query(request, FEATURE_QUERY, **params)
        output = []
        for row in reversed(rows):
            if not TRACE_ID.fullmatch(row["trace_id"]):
                continue
            output.append({**{key: value for key, value in row.items() if key != "operation_context"},
                           "service": safe_label(row["service"], 128), **identified(row),
                           "start_ms": int(row["start_ms"]), **{key: float(row[key]) for key in FEATURES}})
        return output

    def trim_model_cache():
        while len(cache) + len(histories) > CACHE_LIMIT:
            if histories and (not cache or next(iter(histories.values()))[0] <= next(iter(cache.values()))[0]):
                histories.popitem(last=False)
            else:
                cache.popitem(last=False)

    def configured_features():
        selected = os.getenv("TRACEFORGE_INTELLIGENCE_FEATURES", ",".join(FEATURES)).split(",")
        return tuple(name for name in FEATURES if name in selected) or FEATURES

    async def trained(request, cutoff, days, stage=None, on_history=None, *, wait=True, feature_names=None):
        workspace = request.state.workspace
        feature_names = feature_names or configured_features()
        cutoff -= cutoff % (CACHE_SECONDS * 1000)
        key = (workspace, cutoff, days, feature_names)
        lookup_started = time.monotonic()
        item = cache.get(key)
        LOG.info("intelligence_stage run=%s stage=model_cache outcome=%s duration_ms=%.1f",
                 ANALYSIS_RUN.get(), "hit" if item and time.monotonic() - item[0] < CACHE_SECONDS else "miss",
                 (time.monotonic() - lookup_started) * 1000)
        if item and time.monotonic() - item[0] < CACHE_SECONDS:
            cache.move_to_end(key)
            if on_history:
                on_history(item[1])
            return (*item[1:], False)

        stale = item if item and item[2] is not None and time.monotonic() - item[0] < 2 * CACHE_SECONDS else None
        start = cutoff - days * 86400000
        failed_at = training_failures.get(key)
        saved = histories.get(key)
        if not wait and failed_at is not None and time.monotonic() - failed_at < TRAIN_RETRY_SECONDS:
            history = saved[1] if saved else (stale[1] if stale else [])
            if on_history:
                on_history(history)
            if stale:
                return history, stale[2], {**stale[3], "state": "training_failed"}, False
            return history, None, {"state": "training_failed", "samples": len(history)}, False
        flight = training.get(key)
        if flight is not None:
            history, task = flight
            LOG.info("intelligence_stage run=%s stage=model_cache outcome=join duration_ms=0",
                     ANALYSIS_RUN.get())
        else:
            if stage:
                stage("Historical query")
            if saved and time.monotonic() - saved[0] < CACHE_SECONDS:
                histories.move_to_end(key)
                history = saved[1]
            else:
                history = await measured("history_query", extract, request, start, cutoff, TRAIN_LIMIT)
                if stale is None:
                    histories[key] = (time.monotonic(), history)
                    histories.move_to_end(key)
                    trim_model_cache()
            task = None
        if on_history:
            on_history(history)
        if not wait and len(history) < MIN_SAMPLES:
            return history, None, {"state": "insufficient_data", "samples": len(history),
                                    "minimum_samples": MIN_SAMPLES}, False
        if stage and wait:
            stage("Model training")

        async def fit_and_cache():
            model = await measured("model_fit", cpu, fit, history, feature_names)
            status = {"state": "ready" if model is not None else "insufficient_data", "samples": len(history),
                      "minimum_samples": MIN_SAMPLES, "additional_samples": max(0, MIN_SAMPLES-len(history)),
                      "trained_at": utc_now() if model is not None else None, "version": "isolation-forest-1",
                      "feature_schema": SCHEMA_VERSION, "features": feature_names, "history_start_ms": start,
                      "history_end_ms": cutoff, "latest_sample_ms": history[-1]["start_ms"] if history else None,
                      "retraining": "On demand after cache expiry or a different analysis window"}
            cache[key] = (time.monotonic(), history, model, status)
            cache.move_to_end(key)
            histories.pop(key, None)
            trim_model_cache()
            return history, model, status

        fresh = task is None
        if fresh:
            if len(training) >= (2 if wait else 1) or cpu_slots.locked():
                if not wait:
                    if stale:
                        return history, stale[2], {**stale[3], "state": "preparing"}, False
                    return history, None, {"state": "preparing", "samples": len(history)}, False
                raise HTTPException(429, "Analysis CPU capacity is busy. Try again shortly")
            async def train_and_record():
                result = await fit_and_cache()
                await store_model(workspace, result[2])
                return result

            task = asyncio.create_task(train_and_record())
            training[key] = (history, task)

            def finish(completed):
                training.pop(key, None)
                if not completed.cancelled() and completed.exception() is not None:
                    training_failures[key] = time.monotonic()
                    training_failures.move_to_end(key)
                    while len(training_failures) > CACHE_LIMIT:
                        training_failures.popitem(last=False)
                    LOG.warning("intelligence_model_training_failed run=%s", ANALYSIS_RUN.get())
                else:
                    training_failures.pop(key, None)

            task.add_done_callback(finish)
        if not wait:
            if stale:
                return history, stale[2], {**stale[3], "state": "preparing"}, False
            return history, None, {"state": "preparing", "samples": len(history)}, False
        history, model, status = await asyncio.shield(task)
        return history, model, status, fresh

    async def store_model(workspace, status):
        try:
            async with asyncio.timeout(.75):
                await measured("model_metadata", save_model, workspace, status)
        except (TimeoutError, HTTPException):
            pass

    async def save_model(workspace, status):
        async with storage() as conn:
            await conn.execute(
                "INSERT INTO traceforge_intelligence_models VALUES (%s,%s) "
                "ON CONFLICT (workspace_id) DO UPDATE SET metadata=excluded.metadata",
                (workspace, Jsonb(status)),
            )


    def no_store(response):
        response.headers["Cache-Control"] = "no-store"

    def budget_limits():
        try:
            with open("/proc/self/statm", "r", encoding="utf-8") as handle:
                rss = int(handle.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
        except OSError:
            raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            rss = raw / (1024 * 1024) if sys.platform == "darwin" else raw / 1024
        budget = float(os.getenv("TRACEFORGE_MAX_RSS_MIB", "384"))
        if os.getenv("TRACEFORGE_LOW_MEMORY_MODE") == "1" or rss >= budget:
            while len(analyses) > 4:
                analyses.popitem(last=False)
            while len(overviews) > 4:
                overviews.popitem(last=False)
            return 400, 150, True
        return TRAIN_LIMIT, WINDOW_LIMIT, False

    async def overview_result(request, minutes, days, refresh=False):
        workspace = request.state.workspace
        features = configured_features()
        key = (workspace, minutes, days, features)
        cached = overviews.get(key)
        if not refresh and cached and time.monotonic() - cached[0] < OVERVIEW_SECONDS:
            overviews.move_to_end(key)
            return with_investigations(workspace, cached[1], "hit")

        async def work():
            now = int(time.time()*1000)
            cutoff = now - minutes * 60000
            _, win_limit, degraded = budget_limits()
            history_task = asyncio.create_task(trained(request, cutoff, days, feature_names=features))
            current_task = asyncio.create_task(measured("current_query", extract, request, cutoff, now, win_limit))
            try:
                (history, model, status, _), current = await asyncio.gather(history_task, current_task)
            finally:
                for task in (history_task, current_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(history_task, current_task, return_exceptions=True)
            findings, regressions, profiles = await measured("evaluate", cpu, evaluate_window, history, current, model, status["features"])
            flagged = {item["trace_id"]: item for item in findings if item["actionable"]}
            for item in current:
                if operational_failure(item):
                    flagged.setdefault(item["trace_id"], item)
            groups = await measured("clustering", cpu, lambda: list(incident_groups(flagged.values())))
            incidents = await measured("incidents", persist, workspace, groups, storage)
            reliability = await cpu(investigation.monitor, history, current, operational_failure, now, minutes)
            priority = len(flagged)
            normal = len(current) - priority
            return {"reliability": reliability, "generated_at": utc_now(), "model": {**status, "operation_baselines": sum(b["samples"] >= MIN_SAMPLES for b in profiles.values())},
                    "summary": {**summarize(current), "window_minutes": minutes, "capped": len(current) == WINDOW_LIMIT,
                                "workspace_baseline": baseline([row["duration_ms"] for row in history])},
                    "anomalies": [{**{key: value for key, value in item.items() if key != "operation_identity"},
                                   **operation_fields(item)} for item in findings],
                    "regressions": regressions, "incidents": [
                        {**item, "observed_in_window": cutoff <= item["last_ms"] < now} for item in incidents
                    ],
                    "anomaly_trend": [{"start_ms": bucket, "count": count} for bucket, count in sorted(
                        Counter(item["start_ms"] // 900000 * 900000 for item in findings).items())],
                    "sampling": {"observed": len(current), "priority": priority, "anomalous": sum(item["actionable"] for item in findings),
                                 "priority_operations": operation_frequency(flagged.values()),
                                 "normal_ratio": .1 if normal >= 40 else 1,
                                 "estimated_retained": round(priority + normal * (.1 if normal >= 40 else 1)),
                                 "assumptions": "Illustrative tail policy on a bounded retained sample. Keep observed errors and anomalies, then sample normal traces. Head sampling cannot restore discarded traces."}}

        async def complete():
            token = ANALYSIS_RUN.set(uuid.uuid4().hex)

            async def compute():
                # Queue briefly when a previously selected window is running.
                # Both queued and executing work count against the flight limit.
                async with asyncio.timeout(ANALYSIS_SECONDS), slots:
                    result = await work()
                    if overview_flights.get(key) is asyncio.current_task():
                        overviews[key] = (time.monotonic(), result)
                        overviews.move_to_end(key)
                        while len(overviews) > CACHE_LIMIT:
                            overviews.popitem(last=False)
                    return result

            try:
                return await measured("overview_total", compute)
            except TimeoutError:
                raise HTTPException(503, "Analysis exceeded its time budget. Retry shortly") from None
            except HTTPException:
                raise
            except Exception:
                LOG.error("Intelligence overview failed run=%s", ANALYSIS_RUN.get())
                raise HTTPException(503, "Intelligence temporarily unavailable") from None
            finally:
                ANALYSIS_RUN.reset(token)

        flight = overview_flights.get(key)
        joined = flight is not None
        if flight is None:
            if len(pending_overviews) >= CACHE_LIMIT:
                raise HTTPException(429, "Analysis capacity is busy. Try again shortly")
            flight = asyncio.create_task(complete())
            overview_flights[key] = flight
            pending_overviews.add(flight)

            def remove(finished):
                pending_overviews.discard(finished)
                if overview_flights.get(key) is finished:
                    del overview_flights[key]
                if not finished.cancelled():
                    finished.exception()

            flight.add_done_callback(remove)
        result = await asyncio.shield(flight)
        return with_investigations(workspace, result, "joined" if joined else "computed")

    def with_investigations(workspace, result, cache_state):
        return {**result, "cache_state": cache_state,
                    "investigations": [{"trace_id": trace_id, "description": record[1]["report"][0]["text"]}
                                       for (owner, trace_id), record in reversed(analyses.items())
                                       if owner == workspace and time.monotonic()-record[0] < CACHE_SECONDS]}

    @router.get("/overview", response_model=Overview)
    async def overview(request: Request, minutes: int = Query(60, ge=15, le=1440),
                       days: int = Query(7, ge=1, le=14), refresh: bool = False):
        result = await overview_result(request, minutes, days, refresh)
        started = time.monotonic()
        body = JSONResponse(Overview.model_validate(result).model_dump(mode="json"),
                            headers={"Cache-Control": "no-store"})
        LOG.info("intelligence_stage stage=serialization cache=%s duration_ms=%.1f",
                 result["cache_state"], (time.monotonic() - started) * 1000)
        return body

    @router.get("/models/status")
    async def model_status(request: Request, response: Response):
        no_store(response)
        async with storage() as conn:
            result = await conn.execute("SELECT metadata FROM traceforge_intelligence_models WHERE workspace_id=%s",
                                        (request.state.workspace,))
            row = await result.fetchone()
        return {**row[0], "cached": any(k[0] == request.state.workspace and time.monotonic()-v[0] < CACHE_SECONDS
                 for k, v in cache.items())} if row else {"state": "not_trained", "minimum_samples": MIN_SAMPLES}

    @router.get("/incidents")
    async def incident_list(request: Request, response: Response):
        no_store(response)
        return {"items": await persist(request.state.workspace, [], storage)}

    @router.get("/services/{service_name}/baseline")
    async def service_baseline(request: Request, response: Response, service_name: str,
                               days: int = Query(7, ge=1, le=14)):
        no_store(response)
        if len(service_name) > 128:
            raise HTTPException(422, "Service name is too long")
        async def work():
            cutoff = int(time.time()*1000) - 3600000
            history, _, status, _ = await trained(request, cutoff, days)
            rows = [row for row in history if row["service"] == service_name]
            return {"service": service_name, "summary": summarize(rows), "model": status}
        return await bounded(request.state.workspace, work)

    @router.get("/anomalies")
    async def anomalies(request: Request, response: Response, minutes: int = Query(60, ge=15, le=1440),
                        limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0, le=300)):
        no_store(response)
        result = await overview_result(request, minutes, days=7)
        findings = result["anomalies"]
        return {"items": findings[offset:offset+limit], "total": len(findings), "model": result["model"]}

    @router.get("/sampling/recommendations")
    async def recommendations(request: Request, response: Response):
        no_store(response)
        return (await overview_result(request, minutes=60, days=7))["sampling"]

    async def graph_for_trace(rows, trace_id, historical=None):
        graph_rows = []
        for row in rows[:MAX_SPANS]:
            graph_rows.append({
                **{key: row[key] for key in ("span_id", "parent_id", "start_ns", "end_ns", "failed", "kind",
                                             "exception_observed", "http_status_class", "database_span")},
                "service": safe_label(row["service"], 128), **identified(row),
                "linked": [linked_id for linked_trace, linked_id in zip(row["link_traces"][:32], row["link_spans"][:32])
                           if linked_trace == trace_id],
            })
        return await cpu(analyze_graph, graph_rows, len(rows)>MAX_SPANS, historical)

    async def trace_incidents(workspace, trace_id):
        return [item for item in await persist(workspace, [], storage) if trace_id in item["traces"]]

    @router.post("/traces/{trace_id}/analyze", response_model=Investigation)
    async def analyze(trace_id: str, request: Request, response: Response):
        no_store(response)
        if not TRACE_ID.fullmatch(trace_id):
            raise HTTPException(422, "Invalid trace ID")
        workspace = request.state.workspace
        async def work():
            deadline = asyncio.get_running_loop().time() + ANALYSIS_SECONDS
            try:
                async with asyncio.timeout(ESSENTIAL_SECONDS):
                    rows = await measured("trace_query", query, request, GRAPH_SPAN_QUERY,
                                          trace_id=trace_id, workspace=workspace)
                    if not rows:
                        raise HTTPException(404, "Trace not found")
                    graph = await measured("graph", graph_for_trace, rows, trace_id)
            except TimeoutError:
                raise HTTPException(503, "Trace storage took too long. Try analyzing the trace again.") from None

            root = next((row for row in rows if not row["parent_id"]), rows[0])
            span_start = int(rows[0]["start_ns"]) // 1000000
            historical, status, score, incidents = baseline([]), {"state": "unavailable"}, None, []
            partial = []
            historical_incomplete = False

            async def enrich_model():
                nonlocal historical, status, score, graph, historical_incomplete
                stage = "Historical query"

                def update_stage(value):
                    nonlocal stage
                    stage = value

                def use_history(history):
                    nonlocal historical, status
                    root_key = operation_key({**root, "service": safe_label(root["service"], 128), **identified(root)})
                    historical = baseline([row["duration_ms"] for row in history
                                           if root_key is not None and operation_key(row) == root_key])
                    status = {"state": "training", "samples": len(history)}

                try:
                    # Reserve time for optional model metadata and the response.
                    async with asyncio.timeout_at(min(deadline - 1, asyncio.get_running_loop().time() + ENRICHMENT_SECONDS)):
                        _, model, status, _ = await trained(request, span_start, 7, update_stage, use_history, wait=False)
                        historical_incomplete = status["state"] in {"preparing", "training_failed"}
                        if model is not None:
                            stage = "Model scoring"
                            if len(rows) <= MAX_SPANS and max(int(row["end_ns"]) for row in rows) // 1000000 + 1 - span_start <= 86400000:
                                feature = await measured("trace_features", cpu, feature_from_spans, rows)
                                prediction = await measured("model_score", cpu, model.decision_function,
                                                            [vector(feature, status["features"])])
                                score = float(prediction[0])
                            else:
                                historical_incomplete = True
                                partial.append("Model scoring requires a complete trace within the supported time window.")
                        if historical["samples"] >= MIN_SAMPLES:
                            stage = "Historical evidence ranking"
                            graph = await measured("graph_with_baseline", graph_for_trace, rows, trace_id, historical)
                except TimeoutError:
                    historical_incomplete = True
                    partial.append(f"{stage} reached its time limit.")
                except HTTPException as error:
                    historical_incomplete = True
                    reason = "analysis capacity is busy" if error.status_code == 429 else "storage is temporarily unavailable"
                    partial.append(f"{stage} could not finish because {reason}.")

            async def enrich_incidents():
                nonlocal incidents
                try:
                    async with asyncio.timeout(INCIDENT_SECONDS):
                        incidents = await measured("incidents", trace_incidents, workspace, trace_id)
                except TimeoutError:
                    partial.append("Related incident lookup reached its time limit.")
                except HTTPException:
                    partial.append("Related incident storage is temporarily unavailable.")

            await asyncio.gather(enrich_model(), enrich_incidents())
            candidates = [item for item in graph["candidate_ranking"] if item["score"] > 0 and item["evidence"]]
            root_duration = (int(root["end_ns"]) - int(root["start_ns"])) / 1e6
            failure_evidence = {**identified(root), "errors": sum(row["failed"] for row in rows)}
            significant_issue = operational_failure(failure_evidence) or (
                historical["samples"] >= MIN_SAMPLES and root_duration >
                max(1.5 * historical["p95"], historical["p50"] + 6 * max(1, historical["mad"]))
            )
            report = [
                {"title": "Summary", "text": f"{len(graph['exclusive_ms'])} recorded spans across {len(graph['services'])} services. Observed duration {graph['duration_ms']:.2f} ms."},
                {"title": "Primary suspected contributor", "text": f"{candidates[0]['service']} · {candidates[0]['operation']}" if significant_issue and candidates else "Evidence is insufficient to rank a contributor." if significant_issue else "Historical anomaly assessment is incomplete." if historical_incomplete else "No significant issue detected in the available telemetry."},
                {"title": "Historical comparison", "text": f"{historical['samples']} comparable retained traces. P95 {historical['p95']:.2f} ms." if historical["samples"] >= MIN_SAMPLES else f"{historical['samples']} comparable historical traces. At least {MIN_SAMPLES} are required."},
                {"title": "Observed timing contribution", "text": f"{graph['timing_contribution_ms']:.2f} ms of exclusive time in a compatible sequence, with {graph['parallel_parent_count']} parents containing overlapping children."},
                {"title": "Recorded failure origins", "text": f"{len(graph['origins'])} failed spans without a directly recorded failed child. See candidates for propagation chains."},
                {"title": "Related incidents", "text": f"{len(incidents)} incident records include this trace."
                 if incidents or not any(reason.startswith("Related incident") for reason in partial)
                 else "Incident records were unavailable during this analysis."},
                {"title": "Model finding", "text": "Isolation Forest flagged an unusual feature pattern. Operational significance depends on failure or comparable latency evidence." if score is not None and score < 0 else
                 "Isolation Forest did not flag this feature pattern." if score is not None else "No comparable model score is available."},
                {"title": "Limitations", "text": " ".join(graph["limitations"]) or "Recorded timings and parent links do not establish blocking or application-level causality."},
            ]
            related = []
            if os.getenv("TRACEFORGE_CORRELATE_SIGNALS") == "1" and asyncio.get_running_loop().time() < deadline:
                import signals
                try:
                    async with asyncio.timeout(min(1.5, max(.01,deadline-asyncio.get_running_loop().time()))):
                        related = await signals.explore(request, query, trace_id, 17)
                except (HTTPException, TimeoutError):
                    partial.append("Optional signals unavailable.")
            revision = str(root.get("observed_release") or "")
            if not re.fullmatch("[0-9a-f]{40}",revision):
                revision = None
            overlay = investigation.causal(rows[:MAX_SPANS], graph, related, revision)
            if len(rows) > MAX_SPANS or not significant_issue:
                overlay.update(decision="abstain", primary=None, uncertainty="Trace truncated or no significant issue")
            if revision and os.getenv("TRACEFORGE_GITHUB_INSTALLATIONS"):
                import repository
                try:
                    repo, _ = repository.binding(workspace)
                    async with asyncio.timeout(.4), storage() as conn:
                        cursor = await conn.execute(
                            "SELECT environment, observed FROM traceforge_deployments "
                            "WHERE workspace=%s AND repository=%s AND revision=%s AND observed<=to_timestamp(%s) "
                            "ORDER BY observed DESC LIMIT 1", (workspace, repo, revision, span_start/1000))
                        match = await cursor.fetchone()
                        if match:
                            overlay["deployment"] = {"environment":match[0], "revision":revision,
                                                     "elapsed_ms":span_start-int(match[1].timestamp()*1000)}
                            report.append({"title":"Deployment context", "text":f"Matching revision deployed to {match[0]} before the trace. Timing alone is insufficient."})
                except (HTTPException, TimeoutError, psycopg.Error):
                    partial.append("Deployment match unavailable.")
            for hypothesis in overlay["alternatives"]:
                report.append({"title":hypothesis["service"]+" · "+hypothesis["span_id"],
                               "text":" · ".join(hypothesis["support"]+hypothesis["contradictions"])})
            if overlay["decision"] == "abstain":
                for section in report:
                    if section["title"].startswith("Primary suspected"):
                        section["text"] = "No unique supported origin. Review ranked observations and contradictions."
            if overlay["primary"]:
                report.append({"title":"Supported failure path",
                               "text":" → ".join(overlay["primary"]["path"])})
            graph["causal"] = overlay
            report.append({"title":"Evidence decision", "text":overlay["uncertainty"]})
            if revision:
                report.append({"title":"Recorded revision", "text":revision + " · Check deployment history and compare changes."})
            report.extend({"title": link["caller"] + " → " + link["callee"], "text": str(link["calls"]) + " recorded calls"}
                          for link in overlay["dependencies"][:8])
            result = {"trace_id": trace_id, "graph": graph, "baseline": historical, "model": status,
                      "anomaly_score": score, "significant_issue": significant_issue, "related_incidents": incidents,
                      "partial_reasons": sorted(partial), "historical_incomplete": historical_incomplete, "report": report}
            analyses[(workspace, trace_id)] = (time.monotonic(), result)
            analyses.move_to_end((workspace, trace_id))
            while len(analyses) > 16:
                analyses.popitem(last=False)
            return result
        token = ANALYSIS_RUN.set(uuid.uuid4().hex)
        try:
            return await measured("analysis_total", bounded, workspace, work)
        finally:
            ANALYSIS_RUN.reset(token)

    @router.get("/traces/{trace_id}/analysis", response_model=Investigation)
    async def last_analysis(trace_id: str, request: Request, response: Response):
        no_store(response)
        record = analyses.get((request.state.workspace, trace_id))
        if not record or time.monotonic()-record[0] >= CACHE_SECONDS:
            raise HTTPException(404, "No recent analysis for this trace")
        result = record[1]
        try:
            async with asyncio.timeout(INCIDENT_SECONDS):
                incidents = await measured("incidents", trace_incidents, request.state.workspace, trace_id)
        except (TimeoutError, HTTPException):
            reason = "Related incident refresh is temporarily unavailable."
            return {**result, "partial_reasons": sorted(set(result["partial_reasons"]) | {reason})}
        report = [
            {**section, "text": f"{len(incidents)} incident records include this trace."}
            if section["title"] == "Related incidents" else section
            for section in result["report"]
        ]
        return {**result, "related_incidents": incidents, "report": report,
                "partial_reasons": [reason for reason in result["partial_reasons"] if not reason.startswith("Related incident")]}

    @router.get("/incidents/{incident_id}")
    async def incident(incident_id: str, request: Request, response: Response):
        no_store(response)
        items = await persist(request.state.workspace, [], storage)
        item = next((i for i in items if i["id"] == incident_id), None)
        if not item:
            raise HTTPException(404, "Incident not found")
        similar = []
        for other in items:
            if other["id"] == incident_id:
                continue
            evidence = [field for field in ("service", "pattern") if item[field] == other[field]]
            item_operation = item.get("operation_id")
            other_operation = other.get("operation_id")
            if (item_operation or other_operation) and item_operation == other_operation:
                evidence.append("operation")
            elif item_operation is None and other_operation is None and item["operation"] == other["operation"]:
                evidence.append("operation")
            if len(evidence) >= 2:
                similar.append({"id": other["id"], "service": other["service"], "operation": other["operation"],
                                "matches": evidence,
                                "resolution": other.get("resolution") if other["state"] == "resolved"
                                and item["signature"] == other["signature"] else None})
        trace_id = item["timeline"][-1]["trace_id"] if item.get("timeline") else None
        async def work():
            rows = await query(request, GRAPH_SPAN_QUERY, trace_id=trace_id, workspace=request.state.workspace)
            return await graph_for_trace(rows, trace_id) if rows else None
        graph = await bounded(request.state.workspace, work) if trace_id else None
        async with storage() as conn:
            sol_cursor = await conn.execute(
                "SELECT solution_id, incident_id, fingerprint, signature, service, operation, pattern, "
                "cause, action, recovery, patch_diff, verification_level, framework_version, preconditions, "
                "accepted_count, rejected_count, status, created_ms, updated_ms "
                "FROM traceforge_incident_solutions WHERE workspace_id=%s ORDER BY updated_ms DESC LIMIT 200",
                (request.state.workspace,),
            )
            sol_rows = [
                {
                    "solution_id": r[0], "incident_id": r[1], "fingerprint": r[2], "signature": r[3],
                    "service": r[4], "operation": r[5], "pattern": r[6], "cause": r[7], "action": r[8],
                    "recovery": r[9], "patch_diff": r[10], "verification_level": r[11],
                    "framework_version": r[12], "preconditions": r[13] or {},
                    "accepted_count": r[14], "rejected_count": r[15], "status": r[16],
                    "created_ms": r[17], "updated_ms": r[18],
                }
                for r in await sol_cursor.fetchall()
            ]
        fp = build_fingerprint(item["service"], item["operation"], item["pattern"], item["signature"])
        learned, _ = rerank_solutions(
            sol_rows,
            context={"service": item["service"], "operation": item["operation"],
                     "pattern": item["pattern"], "signature": item["signature"], "fingerprint": fp},
        )
        return {**item, "similar": sorted(similar, key=lambda i: (-len(i["matches"]), not i["resolution"]))[:8],
                "representative_graph": graph, "learned_solutions": learned[:5]}

    @router.post("/incidents/{incident_id}/state")
    async def update(incident_id: str, value: IncidentState, request: Request, response: Response):
        no_store(response)
        if value.resolution and value.state != "resolved":
            raise HTTPException(422, "Recovery evidence requires resolved state")
        now_ms = int(time.time() * 1000)
        import attestations
        if value.resolution:
            claims = value.resolution.model_dump()
            if not attestations.check(request.state.workspace, incident_id, claims):
                raise HTTPException(422, "A current isolated verifier receipt is required for behavioral verification")
        res_dump = value.resolution.model_dump(exclude={"receipt"}) if value.resolution else None
        resolution = Jsonb({**res_dump, "version": 1, "resolved_ms": now_ms, "method": "operator"}) if res_dump else None
        solution_id = None
        solution_status = None
        async with storage() as conn:
            cursor = await conn.execute(
                "UPDATE traceforge_intelligence_incidents SET state=%s, resolution=%s "
                "WHERE workspace_id=%s AND incident_id=%s RETURNING signature, payload",
                (value.state, resolution, request.state.workspace, incident_id),
            )
            row = await cursor.fetchone()
            if row is None:
                raise HTTPException(404, "Incident not found")
            if value.resolution and value.state == "resolved":
                signature, payload = row[0], row[1] or {}
                service = str(payload.get("service") or "unknown")
                operation = str(payload.get("operation") or "unknown")
                pattern = str(payload.get("pattern") or "unknown")
                fingerprint = build_fingerprint(service, operation, pattern, signature, value.resolution.knowledge_id)
                patch_diff = (value.resolution.patch_diff or "").strip() or None
                solution_id = hashlib.sha256(f"{fingerprint}:{patch_diff or ''}".encode()).hexdigest()[:24]
                if patch_diff:
                    solution_status = "verified" if value.resolution.verification_level == "behaviorally_verified" else "unverified_patch"
                else:
                    solution_status = "operator_verified"
                preconditions = dict(value.resolution.preconditions)
                if any(str(name).startswith("_tf_") for name in preconditions):
                    raise HTTPException(422, "Reserved evidence metadata")
                if any(name in preconditions and preconditions[name] != observed
                       for name, observed in [("service", service), ("operation", operation)]):
                    raise HTTPException(422, "Service or operation contradicts the incident")
                preconditions.setdefault("service", service)
                preconditions.setdefault("operation", operation)
                saved = await conn.execute(
                    "INSERT INTO traceforge_incident_solutions "
                    "(workspace_id, solution_id, incident_id, fingerprint, signature, service, operation, pattern, "
                    "cause, action, recovery, patch_diff, verification_level, framework_version, preconditions, "
                    "accepted_count, rejected_count, status, created_ms, updated_ms) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,0,%s,%s,%s) "
                    "ON CONFLICT (workspace_id, solution_id) DO UPDATE SET "
                    "recovery=excluded.recovery, verification_level=excluded.verification_level, "
                    "framework_version=excluded.framework_version, preconditions=excluded.preconditions, "
                    "status=excluded.status, updated_ms=excluded.updated_ms "
                    "WHERE traceforge_incident_solutions.status NOT IN ('stale','rejected') "
                    "AND (traceforge_incident_solutions.status <> 'verified' OR excluded.status = 'verified') "
                    "RETURNING status",
                    (
                        request.state.workspace, solution_id, incident_id, fingerprint, signature,
                        service, operation, pattern, value.resolution.cause, value.resolution.action,
                        value.resolution.recovery, patch_diff, value.resolution.verification_level,
                        value.resolution.framework_version, Jsonb(preconditions), solution_status, now_ms, now_ms,
                    ),
                )
                if await saved.fetchone() is None:
                    # The surrounding transaction must roll back the incident change too.
                    raise HTTPException(409, "This solution was retired or requires fresh verifier evidence")
        workspace = request.state.workspace
        for key in tuple(overviews):
            if key[0] == workspace:
                del overviews[key]
        for key in tuple(overview_flights):
            if key[0] == workspace:
                del overview_flights[key]
        return {"state": value.state, **({"solution_id": solution_id, "solution_status": solution_status} if solution_id else {})}

    @router.get("/solutions")
    async def list_solutions(
        request: Request,
        response: Response,
        service: str | None = None,
        operation: str | None = None,
        pattern: str | None = None,
        signature: str | None = None,
        framework_version: str | None = None,
        exception_type: str | None = None,
        knowledge_id: str | None = None,
        include_stale: bool = False,
    ):
        no_store(response)
        async with storage() as conn:
            cursor = await conn.execute(
                "SELECT solution_id, incident_id, fingerprint, signature, service, operation, pattern, "
                "cause, action, recovery, patch_diff, verification_level, framework_version, preconditions, "
                "accepted_count, rejected_count, status, created_ms, updated_ms "
                "FROM traceforge_incident_solutions WHERE workspace_id=%s ORDER BY updated_ms DESC LIMIT 200",
                (request.state.workspace,),
            )
            rows = [
                {
                    "solution_id": r[0], "incident_id": r[1], "fingerprint": r[2], "signature": r[3],
                    "service": r[4], "operation": r[5], "pattern": r[6], "cause": r[7], "action": r[8],
                    "recovery": r[9], "patch_diff": r[10], "verification_level": r[11],
                    "framework_version": r[12], "preconditions": r[13] or {},
                    "accepted_count": r[14], "rejected_count": r[15], "status": r[16],
                    "created_ms": r[17], "updated_ms": r[18],
                }
                for r in await cursor.fetchall()
            ]
        fp = build_fingerprint(service or "", operation or "", pattern or "", signature or "", knowledge_id) if (service and operation and signature) else None
        ctx = {
            "service": service, "operation": operation, "pattern": pattern,
            "signature": signature, "framework_version": framework_version,
            "exception_type": exception_type, "knowledge_id": knowledge_id,
            "fingerprint": fp,
        }
        ranked, excluded = rerank_solutions(rows, context=ctx, current_version=framework_version, include_stale=include_stale)
        return {"items": ranked[:25], "excluded": excluded, "total": len(rows)}

    @router.post("/solutions/{solution_id}/feedback")
    async def feedback_solution(solution_id: str, value: SolutionFeedback, request: Request, response: Response):
        no_store(response)
        if not re.fullmatch(r"[0-9a-f]{24}", solution_id):
            raise HTTPException(422, "Invalid solution ID")
        if not value.recovery.strip():
            raise HTTPException(422, "Recovery evidence is required")
        now_ms = int(time.time() * 1000)
        async with storage() as conn:
            cursor = await conn.execute(
                "SELECT accepted_count, rejected_count, status, patch_diff FROM traceforge_incident_solutions "
                "WHERE workspace_id=%s AND solution_id=%s FOR UPDATE",
                (request.state.workspace, solution_id),
            )
            row = await cursor.fetchone()
            if row is None:
                raise HTTPException(404, "Solution not found")
            accepted, rejected, status, patch_diff = row[0], row[1], row[2], row[3]
            if status == "unverified_patch" and value.verdict == "accepted":
                raise HTTPException(422, "Unverified patch cannot be promoted by feedback alone")
            if value.verdict == "accepted":
                accepted += 1
            else:
                rejected += 1
                if rejected >= 2 or (patch_diff and rejected > accepted):
                    status = "stale"
            await conn.execute(
                "UPDATE traceforge_incident_solutions SET accepted_count=%s, rejected_count=%s, status=%s, updated_ms=%s "
                "WHERE workspace_id=%s AND solution_id=%s",
                (accepted, rejected, status, now_ms, request.state.workspace, solution_id),
            )
        return {"solution_id": solution_id, "accepted_count": accepted, "rejected_count": rejected, "status": status}

    # A single application-owned scheduler reuses the normal workspace cache, SQL
    # filters, model slots and PostgreSQL reconciliation. No request credentials retained.
    notified = set()

    async def watch(app):
        from types import SimpleNamespace
        try:
            interval = max(300, min(86400,int(os.getenv("TRACEFORGE_MONITOR_SECONDS","1800"))))
        except ValueError:
            interval = 1800
        workspaces = list(dict.fromkeys(os.getenv("TRACEFORGE_MONITOR_WORKSPACES","").split(",")))
        for tenant in workspaces[:3]:
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", tenant):
                continue
            request = SimpleNamespace(app=app, state=SimpleNamespace(workspace=tenant))
            try:
                backend = getattr(app.state, "tinybird", None)
                journal = getattr(backend,"journal",None)
                if journal:
                    # Reserve before calling storage, including a failed or cancelled cycle.
                    budget = backend.report()
                    remaining = budget["remaining"]
                    if remaining < 3:
                        continue
                    spacing = interval if not notified else max(300,interval//2)
                    if remaining < budget["budget"]*.2:
                        spacing = min(86400,max(3600,interval*2))
                    if not await asyncio.to_thread(journal.schedule,tenant,spacing):
                        continue


                info = await overview_result(request,60,7)
                # The SQL transition survives worker restarts. Missing services
                # are unknown, never inferred to have recovered.
                for row in info["reliability"]:
                    identity=(tenant, row["service"])
                    if row["burn_alert"]:
                        active = True
                    elif row["recovered_in_sample"]:
                        active = False
                    else:
                        continue
                    # The overview has completed account storage initialization.
                    # Only a transition may emit a log. The API never stores a session key.
                    async with storage() as db:
                        changed = await burn_transition(db,tenant,row["service"],active)
                    if active:
                        notified.add(identity)
                    else:
                        notified.discard(identity)
                    if not changed:
                        continue
                    LOG.log(logging.WARNING if active else logging.INFO,
                            "sample_burn state=%s monitor=%d service_ref=%s",
                            "opened" if active else "recovered", workspaces.index(tenant)+1,
                            hashlib.sha256(repr(identity).encode()).hexdigest()[:16])
            except Exception:
                LOG.warning("scheduled_intelligence_unavailable")
        store = getattr(app.state, "tinybird", None)
        if store:
            daily = store.report()
            remaining = max(0,daily["remaining"])
            # Never accelerate once below the reserved 20% headroom.
            if remaining < daily["budget"]*.2:
                interval = max(3600,interval*2)
            elif notified:
                interval = max(300,interval//2)
        await asyncio.sleep(min(interval,86400))

    async def monitor_workspaces(app):
        while True:
            await watch(app)

    router.monitor_workspaces = monitor_workspaces
    return router
