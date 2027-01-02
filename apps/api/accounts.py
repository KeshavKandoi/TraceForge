import asyncio
import hashlib
import hmac
import os
import re
import secrets
from contextlib import asynccontextmanager

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated

router = APIRouter(prefix="/api/v1/auth")
COOKIE = "__Host-traceforge-session"
SESSION_SECONDS = 30 * 86400
WORKSPACE = re.compile(r"[0-9a-f]{32}")
SESSION = re.compile(r"[A-Za-z0-9_-]{43}")
password_slots = asyncio.Semaphore(4)

SCHEMA = """
CREATE TABLE IF NOT EXISTS traceforge_accounts (
    email text PRIMARY KEY,
    password_hash text NOT NULL,
    workspace_id text UNIQUE NOT NULL
);
ALTER TABLE traceforge_accounts ADD COLUMN IF NOT EXISTS username text;
ALTER TABLE traceforge_accounts ADD COLUMN IF NOT EXISTS ingestion_version bigint NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS traceforge_sessions (
    digest text PRIMARY KEY,
    workspace_id text NOT NULL REFERENCES traceforge_accounts(workspace_id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS traceforge_sessions_expiry ON traceforge_sessions(expires_at);
"""


@asynccontextmanager
async def database():
    try:
        async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"], connect_timeout=5) as conn:
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            yield conn
    except psycopg.Error:
        raise HTTPException(503, "Account storage temporarily unavailable") from None


async def initialize():
    async with database() as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(638150722)")
        await conn.execute(SCHEMA)


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=12, max_length=128)


class SignupCredentials(Credentials):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=40, pattern=r"^[\p{L}\p{N}][\p{L}\p{N} ._-]*$")] | None = None


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


def password_hash(password, salt):
    digest = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=64 * 1024 * 1024)
    return f"{salt.hex()}:{digest.hex()}"


async def hash_password(password, salt):
    if password_slots.locked():
        raise HTTPException(429, "Authentication capacity is busy. Try again shortly",
                            headers={"Retry-After": "1"})
    await password_slots.acquire()
    task = asyncio.create_task(asyncio.to_thread(password_hash, password, salt))

    def release(finished):
        password_slots.release()
        if not finished.cancelled():
            finished.exception()

    # Cancelling the client cannot stop scrypt in its worker thread.
    task.add_done_callback(release)
    return await asyncio.shield(task)


def enabled(request):
    if not request.app.state.multi_user:
        raise HTTPException(404, "Account sign-in is disabled")


def session_digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


async def account_for_session(request):
    value = request.cookies.get(COOKIE, "")
    if not SESSION.fullmatch(value):
        raise HTTPException(401, "Sign in to your workspace")
    async with database() as conn:
        result = await conn.execute(
            "SELECT account.workspace_id, account.email, account.username FROM traceforge_sessions AS session "
            "JOIN traceforge_accounts AS account USING (workspace_id) "
            "WHERE session.digest = %s AND session.expires_at > now()",
            (session_digest(value),),
        )
        row = await result.fetchone()
    if not row:
        raise HTTPException(401, "Sign in to your workspace")
    return row


async def workspace_for_session(request):
    workspace, _, _ = await account_for_session(request)
    return workspace


