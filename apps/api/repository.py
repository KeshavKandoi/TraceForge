"""Read-only adapter. Operators bind one repository and App installation token per workspace."""
import asyncio
import base64
import binascii
import json
import os
import re

import httpx
from fastapi import HTTPException

from repair import propose

SHA = re.compile("[a-f0-9]{40}")
PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}\.py")
REPO = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")
capacity = asyncio.Semaphore(2)


def binding(workspace):
    try:
        settings = json.loads(os.getenv("TRACEFORGE_GITHUB_INSTALLATIONS", "{}"))[workspace]
        repo = settings["repository"]
        token = settings["installation_token"]
        if REPO.fullmatch(repo) and re.fullmatch(r"[A-Za-z0-9_.-]{20,512}", token):
            return repo, token
    except (ValueError, KeyError, TypeError):
        pass
    raise HTTPException(404, "Repository is not connected")


async def read(client, repo, token, suffix, params=None):
    async with client.stream("GET", "https://api.github.com/repos/" + repo + "/" + suffix,
                             params=params, headers={"Authorization": "Bearer " + token,
                             "Accept": "application/vnd.github+json", "Accept-Encoding": "identity"},
                             follow_redirects=False, timeout=5) as response:
        if response.status_code != 200:
            raise HTTPException(503, "Check installation access and commit")
        body = bytearray()
        async for chunk in response.aiter_bytes(16384):
            if len(body) + len(chunk) > 384000:
                raise HTTPException(413, "GitHub response too large")
            body.extend(chunk)
        return json.loads(body)


async def review(client, workspace, commit, path, line, seconds):
    repo, token = binding(workspace)
    if not SHA.fullmatch(commit) or not PATH.fullmatch(path) or any(
            part in ("", ".", "..") or part.startswith(".") for part in path.split("/")):
        raise HTTPException(422, "Supply full commit and relative Python path")
    if capacity.locked():
        raise HTTPException(429, "Source review busy")
    async with capacity:
        try:
            async with asyncio.timeout(8):
                # Require an exact commit in the selected repository before reading the file.
                revision = await read(client, repo, token, "git/commits/" + commit)
                if revision["sha"] != commit:
                    raise HTTPException(409, "Commit mismatch")
                file = await read(client, repo, token, "contents/" + path, {"ref": commit})
                if (file["type"] != "file" or file["path"] != path or file["encoding"] != "base64"
                        or file.get("target") or file.get("submodule_git_url") or file["size"] > 64000):
                    raise HTTPException(422, "Unsupported source")
                raw = base64.b64decode(file["content"].replace("\n", ""), validate=True)
                if len(raw) != file["size"] or len(raw) > 64000 or b"\0" in raw:
                    raise HTTPException(422, "Invalid source")
                source = raw.decode()
                lines = source.splitlines()
                if not 1 <= line <= len(lines):
                    raise HTTPException(422, "Line outside file")
                candidate = await asyncio.to_thread(propose, source, path, line, seconds) if source.endswith("\n") else None
                first = max(1, line - 3)
                return dict(repository=repo, commit=commit, path=path, first=first,
                            excerpt=lines[first-1:line+3], candidate=candidate)
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError, SyntaxError,
                RecursionError, OverflowError, binascii.Error, AttributeError):
            raise HTTPException(422, "Source unavailable or unsupported") from None


def deployment(payload, signature):
    import hmac
    secret = os.environ.get("TRACEFORGE_GITHUB_WEBHOOK_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(404, "Deployment tracking disabled")
    expected = "sha256=" + hmac.new(secret.encode(), payload, "sha256").hexdigest()
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise HTTPException(401, "Invalid delivery signature")
    try:
        event = json.loads(payload)
        status = event["deployment_status"]
        repo = event["repository"]["full_name"]
        commit = event["deployment"]["sha"]
        environment = event["deployment"]["environment"]
        created = status["created_at"]
        if (status["state"] != "success" or not SHA.fullmatch(commit) or not REPO.fullmatch(repo)
                or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", environment)
                or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", created)
                or not isinstance(status["id"], int) or not 0 < status["id"] < 2**63):
            return None
        from datetime import datetime, timezone
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(created)).total_seconds()
        if not -60 <= age <= 86400:
            return None
        settings = json.loads(os.environ.get("TRACEFORGE_GITHUB_INSTALLATIONS", "{}"))
        matches = [key for key, value in settings.items()
                   if value["repository"] == repo and value["installation_id"] == event["installation"]["id"]]
        if len(matches) == 1:
            return matches[0], repo, environment, created, status["id"], commit
    except (KeyError, AttributeError, TypeError, ValueError, RecursionError):
        pass
    return None


SCHEMA = """
CREATE TABLE IF NOT EXISTS traceforge_deployments (
    workspace text NOT NULL, repository text NOT NULL, environment text NOT NULL,
    observed timestamptz NOT NULL, event_id bigint NOT NULL, revision text NOT NULL,
    PRIMARY KEY (workspace,repository,environment)
)
"""


async def record(conn, event):
    await conn.execute(SCHEMA)
    result = await conn.execute("""
        INSERT INTO traceforge_deployments AS d
          (workspace,repository,environment,observed,event_id,revision)
        VALUES (%s,%s,%s,%s,%s,%s)
        ON CONFLICT (workspace,repository,environment) DO UPDATE
        SET observed=excluded.observed,event_id=excluded.event_id,revision=excluded.revision
        WHERE (excluded.observed,excluded.event_id) > (d.observed,d.event_id)
        """, event)
    return bool(result.rowcount)
