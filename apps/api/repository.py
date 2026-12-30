"""Read-only adapter. Operators bind one repository and App installation token per workspace."""
import asyncio
import base64
import binascii
from collections import OrderedDict
from datetime import datetime, timezone
import hmac
import json
import impact
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

import httpx
from fastapi import HTTPException

from repair import propose

SHA = re.compile("[a-f0-9]{40}")
PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}\.(?:py|[cm]?[jt]sx?)")
REPO = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")
DELIVERY_ID = re.compile(r"[A-Za-z0-9_.-]{8,128}")
PROPOSE_JS = Path(__file__).resolve().parent.parent.parent / "scripts" / "propose_fetch.cjs"
capacity = asyncio.Semaphore(2)
_REPLAY_CACHE: OrderedDict[str, float] = OrderedDict()
MAX_REPLAY_ENTRIES = 2048
REPLAY_TTL_SECONDS = 86400


def binding(workspace, require_contents_read: bool = False):
    try:
        settings = json.loads(os.getenv("TRACEFORGE_GITHUB_INSTALLATIONS", "{}"))[workspace]
        repo = settings["repository"]
        token = settings["installation_token"]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(404, "Repository is not connected") from None
    if not (REPO.fullmatch(repo) and re.fullmatch(r"[A-Za-z0-9_.-]{20,512}", token)):
        raise HTTPException(404, "Repository is not connected")
    expires_at = settings.get("expires_at")
    if expires_at:
        try:
            exp = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) >= exp:
                raise HTTPException(401, "GitHub installation token expired")
        except ValueError:
            raise HTTPException(401, "Invalid GitHub installation token expiry") from None
    perms = settings.get("permissions")
    if require_contents_read and isinstance(perms, dict):
        if perms.get("contents") not in ("read", "write"):
            raise HTTPException(403, "GitHub installation lacks repository contents read permission")
    return repo, token


def map_stack_frame(raw_path: str, known_paths: set[str] | list[str] | None = None) -> str | None:
    if not raw_path or len(raw_path) > 512 or "?" in raw_path or "#" in raw_path or "\0" in raw_path:
        return None
    normalized = raw_path.strip().replace("\\", "/")
    if normalized.startswith(("http://", "https://")):
        return None
    if normalized.startswith("file://"):
        normalized = normalized[7:]
    for prefix in ("/app/", "/workspace/", "/srv/app/", "/var/task/", "/code/", "./"):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix):]
            break
    normalized = normalized.lstrip("/")
    if not normalized or any(part in ("", ".", "..") or part.startswith(".") for part in normalized.split("/")):
        return None
    if known_paths:
        known = {p.lstrip("./") for p in known_paths}
        if normalized in known:
            return normalized
        parts = normalized.split("/")
        for idx in range(1, len(parts)):
            suffix = "/".join(parts[idx:])
            if suffix in known and PATH.fullmatch(suffix):
                return suffix
    return normalized if PATH.fullmatch(normalized) else None


async def read(client, repo, token, suffix, params=None):
    async with client.stream("GET", "https://api.github.com/repos/" + repo + "/" + suffix,
                             params=params, headers={"Authorization": "Bearer " + token,
                             "Accept": "application/vnd.github+json", "Accept-Encoding": "identity"},
                             follow_redirects=False, timeout=5) as response:
        if response.status_code == 401:
            raise HTTPException(401, "GitHub installation credentials rejected or expired")
        if response.status_code in (403, 429):
            remaining = response.headers.get("x-ratelimit-remaining")
            if response.status_code == 429 or remaining == "0":
                retry_after = response.headers.get("retry-after", "")
                headers = {"Retry-After": retry_after} if retry_after.isdigit() else None
                raise HTTPException(429, "GitHub API rate limit exceeded", headers=headers)
            raise HTTPException(403, "GitHub installation lacks repository access")
        if response.status_code == 404:
            raise HTTPException(404, "Requested commit or source file was not found")
        if response.status_code != 200:
            raise HTTPException(503, "Check installation access and commit")
        body = bytearray()
        async for chunk in response.aiter_bytes(16384):
            if len(body) + len(chunk) > 384000:
                raise HTTPException(413, "GitHub response too large")
            body.extend(chunk)
        return json.loads(body)


