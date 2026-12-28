import base64
import json
import httpx
import pytest
from fastapi.testclient import TestClient
from main import app
from repository import binding
from fastapi import HTTPException


def test_review(monkeypatch):
    monkeypatch.setenv("TRACEFORGE_TOKEN", "a"*48)
    monkeypatch.setenv("TRACEFORGE_GITHUB_INSTALLATIONS", json.dumps({"": {
        "repository":"org/backend", "installation_token":"b"*48}}))
    with pytest.raises(HTTPException):
        binding("different")
    sha = "1"*40
    with TestClient(app) as client:
        calls = []
        async def answer(request):
            calls.append(request.url.path)
            assert request.url.host == "api.github.com"
            assert request.headers["authorization"] == "Bearer "+"b"*48
            if "commits/" in request.url.path:
                return httpx.Response(200, json={"sha": sha})
            assert request.url.params["ref"] == sha
            data = b'import requests\nrequests.get("https://example.invalid")\n'
            return httpx.Response(200, json=dict(type="file", path="client.py", size=len(data),
                                  encoding="base64", content=base64.b64encode(data).decode()))
        monkeypatch.setattr(app.state.client, "_transport", httpx.MockTransport(answer))
        params = dict(commit=sha, path="client.py", line=2, seconds=3)
        url = "/api/v1/source/review"
        assert client.get(url, params=params).status_code == 401
        client.headers.update({"authorization":"Bearer "+"a"*48})
        for path in ("../x.py", "https://host/x.py", "a/.git/x.py", "x.py?ref=a"):
            assert client.get(url, params=dict(params, path=path)).status_code == 422
        assert not calls
        result = client.get(url, params=params)
        assert result.status_code == 200
        assert "timeout=3" in result.json()["candidate"]["diff"]
        assert "b"*48 not in result.text
        assert result.json()["commit"] == sha
        assert len(calls) == 2


