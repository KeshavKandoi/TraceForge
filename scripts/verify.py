"""Run against a running Compose stack with the demo profile enabled."""

import json
import os
import time
import secrets
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def request(url, method="GET", data=None, headers=None):
    with urlopen(Request(url, method=method, data=data, headers=headers or {}), timeout=8) as response:
        content = response.read()
        return json.loads(content) if content else None


def trace_detail(trace_id, token, predicate):
    for _ in range(35):
        try:
            trace = request(f"http://localhost:8000/api/v1/traces/{trace_id}",
                            headers={"Authorization": f"Bearer {token}"})
            if predicate(trace["spans"]):
                return trace
        except HTTPError as error:
            if error.code not in {404, 503}:
                raise
        time.sleep(1)
    raise AssertionError(f"Trace {trace_id} did not arrive with the expected spans")


def has_linked_worker_span(spans):
    api_spans = {span["span_id"] for span in spans if span["service"] == "demo-api"}
    return any(span["service"] == "demo-worker" and span["parent_id"] in api_spans for span in spans)


def main():
    token = os.environ["TRACEFORGE_TOKEN"]
    if request("http://localhost:8000/health")["status"] != "ready":
        raise AssertionError("Trace query endpoint is unavailable")
    fast = request("http://localhost:8001/demo/fast", "POST", b"")
    trace_detail(fast["trace_id"], token, lambda spans: any(s["service"] == "demo-api" for s in spans))

    queued = request("http://localhost:8001/demo/queue", "POST", b"")
    trace_detail(queued["trace_id"], token, has_linked_worker_span)
    zipkin_id = secrets.token_hex(16)
    payload = json.dumps([{"traceId": zipkin_id, "id": secrets.token_hex(8), "name": "zipkin-smoke",
                           "timestamp": time.time_ns() // 1000, "duration": 1000,
                           "localEndpoint": {"serviceName": "zipkin-smoke"}}]).encode()
    request("http://localhost:9411/api/v2/spans", "POST", payload, {"Content-Type": "application/json"})
    trace_detail(zipkin_id, token, lambda spans: any(s["service"] == "zipkin-smoke" for s in spans))
    graph = request("http://localhost:8000/api/v1/services/graph", headers={"Authorization": f"Bearer {token}"})
    if not any(e["source"] == "demo-api" and e["target"] == "demo-worker" for e in graph["edges"]):
        raise AssertionError("The service graph did not reflect the observed worker dependency")
    print("FastAPI, Celery, and Zipkin traces retrieved with cross-service parentage")


if __name__ == "__main__":
    main()
