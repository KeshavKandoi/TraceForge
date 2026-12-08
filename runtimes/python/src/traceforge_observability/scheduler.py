"""Trace actual APScheduler 3 job calls, inside their execution context."""

import inspect
from importlib.metadata import version

from opentelemetry import trace
from opentelemetry.context import Context


class JobCall:
    """Proxy for one run. The stored Job and its serialized callable stay intact."""

    def __init__(self, job, func):
        self.job = job
        self.func = func

    def __getattr__(self, name):
        return getattr(self.job, name)


def execution(func):
    name = func.__name__ if inspect.isroutine(func) else ""
    return trace.get_tracer("traceforge.apscheduler").start_as_current_span(
        "APScheduler job", context=Context(), kind=trace.SpanKind.INTERNAL,
        attributes={"traceforge.job.function": name},
        record_exception=False, set_status_on_exception=False,
    )


def run_job(job, jobstore_alias, run_times, logger_name):
    from apscheduler.executors.base import run_job as run

    def invoke(*args, **kwargs):
        with execution(job.func) as span:
            try:
                return job.func(*args, **kwargs)
            except Exception:
                span.set_status(trace.StatusCode.ERROR)
                raise

    return run(JobCall(job, invoke), jobstore_alias, run_times, logger_name)


def instrument():
    if version("apscheduler").split(".", 1)[0] != "3":
        return
    from apscheduler.executors import asyncio, pool

    if asyncio.run_job is run_job:
        return
    original_coroutine_runner = asyncio.run_coroutine_job
    if not inspect.iscoroutinefunction(original_coroutine_runner):
        return

    async def run_coroutine_job(job, jobstore_alias, run_times, logger_name):
        async def invoke(*args, **kwargs):
            with execution(job.func) as span:
                try:
                    return await job.func(*args, **kwargs)
                except Exception:
                    span.set_status(trace.StatusCode.ERROR)
                    raise

        return await original_coroutine_runner(JobCall(job, invoke), jobstore_alias, run_times, logger_name)

    # Patch the executor's runner references rather than add_job. This also
    # covers jobs loaded from stores and leaves scheduling and misfires to APScheduler.
    pool.run_job = run_job
    asyncio.run_job = run_job
    asyncio.run_coroutine_job = run_coroutine_job
