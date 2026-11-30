import os
import time
from enum import StrEnum

import psycopg
from celery import Celery
from celery.signals import worker_init
from opentelemetry import trace
from opentelemetry.instrumentation.celery import CeleryInstrumentor
from prometheus_client import Counter, Histogram, start_http_server

from demo.telemetry import setup


class Scenario(StrEnum):
    FAST = "fast"
    SLOW = "slow"
    DATABASE = "database"
    QUEUE = "queue"
    DELAYED = "delayed"
    TASK_ERROR = "task-error"
    RETRY = "retry"
    ERROR = "error"
    WORKFLOW = "workflow"


app = Celery("traceforge-demo", broker=os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
completed = Counter("traceforge_demo_tasks_total", "Demo task attempts", ["outcome"])
queue_wait = Histogram("traceforge_demo_queue_wait_seconds", "Elapsed time since task was submitted")
tracer = trace.get_tracer(__name__)


@worker_init.connect
def start_worker(**kwargs):
    setup()
    CeleryInstrumentor().instrument()
    start_http_server(9464)


def database():
    with tracer.start_as_current_span("SELECT", kind=trace.SpanKind.CLIENT) as span:
        span.set_attribute("db.system.name", "postgresql")
        with psycopg.connect(host="postgres", dbname="traceforge", user="traceforge", connect_timeout=3) as db:
            db.execute("SELECT pg_sleep(1.2)")


@app.task(bind=True, max_retries=1)
def process(self, scenario, submitted):
    wait = max(0, time.time() - submitted)
    queue_wait.observe(wait)
    trace.get_current_span().set_attribute("traceforge.demo.queue_delay_seconds", wait)
    try:
        if scenario == Scenario.TASK_ERROR:
            raise RuntimeError("Deliberate demo task failure")
        if scenario == Scenario.RETRY and self.request.retries == 0:
            completed.labels("retry").inc()
            raise self.retry(countdown=1)
        database()
    except Exception as exc:
        from celery.exceptions import Retry

        if not isinstance(exc, Retry):
            completed.labels("error").inc()
        raise
    completed.labels("success").inc()
