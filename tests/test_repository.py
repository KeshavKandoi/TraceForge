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