async def start_session(conn, workspace, response):
    value = secrets.token_urlsafe(32)
    await conn.execute("DELETE FROM traceforge_sessions WHERE expires_at <= now()")
    await conn.execute(
        "INSERT INTO traceforge_sessions VALUES (%s, %s, now() + make_interval(secs => %s))",
        (session_digest(value), workspace, SESSION_SECONDS),
    )
    response.set_cookie(COOKIE, value, max_age=SESSION_SECONDS, secure=True, httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"


@router.post("/signup", status_code=201)
async def signup(data: SignupCredentials, request: Request):
    enabled(request)
    digest = await hash_password(data.password, secrets.token_bytes(16))
    workspace = secrets.token_hex(16)
    async with database() as conn:
        result = await conn.execute(
            "INSERT INTO traceforge_accounts (email, password_hash, workspace_id, username) VALUES (%s, %s, %s, %s) ON CONFLICT (email) DO NOTHING",
            (data.email.lower(), digest, workspace, data.username),
        )
        if result.rowcount != 1:
            raise HTTPException(409, "Could not create an account with that email")
    return {"signed_in": False}


@router.post("/login")
async def login(data: Credentials, request: Request, response: Response):
    enabled(request)
    async with database() as conn:
        result = await conn.execute(
            "SELECT password_hash, workspace_id FROM traceforge_accounts WHERE email = %s", (data.email.lower(),),
        )
        row = await result.fetchone()
    salt = bytes.fromhex(row[0].split(":", 1)[0]) if row else bytes(16)
    digest = await hash_password(data.password, salt)
    if not row or not hmac.compare_digest(digest, row[0]):
        raise HTTPException(401, "Invalid email or password")
    async with database() as conn:
        current = await conn.execute(
            "SELECT 1 FROM traceforge_accounts WHERE workspace_id = %s AND password_hash = %s FOR UPDATE",
            (row[1], row[0]),
        )
        if not await current.fetchone():
            raise HTTPException(401, "Invalid email or password")
        await start_session(conn, row[1], response)
    return {"signed_in": True}


@router.get("/session")
async def session(request: Request, response: Response):
    enabled(request)
    _, email, username = await account_for_session(request)
    response.headers["Cache-Control"] = "no-store"
    return {"signed_in": True, "email": email, "username": username}


@router.post("/password")
async def change_password(data: PasswordChange, request: Request, response: Response):
    enabled(request)
    workspace = await workspace_for_session(request)
    if data.current_password == data.new_password:
        raise HTTPException(422, "Choose a different new password")
    async with database() as conn:
        result = await conn.execute(
            "SELECT password_hash FROM traceforge_accounts WHERE workspace_id = %s", (workspace,),
        )
        row = await result.fetchone()
    if not row:
        raise HTTPException(401, "Sign in to your workspace")
    salt = bytes.fromhex(row[0].split(":", 1)[0])
    current_hash = await hash_password(data.current_password, salt)
    if not hmac.compare_digest(current_hash, row[0]):
        raise HTTPException(403, "Current password is incorrect")
    new_hash = await hash_password(data.new_password, secrets.token_bytes(16))
    async with database() as conn:
        updated = await conn.execute(
            "UPDATE traceforge_accounts SET password_hash = %s "
            "WHERE workspace_id = %s AND password_hash = %s AND EXISTS ("
            "SELECT 1 FROM traceforge_sessions WHERE digest = %s AND workspace_id = %s AND expires_at > now())",
            (new_hash, workspace, row[0], session_digest(request.cookies[COOKIE]), workspace),
        )
        if updated.rowcount != 1:
            raise HTTPException(401, "Sign in again before changing your password")
        await conn.execute("DELETE FROM traceforge_sessions WHERE workspace_id = %s", (workspace,))
        await start_session(conn, workspace, response)
    return {"updated": True}


@router.post("/logout")
async def logout(request: Request, response: Response):
    enabled(request)
    value = request.cookies.get(COOKIE, "")
    if SESSION.fullmatch(value):
        async with database() as conn:
            await conn.execute("DELETE FROM traceforge_sessions WHERE digest = %s", (session_digest(value),))
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
    return {"signed_in": False}


async def ingestion_version(workspace, rotate=False):
    async with database() as conn:
        sql = ("UPDATE traceforge_accounts SET ingestion_version=ingestion_version+1 "
               "WHERE workspace_id=%s RETURNING ingestion_version" if rotate else
               "SELECT ingestion_version FROM traceforge_accounts WHERE workspace_id=%s")
        row = await (await conn.execute(sql, (workspace,))).fetchone()
        if not row:
            raise HTTPException(401, "Invalid ingestion key")
        return row[0]


def workspace_key(workspace, secret, version=0):
    suffix = f":{version}" if version else ""
    signature = hmac.new(secret.encode(), f"traceforge:ingestion:{workspace}{suffix}".encode(), "sha256").hexdigest()
    return f"tf_{workspace}.{signature}"


async def workspace_for_ingestion(key, secret):
    workspace = key.removeprefix("tf_").split(".", 1)[0]
    if not WORKSPACE.fullmatch(workspace):
        raise HTTPException(401, "Invalid ingestion key")
    version = await ingestion_version(workspace)
    if not hmac.compare_digest(key.encode(), workspace_key(workspace, secret, version).encode()):
        raise HTTPException(401, "Invalid ingestion key")
    return workspace
