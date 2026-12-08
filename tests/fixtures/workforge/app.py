"""Scheduled commit fixture with a local proxy standing in for GitHub."""

import os
from contextlib import asynccontextmanager

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI, Request, Response
from opentelemetry import trace
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool
from starlette.middleware.cors import CORSMiddleware

scheduler = AsyncIOScheduler()
database = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
git_base = "http://api.github.com/repos/fixture-private-owner/fixture-private-repo"
target = git_base + "/git/commits?secret=fixture-private-query"
ref = git_base + "/git/ref/heads/fixture-private-ref"
update_ref = git_base + "/git/refs/heads/fixture-private-ref"


def business_span(name, **kwargs):
    return trace.get_tracer("workforge.fixture").start_as_current_span(
        name, attributes={"traceforge.operation.source": "explicit"}, **kwargs,
    )


def prepare_commit(schedule_context, schedule_id):
    with business_span("commit.prepare", links=[trace.Link(schedule_context)]):
        with database.connect() as connection:
            row = connection.execute(text("SELECT state FROM schedules WHERE id = :id"),
                                     {"id": schedule_id}).scalar_one()
            assert row == "queued"


def finish_commit(schedule_id):
    with business_span("schedule.update"):
        with database.begin() as connection:
            connection.execute(text("UPDATE schedules SET state = 'complete' WHERE id = :id"),
                               {"id": schedule_id})
    trace.get_current_span().set_attribute("traceforge.job.business_outcome", "completed")


def commit_requests():
    return [
        ("GET", git_base, {}),
        ("GET", ref, {}),
        ("POST", target, {"message": "fixture-private-commit"}),
        ("PATCH", update_ref, {"sha": "fixture-private-sha"}),
    ]


async def execute_commit(schedule_context, schedule_id):
    prepare_commit(schedule_context, schedule_id)
    async with httpx.AsyncClient(proxy=os.environ["FIXTURE_GITHUB_PROXY"]) as client:
        for method, url, payload in commit_requests():
            response = await client.request(method, url, json=payload,
                                            headers={"Authorization": "Bearer fixture-private-credential"})
            response.raise_for_status()
    finish_commit(schedule_id)


def execute_commit_sync(schedule_context, schedule_id):
    prepare_commit(schedule_context, schedule_id)
    with httpx.Client(proxy=os.environ["FIXTURE_GITHUB_PROXY"]) as client:
        for method, url, payload in commit_requests():
            response = client.request(method, url, json=payload,
                                      headers={"Authorization": "Bearer fixture-private-credential"})
            response.raise_for_status()
    finish_commit(schedule_id)


@asynccontextmanager
async def lifespan(_app):
    with database.begin() as connection:
        connection.execute(text("CREATE TABLE schedules (id TEXT PRIMARY KEY, state TEXT)"))
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown()


app = FastAPI(lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["https://fixture.example"], allow_methods=["POST"])


@app.post("/schedules/{schedule_id}", status_code=202)
async def create_schedule(schedule_id: str, mode: str = "async"):
    handler = execute_commit_sync if mode == "sync" else execute_commit
    with trace.get_tracer("workforge.fixture").start_as_current_span(
        "schedule.register", attributes={"traceforge.operation.source": "explicit"}
    ) as registration:
        with database.begin() as connection:
            connection.execute(text("INSERT INTO schedules VALUES (:id, 'queued')"), {"id": schedule_id})
        scheduler.add_job(handler, "date", id=schedule_id, args=[registration.get_span_context(), schedule_id])
    return {"accepted": True}


@app.options("/schedules/{schedule_id}", status_code=204)
async def options(schedule_id: str):
    return None


@app.post("/auth/login")
async def login(request: Request):
    payload = await request.json()
    return Response(status_code=204 if payload.get("password") == "fixture-private-valid" else 401)


@app.post("/auth/logout", status_code=204)
async def logout():
    return None


@app.get("/dashboard")
async def dashboard():
    endpoints = [
        ("POST", "http://fixture.supabase.co/auth/v1/token?grant_type=password"),
        ("GET", "http://fixture.supabase.co/rest/v1/fixture-private-table"),
        ("GET", "http://www.googleapis.com/calendar/v3/calendars/fixture-private-calendar/events"),
        ("POST", "http://gmail.googleapis.com/gmail/v1/users/fixture-private-user/messages/send"),
        ("POST", "http://generativelanguage.googleapis.com/v1beta/models/fixture-private-model:generateContent"),
    ]
    async with httpx.AsyncClient(proxy=os.environ["FIXTURE_GITHUB_PROXY"]) as client:
        for method, url in endpoints:
            (await client.request(method, url)).raise_for_status()
    return {"jobs": len(scheduler.get_jobs())}


@app.get("/calendars/{calendar_id}/events")
async def calendar_events(calendar_id: str):
    return {"events": []}


@app.post("/workflows/{workflow_id}/execute", status_code=202)
async def execute_workflow(workflow_id: str):
    return {"accepted": True}