def test_signed_deployment(monkeypatch):
    import hmac
    from datetime import datetime, timezone
    from repository import deployment
    secret = "k"*40
    monkeypatch.setenv("TRACEFORGE_GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("TRACEFORGE_GITHUB_INSTALLATIONS", json.dumps({
        "mine": {"repository": "org/api", "installation_id": 1}}))
    event = dict(repository=dict(full_name="org/api"), installation=dict(id=1),
                 deployment=dict(sha="a"*40, environment="test"),
                 deployment_status=dict(state="success", id=14,
                     created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    payload = json.dumps(event).encode()
    signature = "sha256=" + hmac.new(secret.encode(), payload, "sha256").hexdigest()
    assert deployment(payload, signature)[0] == "mine"
    with pytest.raises(HTTPException):
        deployment(payload+b" ", signature)
    monkeypatch.setenv("TRACEFORGE_GITHUB_INSTALLATIONS", "{}")
    assert deployment(payload, signature) is None


def test_github_local_git_and_security_controls(monkeypatch, tmp_path):
    import hmac
    import subprocess
    from datetime import datetime, timedelta, timezone
    from repository import compare_commits, deployment, map_stack_frame, review

    # Create a real local git repository with two commits
    repo_dir = tmp_path / "app-repo"
    (repo_dir / "src").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "dev@example.invalid"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "TraceForge CI"], cwd=repo_dir, check=True)

    target = repo_dir / "src" / "client.py"
    target.write_text("import requests\nrequests.get('https://svc.internal')\n")
    subprocess.run(["git", "add", "src/client.py"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo_dir, check=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_dir, text=True).strip()

    target.write_text("import requests\nrequests.get('https://svc.internal', timeout=5)\n")
    subprocess.run(["git", "add", "src/client.py"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add timeout"], cwd=repo_dir, check=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_dir, text=True).strip()

    # Map stack trace paths to repo-relative files
    assert map_stack_frame("/app/src/client.py", ["src/client.py"]) == "src/client.py"
    assert map_stack_frame("/var/task/pkg/src/client.py", ["src/client.py"]) == "src/client.py"
    assert map_stack_frame("file:///workspace/src/client.py", ["src/client.py"]) == "src/client.py"
    assert map_stack_frame("../etc/passwd") is None
    assert map_stack_frame(".git/config") is None

    monkeypatch.setenv("TRACEFORGE_TOKEN", "t" * 48)
    secret_token = "ghs_" + "x" * 36
    future_exp = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    past_exp = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    monkeypatch.setenv("TRACEFORGE_GITHUB_INSTALLATIONS", json.dumps({
        "": {"repository": "org/private-app", "installation_id": 7, "installation_token": secret_token,
             "expires_at": future_exp, "permissions": {"contents": "read"}, "private": True},
        "no-perms": {"repository": "org/private-app", "installation_id": 8, "installation_token": secret_token,
                     "permissions": {"contents": "none"}},
        "expired": {"repository": "org/private-app", "installation_id": 9, "installation_token": secret_token,
                    "expires_at": past_exp},
    }))

    # Installation permissions & local expiry checks
    with pytest.raises(HTTPException) as exc:
        binding("no-perms", require_contents_read=True)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        binding("expired", require_contents_read=True)
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException) as exc:
        binding("other-workspace")
    assert exc.value.status_code == 404

    with TestClient(app) as client:
        client.headers.update({"authorization": "Bearer " + "t" * 48})

        async def git_backed_github(request):
            path = request.url.path
            if path.startswith("/repos/org/private-app/git/commits/"):
                sha = path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"sha": sha})
            if path.startswith("/repos/org/private-app/contents/"):
                rel = path.split("/contents/", 1)[1]
                ref = request.url.params["ref"]
                blob = subprocess.check_output(["git", "show", f"{ref}:{rel}"], cwd=repo_dir)
                return httpx.Response(200, json={
                    "type": "file", "path": rel, "size": len(blob),
                    "encoding": "base64", "content": base64.b64encode(blob).decode(),
                })
            if "/compare/" in path:
                diff = subprocess.check_output(["git", "diff", base_sha, head_sha], cwd=repo_dir, text=True)
                return httpx.Response(200, json={
                    "status": "ahead", "ahead_by": 1, "behind_by": 0,
                    "files": [{"filename": "src/client.py", "status": "modified", "additions": 1, "deletions": 1, "patch": diff}],
                })
            return httpx.Response(404, json={"message": "Not Found"})

        monkeypatch.setattr(app.state.client, "_transport", httpx.MockTransport(git_backed_github))

        # Exact historical commit retrieval + repair proposal
        res_review = client.get("/api/v1/source/review", params={
            "commit": base_sha, "path": "src/client.py", "line": 2, "seconds": 4,
        })
        assert res_review.status_code == 200
        assert "no-store" in res_review.headers["cache-control"]
        assert secret_token not in res_review.text
        assert "timeout=4" in res_review.json()["candidate"]["diff"]

        # Commit diff retrieval backed by real git diff
        res_diff = client.get("/api/v1/source/diff", params={"base": base_sha, "head": head_sha})
        assert res_diff.status_code == 200
        diff_body = res_diff.json()
        assert diff_body["status"] == "ahead"
        assert diff_body["files"][0]["filename"] == "src/client.py"
        assert "timeout=5" in diff_body["files"][0]["patch"]

        # Upstream 401 expired token & 429 rate-limit handling
        monkeypatch.setattr(
            app.state.client, "_transport",
            httpx.MockTransport(lambda req: httpx.Response(401, json={"message": "Bad credentials"})),
        )
        assert client.get("/api/v1/source/review", params={
            "commit": base_sha, "path": "src/client.py", "line": 2, "seconds": 4,
        }).status_code == 401

        monkeypatch.setattr(
            app.state.client, "_transport",
            httpx.MockTransport(lambda req: httpx.Response(
                403, headers={"x-ratelimit-remaining": "0", "retry-after": "30"}, json={"message": "rate limit"}
            )),
        )
        rl = client.get("/api/v1/source/diff", params={"base": base_sha, "head": head_sha})
        assert rl.status_code == 429
        assert rl.headers["retry-after"] == "30"

    # Webhook signature + replay protection
    secret = "k" * 40
    monkeypatch.setenv("TRACEFORGE_GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("TRACEFORGE_GITHUB_INSTALLATIONS", json.dumps({
        "ws-1": {"repository": "org/private-app", "installation_id": 7},
    }))
    event = dict(
        repository=dict(full_name="org/private-app"), installation=dict(id=7),
        deployment=dict(sha=head_sha, environment="prod"),
        deployment_status=dict(state="success", id=99, created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
    )
    payload = json.dumps(event).encode()
    signature = "sha256=" + hmac.new(secret.encode(), payload, "sha256").hexdigest()
    assert deployment(payload, signature, delivery_id="delivery-unique-1")[0] == "ws-1"
    with pytest.raises(HTTPException) as replay_exc:
        deployment(payload, signature, delivery_id="delivery-unique-1")
    assert replay_exc.value.status_code == 409

