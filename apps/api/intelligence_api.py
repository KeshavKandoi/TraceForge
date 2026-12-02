"""Workspace-scoped, on-demand Intelligence routes."""
import asyncio
import hashlib
import logging
import os
import time
import uuid
from collections import Counter, OrderedDict
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

import accounts
from intelligence import ANALYSIS_RUN, FEATURES, MIN_SAMPLES, SCHEMA_VERSION, analyze_graph, baseline, evaluate_window, fit, incident_groups, safe_label, summarize, utc_now, vector
from queries import DURATION, ERROR, STAMP, TRACE_END, TRACE_ID, WORKSPACE_FILTER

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
FEATURE_QUERY = f"""
SELECT TraceId AS trace_id, toString(intDiv(min(toUnixTimestamp64Nano(Timestamp)), 1000000)) AS start_ms,
       argMin(toString(ServiceName), (not empty(ParentSpanId), Timestamp, SpanId)) AS service,
       argMin(toString(SpanName), (not empty(ParentSpanId), Timestamp, SpanId)) AS operation,
       (max(toUnixTimestamp64Nano(Timestamp) + toInt64({DURATION})) - min(toUnixTimestamp64Nano(Timestamp))) / 1000000 AS duration_ms,
       uniqExact(SpanId) AS spans, uniqExact(ServiceName) AS services,
       uniqExactIf(SpanId, {ERROR}) AS errors,
       maxIf({DURATION}, mapContains(SpanAttributes, 'db.system') OR mapContains(SpanAttributes, 'db.system.name')) / 1000000 AS database_ms,
       maxIf({DURATION}, toString(SpanKind) = 'Client' AND (mapContains(SpanAttributes, 'http.method') OR mapContains(SpanAttributes, 'http.request.method'))) / 1000000 AS external_ms
FROM otel_traces
WHERE {WORKSPACE_FILTER} AND TraceId != ''
  AND Timestamp >= fromUnixTimestamp64Milli({{start:Int64}}) AND Timestamp < fromUnixTimestamp64Milli({{end:Int64}})
GROUP BY TraceId
ORDER BY start_ms DESC, TraceId DESC
LIMIT {{limit:UInt16}}
"""
GRAPH_SPAN_QUERY = f"""
SELECT SpanId AS span_id, ParentSpanId AS parent_id, ServiceName AS service,
       SpanName AS operation, toString({STAMP}) AS start_ns, toString({TRACE_END}) AS end_ns, {ERROR} AS failed,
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
INCIDENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS traceforge_intelligence_incidents (
    workspace_id text NOT NULL, incident_id text NOT NULL, signature text NOT NULL,
    first_ms bigint NOT NULL, last_ms bigint NOT NULL, state text NOT NULL DEFAULT 'open',
    payload jsonb NOT NULL, PRIMARY KEY (workspace_id, incident_id)
);
CREATE INDEX IF NOT EXISTS traceforge_intelligence_incidents_recent
    ON traceforge_intelligence_incidents (workspace_id, last_ms DESC);
CREATE TABLE IF NOT EXISTS traceforge_intelligence_models (
    workspace_id text PRIMARY KEY, metadata jsonb NOT NULL
);
"""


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