def propose_for_path(source, path, line, seconds):
    if path.endswith(".py"):
        return propose(source, path, line, seconds)
    node = shutil.which("node")
    if node and PROPOSE_JS.is_file():
        res = subprocess.run(
            [node, "--max-old-space-size=96", str(PROPOSE_JS), "--stdin", path, str(line), str(seconds * 1000)],
            input=source, text=True, capture_output=True, timeout=5,
            env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
        )
        if res.returncode == 0 and res.stdout.strip():
            return json.loads(res.stdout)
    return None


async def review(client, workspace, commit, path, line, seconds):
    repo, token = binding(workspace, require_contents_read=True)
    if not SHA.fullmatch(commit) or not PATH.fullmatch(path) or any(
            part in ("", ".", "..") or part.startswith(".") for part in path.split("/")):
        raise HTTPException(422, "Supply full commit and relative Python or JS/TS path")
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
                candidate = await asyncio.to_thread(propose_for_path, source, path, line, seconds) if source.endswith("\n") else None
                first = max(1, line - 3)
                flow = None
                if path.endswith(".py"):
                    flow = await asyncio.to_thread(impact.describe, source, line)
                elif shutil.which("node") and PROPOSE_JS.is_file():
                    result = await asyncio.to_thread(subprocess.run,
                        ["node", "--max-old-space-size=96", str(PROPOSE_JS), "--flow", path, str(line)],
                        input=source, text=True, capture_output=True, timeout=4,
                        env={"LANG":"C.UTF-8", "PATH":"/usr/bin:/bin"})
                    if result.returncode == 0:
                        flow = json.loads(result.stdout)
                return dict(repository=repo, commit=commit, path=path, first=first, flow=flow,
                            excerpt=lines[first-1:line+3], candidate=candidate)
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError, SyntaxError,
                RecursionError, OverflowError, binascii.Error, AttributeError, subprocess.SubprocessError):
            raise HTTPException(422, "Source unavailable or unsupported") from None


async def compare_commits(client, workspace, base, head, *, frame=None, line=None):
    repo, token = binding(workspace, require_contents_read=True)
    if not SHA.fullmatch(base) or not SHA.fullmatch(head):
        raise HTTPException(422, "Supply full 40-character base and head commit SHAs")
    if capacity.locked():
        raise HTTPException(429, "Source review busy")
    async with capacity:
        try:
            async with asyncio.timeout(8):
                payload = await read(client, repo, token, f"compare/{base}...{head}")
                files = []
                for entry in (payload.get("files") or [])[:50]:
                    filename = entry.get("filename", "")
                    if not isinstance(filename, str) or any(part in ("", ".", "..") or part.startswith(".") for part in filename.split("/")):
                        continue
                    files.append({
                        "filename": filename,
                        "status": str(entry.get("status") or "modified"),
                        "additions": int(entry.get("additions") or 0),
                        "deletions": int(entry.get("deletions") or 0),
                        "patch": str(entry.get("patch") or "")[:4096],
                    })
                for item in files:
                    item.update(impact.changes(item["filename"], item["patch"], frame, line))
                files.sort(key=lambda item:-item["review_priority"])
                return {
                    "repository": repo,
                    "base": base,
                    "head": head,
                    "status": str(payload.get("status") or "unknown"),
                    "ahead_by": int(payload.get("ahead_by") or 0),
                    "behind_by": int(payload.get("behind_by") or 0),
                    "files": files,
                }
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError):
            raise HTTPException(422, "Commit comparison unavailable") from None


def check_replay(delivery_id: str | None) -> None:
    if not delivery_id:
        return
    if not DELIVERY_ID.fullmatch(delivery_id):
        raise HTTPException(400, "Invalid webhook delivery ID")
    now = time.monotonic()
    cutoff = now - REPLAY_TTL_SECONDS
    while _REPLAY_CACHE:
        oldest_key, oldest_ts = next(iter(_REPLAY_CACHE.items()))
        if oldest_ts < cutoff or len(_REPLAY_CACHE) >= MAX_REPLAY_ENTRIES:
            _REPLAY_CACHE.popitem(last=False)
        else:
            break
    if delivery_id in _REPLAY_CACHE:
        raise HTTPException(409, "Duplicate webhook delivery")
    _REPLAY_CACHE[delivery_id] = now


def deployment(payload, signature, delivery_id: str | None = None):
    secret = os.environ.get("TRACEFORGE_GITHUB_WEBHOOK_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(404, "Deployment tracking disabled")
    expected = "sha256=" + hmac.new(secret.encode(), payload, "sha256").hexdigest()
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise HTTPException(401, "Invalid delivery signature")
    check_replay(delivery_id)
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
