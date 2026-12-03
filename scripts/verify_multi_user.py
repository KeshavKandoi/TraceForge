"""Exercise an HTTPS multi-user API using a disposable PostgreSQL database and live Collector."""

import secrets
import time
from urllib.request import HTTPCookieProcessor, Request, build_opener
from urllib.error import HTTPError
import json

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest


def request(client, origin, path, expected=200, *, data=None, headers=None):
    try:
        with client.open(Request(origin + path, data=data, headers=headers or {}), timeout=15) as response:
            assert response.status == expected, (path, response.status)
            return response.read()
    except HTTPError as error:
        assert error.code == expected, (path, error.code, expected)
        return error.read()


def signup(client, origin, prefix):
    credentials = {"email": f"{prefix}@traceforge.test", "password": secrets.token_urlsafe(24)}
    request(client, origin, "/api/auth/signup", 201, data=json.dumps(credentials).encode(), headers={
        "Content-Type": "application/json", "Origin": origin,
    })
    request(client, origin, "/api/auth/session", 401)
    request(client, origin, "/api/auth/login", data=json.dumps(credentials).encode(), headers={
        "Content-Type": "application/json", "Origin": origin,
    })
    assert json.loads(request(client, origin, "/api/auth/session"))["signed_in"]
    return credentials, json.loads(request(client, origin, "/api/integrations/ingestion-key"))["key"]


def submit(client, gateway, key, trace_id, prefix, forged_workspace):
    batch = ExportTraceServiceRequest()
    parent_id = bytes.fromhex("1234567812345678")
    timestamp = time.time_ns()
    for suffix, span_id, parent in (("api", parent_id, b""), ("worker", secrets.token_bytes(8), parent_id)):
        item = batch.resource_spans.add()
        item.resource.attributes.add(key="service.name").value.string_value = f"{prefix}-{suffix}"
        item.resource.attributes.add(key="traceforge.workspace_id").value.string_value = forged_workspace
        span = item.scope_spans.add().spans.add()
        span.trace_id = bytes.fromhex(trace_id)
        span.span_id = span_id
        span.parent_span_id = parent
        span.name = f"{prefix}-{suffix}"
        span.start_time_unix_nano = timestamp
        span.end_time_unix_nano = timestamp + 10_000_000
    request(client, gateway, "/v1/traces", data=batch.SerializeToString(), headers={
        "Content-Type": "application/x-protobuf", "Authorization": f"Bearer {key}",
    })


def verify_workspace(client, origin, shared_id, other_id, prefix):
    for _ in range(35):
        try:
            spans = json.loads(request(client, origin, f"/api/traces/{shared_id}"))["spans"]
        except AssertionError as error:
            if error.args != ((f"/api/traces/{shared_id}", 404, 200),):
                raise
            time.sleep(1)
            continue
        assert {span["service"] for span in spans} == {f"{prefix}-api", f"{prefix}-worker"}
        break
    else:
        raise AssertionError("Workspace spans did not arrive")
    request(client, origin, f"/api/traces/{other_id}", 404)
    items = json.loads(request(client, origin, "/api/traces?minutes=15"))["items"]
    assert all(all(service.startswith(prefix) for service in item["services"]) for item in items)
    graph = json.loads(request(client, origin, "/api/services/graph?minutes=15"))
    assert {node["service"] for node in graph["nodes"]} == {f"{prefix}-api", f"{prefix}-worker"}
    assert {(edge["source"], edge["target"]) for edge in graph["edges"]} == {
        (f"{prefix}-api", f"{prefix}-worker"),
    }
    overview = json.loads(request(client, origin, "/api/overview?minutes=15"))
    assert 1 <= int(overview["summary"]["traces"]) <= 2
    assert int(overview["summary"]["services"]) == 2
    assert shared_id in {trace["trace_id"] for trace in overview["recent"]}
    assert all(all(service.startswith(prefix) for service in trace["services"]) for trace in overview["recent"])
    request(client, origin, "/api/metrics", 404)


def main(origin, gateway):
    clients = [build_opener(HTTPCookieProcessor()), build_opener(HTTPCookieProcessor())]
    home = request(clients[0], origin, "/")
    assert b'href="/login"' in home and b'href="/signup"' in home
    assert b"Sign in" in request(clients[0], origin, "/login")
    assert b"Create your account" in request(clients[0], origin, "/signup")
    request(clients[0], origin, "/api/traces", 401)
    prefixes = [f"tenant-{secrets.token_hex(5)}" for _ in clients]
    accounts = [signup(client, origin, prefix) for client, prefix in zip(clients, prefixes)]
    for client in clients:
        for _ in range(2):
            home = request(client, origin, "/")
            assert b"Dashboard" in home and b'href="/login"' not in home
    keys = [account[1] for account in accounts]
    workspace_ids = [key.split(".", 1)[0].removeprefix("tf_") for key in keys]
    assert keys[0] != keys[1]
    shared_id = secrets.token_hex(16)
    private_ids = [secrets.token_hex(16) for _ in clients]
    for index, client in enumerate(clients):
        for trace_id in (shared_id, private_ids[index]):
            submit(client, gateway, keys[index], trace_id, prefixes[index], workspace_ids[1 - index])
    for index, client in enumerate(clients):
        verify_workspace(client, origin, shared_id, private_ids[1 - index], prefixes[index])
        headers = {"Content-Type": "application/json", "Origin": origin}
        request(client, origin, "/api/auth/logout", data=b"{}", headers=headers)
        request(client, origin, "/api/auth/session", 401)
        assert b'href="/login"' in request(client, origin, "/")
        request(client, origin, "/api/auth/login", data=json.dumps(accounts[index][0]).encode(), headers=headers)
        profile = json.loads(request(client, origin, "/api/auth/session"))
        assert profile == {"signed_in": True, "email": accounts[index][0]["email"]}

    credentials = accounts[0][0]
    other_session = build_opener(HTTPCookieProcessor())
    headers = {"Content-Type": "application/json", "Origin": origin}
    request(other_session, origin, "/api/auth/login", data=json.dumps(credentials).encode(), headers=headers)
    assert b"Settings" in request(clients[0], origin, "/workspace/settings")
    new_password = secrets.token_urlsafe(24)
    wrong = {"current_password": "incorrect", "new_password": new_password}
    request(clients[0], origin, "/api/auth/password", 403, data=json.dumps(wrong).encode(), headers=headers)
    change = {"current_password": credentials["password"], "new_password": new_password}
    request(clients[0], origin, "/api/auth/password", data=json.dumps(change).encode(), headers=headers)
    request(clients[0], origin, "/api/auth/session")
    request(other_session, origin, "/api/auth/session", 401)
    request(other_session, origin, "/api/auth/login", 401, data=json.dumps(credentials).encode(), headers=headers)
    credentials["password"] = new_password
    request(other_session, origin, "/api/auth/login", data=json.dumps(credentials).encode(), headers=headers)
    request(clients[1], origin, "/api/auth/session")
    print("Two accounts verified: sign-up, sign-in, sign-out, password rotation, session revocation, and trace isolation")


if __name__ == "__main__":
    import sys
    main(*sys.argv[1:])