class IncidentState(BaseModel):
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
    model: dict[str, Any]
    summary: dict[str, Any]
    anomalies: list[dict[str, Any]]
    regressions: list[dict[str, Any]]
    incidents: list[dict[str, Any]]
    sampling: dict[str, Any]
    anomaly_trend: list[dict[str, int]]
    investigations: list[dict[str, str]]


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
            "SELECT incident_id, signature, first_ms, last_ms, state, payload FROM traceforge_intelligence_incidents "
            "WHERE workspace_id = %s ORDER BY last_ms DESC LIMIT 100", (workspace,),
        )
        incidents = {row[0]: {**row[5], "id": row[0], "signature": row[1], "first_ms": row[2], "last_ms": row[3], "state": row[4]}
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
            payload = {"timeline": timeline, "service": rows[0]["service"], "operation": rows[0]["operation"],
                       "severity": "high" if any(r["errors"] for r in rows) else "warning",
                       "pattern": "Failed traces" if any(r["errors"] for r in rows) else "Latency or feature anomalies",
                       "traces": all_traces, "retained_trace_count": len(all_traces)}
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
            output.append({**row, "service": safe_label(row["service"], 128), "operation": safe_label(row["operation"], 256),
                           "start_ms": int(row["start_ms"]), **{key: float(row[key]) for key in FEATURES}})
        return output

    def trim_model_cache():
        while len(cache) + len(histories) > CACHE_LIMIT:
            if histories and (not cache or next(iter(histories.values()))[0] <= next(iter(cache.values()))[0]):
                histories.popitem(last=False)
            else:
                cache.popitem(last=False)

    async def trained(request, cutoff, days, stage=None, on_history=None, *, wait=True):
        workspace = request.state.workspace
        feature_names = tuple(name for name in FEATURES if name in
                              os.getenv("TRACEFORGE_INTELLIGENCE_FEATURES", ",".join(FEATURES)).split(",")) or FEATURES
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
            await store_model(workspace, status)
            return history, model, status

        fresh = task is None
        if fresh:
            if len(training) >= 1 or cpu_slots.locked():
                if not wait:
                    if stale:
                        return history, stale[2], {**stale[3], "state": "preparing"}, False
                    return history, None, {"state": "preparing", "samples": len(history)}, False
                raise HTTPException(429, "Analysis CPU capacity is busy. Try again shortly")
            task = asyncio.create_task(fit_and_cache())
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

    @router.get("/overview", response_model=Overview)
    async def overview(request: Request, response: Response, minutes: int = Query(60, ge=15, le=1440),
                       days: int = Query(7, ge=1, le=14)):
        no_store(response)
        workspace = request.state.workspace
        async def work():
            now = int(time.time()*1000)
            cutoff = now - minutes * 60000
            history, model, status, _ = await trained(request, cutoff, days)
            current = await extract(request, cutoff, now, WINDOW_LIMIT)
            findings, regressions, profiles = await cpu(evaluate_window, history, current, model, status["features"])
            flagged = {item["trace_id"]: item for item in findings}
            for item in current:
                if item["errors"]:
                    flagged.setdefault(item["trace_id"], item)
            groups = await cpu(lambda: list(incident_groups(flagged.values())))
            incidents = await persist(workspace, groups, storage)
            anomalous = len(findings)
            priority = len(flagged)
            normal = len(current) - priority
            return {"model": {**status, "operation_baselines": sum(b["samples"] >= MIN_SAMPLES for b in profiles.values())},
                    "summary": {**summarize(current), "window_minutes": minutes, "capped": len(current) == WINDOW_LIMIT,
                                "workspace_baseline": baseline([row["duration_ms"] for row in history])},
                    "anomalies": findings, "regressions": regressions, "incidents": incidents,
                    "anomaly_trend": [{"start_ms": bucket, "count": count} for bucket, count in sorted(
                        Counter(item["start_ms"] // 900000 * 900000 for item in findings).items())],
                    "investigations": [{"trace_id": trace_id, "description": record[1]["report"][0]["text"]}
                                       for (owner, trace_id), record in reversed(analyses.items())
                                       if owner == workspace and time.monotonic()-record[0] < CACHE_SECONDS],
                    "sampling": {"observed": len(current), "priority": priority, "anomalous": anomalous,
                                 "normal_ratio": .1 if normal >= 40 else 1,
                                 "estimated_retained": round(priority + normal * (.1 if normal >= 40 else 1)),
                                 "assumptions": "Illustrative tail policy on a bounded retained sample. Keep observed errors and anomalies, then sample normal traces. Head sampling cannot restore discarded traces."}}
        return await bounded(workspace, work)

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
        result = await overview(request, response, minutes=minutes, days=7)
        findings = result["anomalies"]
        return {"items": findings[offset:offset+limit], "total": len(findings), "model": result["model"]}

    @router.get("/sampling/recommendations")
    async def recommendations(request: Request, response: Response):
        return (await overview(request, response, minutes=60, days=7))["sampling"]

    async def graph_for_trace(rows, trace_id, historical=None):
        graph_rows = []
        for row in rows[:MAX_SPANS]:
            graph_rows.append({
                **{key: row[key] for key in ("span_id", "parent_id", "start_ns", "end_ns", "failed", "kind",
                                             "exception_observed", "http_status_class", "database_span")},
                "service": safe_label(row["service"], 128), "operation": safe_label(row["operation"], 256),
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
                    root_key = (safe_label(root["service"], 128), safe_label(root["operation"], 256))
                    historical = baseline([row["duration_ms"] for row in history
                                           if (row["service"], row["operation"]) == root_key])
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
            significant_issue = any(row["failed"] for row in rows) or (score is not None and score < 0) or (
                historical["samples"] >= MIN_SAMPLES and root_duration >
                max(1.5 * historical["p95"], historical["p50"] + 6 * max(1, historical["mad"]))
            )
            report = [
                {"title": "Summary", "text": f"{len(graph['exclusive_ms'])} recorded spans across {len(graph['services'])} services. Observed duration {graph['duration_ms']:.2f} ms."},
                {"title": "Primary suspected contributor", "text": f"{candidates[0]['service']} · {candidates[0]['operation']}" if significant_issue and candidates else "Evidence is insufficient to rank a contributor." if significant_issue else "No recorded failure detected. Historical anomaly assessment is incomplete." if historical_incomplete else "No significant issue detected in the available telemetry."},
                {"title": "Historical comparison", "text": f"{historical['samples']} comparable retained traces. P95 {historical['p95']:.2f} ms." if historical["samples"] >= MIN_SAMPLES else f"{historical['samples']} comparable historical traces. At least {MIN_SAMPLES} are required."},
                {"title": "Observed timing contribution", "text": f"{graph['timing_contribution_ms']:.2f} ms of exclusive time in a compatible sequence, with {graph['parallel_parent_count']} parents containing overlapping children."},
                {"title": "Recorded failure origins", "text": f"{len(graph['origins'])} failed spans without a directly recorded failed child. See candidates for propagation chains."},
                {"title": "Related incidents", "text": f"{len(incidents)} incident records include this trace."
                 if incidents or not any(reason.startswith("Related incident") for reason in partial)
                 else "Incident records were unavailable during this analysis."},
                {"title": "Model finding", "text": "Isolation Forest flagged this feature pattern." if score is not None and score < 0 else
                 "Isolation Forest did not flag this feature pattern." if score is not None else "No comparable model score is available."},
                {"title": "Limitations", "text": " ".join(graph["limitations"]) or "Recorded timings and parent links do not establish blocking or application-level causality."},
            ]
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
            evidence = [field for field in ("service", "operation", "pattern") if item[field] == other[field]]
            if len(evidence) >= 2:
                similar.append({"id": other["id"], "service": other["service"], "operation": other["operation"],
                                "matches": evidence})
        trace_id = item["timeline"][-1]["trace_id"] if item.get("timeline") else None
        async def work():
            rows = await query(request, GRAPH_SPAN_QUERY, trace_id=trace_id, workspace=request.state.workspace)
            return await graph_for_trace(rows, trace_id) if rows else None
        graph = await bounded(request.state.workspace, work) if trace_id else None
        return {**item, "similar": sorted(similar, key=lambda i: -len(i["matches"]))[:8], "representative_graph": graph}

    @router.post("/incidents/{incident_id}/state")
    async def update(incident_id: str, value: IncidentState, request: Request, response: Response):
        no_store(response)
        async with storage() as conn:
            updated = await conn.execute(
                "UPDATE traceforge_intelligence_incidents SET state=%s WHERE workspace_id=%s AND incident_id=%s",
                (value.state, request.state.workspace, incident_id),
            )
            if updated.rowcount != 1:
                raise HTTPException(404, "Incident not found")
        return {"state": value.state}

    return router
