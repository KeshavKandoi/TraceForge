"""Scheduled commit fixture with a local proxy standing in for GitHub."""

import os
from contextlib import asynccontextmanager

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from opentelemetry import trace
from sqlalchemy import create_engine, text
from starlette.middleware.cors import CORSMiddleware

scheduler = AsyncIOScheduler()
database = create_engine("sqlite://")
git_base = "http://api.github.com/repos/fixture-private-owner/fixture-private-repo/git"
target = git_base + "/commits?secret=fixture-private-query"
ref = git_base + "/ref/heads/fixture-private-ref"


def prepare_commit(schedule_context):
    # Illustrate a link when an application has deliberately retained context.
    with trace.get_tracer("workforge.fixture").start_as_current_span(
        "commit.prepare", links=[trace.Link(schedule_context)]
    ):
        pass
    with database.connect() as connection:
        connection.execute(text("SELECT 'fixture-private-sql'"))

async def execute_commit(schedule_context):
    prepare_commit(schedule_context)
    async with httpx.AsyncClient(proxy=os.environ["FIXTURE_GITHUB_PROXY"]) as client:
        response = await client.post(target, json={"message": "fixture-private-commit"},
                                     headers={"Authorization": "Bearer fixture-private-credential"})
        response.raise_for_status()
        (await client.get(ref)).raise_for_status()


def execute_commit_sync(schedule_context):
    prepare_commit(schedule_context)
    with httpx.Client(proxy=os.environ["FIXTURE_GITHUB_PROXY"]) as client:
        response = client.post(target, json={"message": "fixture-private-commit"},
                               headers={"Authorization": "Bearer fixture-private-credential"})
        response.raise_for_status()
        client.get(ref).raise_for_status()


@asynccontextmanager
async def lifespan(_app):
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
        scheduler.add_job(handler, "date", id=schedule_id, args=[registration.get_span_context()])
    return {"accepted": True}


@app.options("/schedules/{schedule_id}", status_code=204)
async def options(schedule_id: str):
    return None
