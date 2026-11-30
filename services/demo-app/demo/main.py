import asyncio
from time import monotonic, time

from fastapi import FastAPI, HTTPException, Request
from opentelemetry import trace
from opentelemetry.instrumentation.celery import CeleryInstrumentor
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from prometheus_client import Counter, Histogram, make_asgi_app
from starlette.concurrency import run_in_threadpool

from demo.tasks import Scenario, database, process
from demo.telemetry import setup

setup()
CeleryInstrumentor().instrument()
app = FastAPI(title="TraceForge Demo")
FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics,health")
app.mount("/metrics", make_asgi_app())
requests = Counter("traceforge_http_requests_total", "Demo HTTP requests", ["status"])
duration = Histogram("traceforge_http_duration_seconds", "Demo HTTP request latency")
tracer = trace.get_tracer(__name__)


@app.middleware("http")
async def measure(request: Request, call_next):
    if not request.url.path.startswith("/demo/"):
        return await call_next(request)
    started = monotonic()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        requests.labels(str(status)).inc()
        duration.observe(monotonic() - started)


@app.get("/health")
async def health():
    return {"status": "ready"}


@app.post("/demo/{scenario}")
async def run(scenario: Scenario):
    current = trace.get_current_span()
    trace_id = f"{current.get_span_context().trace_id:032x}"
    if scenario == Scenario.SLOW:
        await asyncio.sleep(1.2)
    elif scenario == Scenario.DATABASE:
        await run_in_threadpool(database)
    elif scenario == Scenario.ERROR:
        with tracer.start_as_current_span("demo.external_call", kind=trace.SpanKind.CLIENT) as span:
            span.set_status(trace.StatusCode.ERROR, "Synthetic external dependency failure")
        raise HTTPException(502, detail={"trace_id": trace_id, "message": "Synthetic external dependency failure"})
    elif scenario == Scenario.WORKFLOW:
        with tracer.start_as_current_span("invoke_agent demo") as agent:
            agent.set_attribute("gen_ai.operation.name", "invoke_agent")
            with tracer.start_as_current_span("retrieval"):
                await asyncio.sleep(0.025)
            with tracer.start_as_current_span("chat demo-model") as model:
                model.set_attributes({"gen_ai.operation.name": "chat", "gen_ai.request.model": "demo-model",
                                      "traceforge.demo.synthetic": True})
                await asyncio.sleep(0.05)
    elif scenario in {Scenario.QUEUE, Scenario.DELAYED, Scenario.TASK_ERROR, Scenario.RETRY}:
        countdown = 3 if scenario == Scenario.DELAYED else 0
        task = await run_in_threadpool(process.apply_async, args=(scenario, time()), countdown=countdown)
        return {"trace_id": trace_id, "sampled": current.get_span_context().trace_flags.sampled, "task_id": task.id}
    return {"trace_id": trace_id, "sampled": current.get_span_context().trace_flags.sampled}
