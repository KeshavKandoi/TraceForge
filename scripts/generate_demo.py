"""Generate public synthetic traces and offline Intelligence output."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/api"))
from intelligence import FEATURES, analyze_graph, baseline, evaluate_window, fit, incident_groups, vector

GATEWAY, IDENTITY, STORE, WORKER = "checkout-gateway", "identity-service", "customer-store", "notification-worker"
SCENARIOS = ("Sign-in request", "Read customer profile", "Send welcome notification")
ROUTES = ("/auth/login", "/customers/{id}", None)


def make_trace(number, scenario, start, duration, fault=None):
    trace_id = f"{number:032x}"
    root_service = WORKER if scenario == 2 else GATEWAY
    spans = []

    def add(service, operation, kind, offset, length, parent="", failed=False, **context):
        sid = f"{number * 16 + len(spans) + 1:016x}"
        spans.append(dict(span_id=sid, parent_id=parent, service=service, operation=operation, kind=kind,
                          start_ns=str((start + offset) * 10**6), end_ns=str((start + offset + length) * 10**6),
                          duration_ms=length, failed=failed, **context))
        return sid

    failed = fault == "provider"
    route = ROUTES[scenario]
    root = add(root_service, SCENARIOS[scenario], "Internal" if scenario == 2 else "Server", 0, duration,
               failed=failed, route=route, http_method=None if scenario == 2 else "POST" if scenario == 0 else "GET",
               http_status=None if scenario == 2 else 502 if failed else 200, operation_category="Background job" if scenario == 2 else "Incoming HTTP",
               operation_source="explicit" if scenario == 2 else "automatic")
    if scenario == 2:
        add(WORKER, "Send notification · mail.example", "Client", 8, duration - 18, root, failed,
            destination="mail.example", http_method="POST", http_status=503 if failed else 202,
            operation_category="Outgoing HTTP", attributes={"server.address": "mail.example"})
    else:
        service = add(IDENTITY, "Resolve customer session", "Server", 4, duration - 10, root, failed)
        store_duration = 42 if failed else duration - 22
        store = add(STORE, "Load customer record", "Server", 10, store_duration, service)
        add(STORE, "SELECT · postgresql", "Client", 14, store_duration - 12, store,
            operation_category="Database", attributes={"db.system.name": "postgresql", "db.operation.name": "SELECT"})
        if failed:
            add(IDENTITY, "Refresh session · auth.example", "Client", 58, duration - 70, service, True,
                destination="auth.example", http_method="POST", http_status=503,
                operation_category="Outgoing HTTP", attributes={"server.address": "auth.example"})
    feature = dict(trace_id=trace_id, start_ms=start, service=root_service, operation=SCENARIOS[scenario],
                   duration_ms=duration, spans=len(spans), services=len({s["service"] for s in spans}),
                   errors=sum(span["failed"] for span in spans),
                   database_ms=max((span["duration_ms"] for span in spans if span.get("operation_category") == "Database"), default=0),
                   external_ms=max((span["duration_ms"] for span in spans if span.get("destination")), default=0))
    return {"trace_id": trace_id, "spans": spans, "truncated": False}, feature


def generate():
    history = [make_trace(i + 100, i % 3, -3_600_000 - i * 28_000, 140 + i % 36 if i % 24 == 0 else 65 + (i * 17) % 27)[1]
               for i in range(180)]
    scenarios = [(0, 79, None), (1, 992, "database"), (2, 402, "provider"),
                 (0, 75, None), (1, 1120, "database"), (2, 455, "provider"),
                 (0, 85, None), (1, 74, None), (2, 81, None), (0, 77, None),
                 (1, 88, None), (2, 84, None), (1, 340, "provider")]
    traces, current = zip(*(make_trace(i + 1, scenario, -(i + 1) * 55_000, duration, fault)
                            for i, (scenario, duration, fault) in enumerate(scenarios)))
    model = fit(history)
    findings, _, _ = evaluate_window(history, current, model)
    incidents = []
    for number, (_, rows) in enumerate(incident_groups(item for item in findings if item["actionable"]), 1):
        events = sorted(rows, key=lambda item: item["start_ms"])
        incidents.append(dict(id=f"{number:024x}", operation=rows[0]["operation"], service=rows[0]["service"],
                              severity="high" if rows[0]["errors"] else "warning", state="open",
                              pattern="Recorded dependency failure" if rows[0]["errors"] else "Comparable latency regression",
                              first_ms=events[0]["start_ms"], last_ms=events[-1]["start_ms"],
                              retained_trace_count=len(rows), traces=[r["trace_id"] for r in events],
                              timeline=[{key: r[key] for key in ("trace_id", "start_ms", "duration_ms", "errors")} for r in events]))
    investigations = {}
    scores = model.decision_function([vector(row) for row in current])
    findings_by_id = {item["trace_id"]: item for item in findings}
    for trace, row, score in zip(traces, current, scores):
        trace_id = row["trace_id"]
        existing = baseline([sample["duration_ms"] for sample in history if sample["operation"] == row["operation"]])
        graph = analyze_graph([{**span, "start_ns": str(1_800_000_000 * 10**9 + int(span["start_ns"])),
                                "end_ns": str(1_800_000_000 * 10**9 + int(span["end_ns"])),
                                "database_span": span.get("operation_category") == "Database",
                                "http_status_class": (span.get("http_status") or 0) // 100}
                               for span in trace["spans"]], historical=existing)
        actionable = findings_by_id.get(trace_id, {}).get("actionable", False)
        candidates = graph["candidate_ranking"]
        investigations[trace_id] = dict(trace_id=trace_id, anomaly_score=float(score), significant_issue=actionable,
                                        model={"state": "ready"}, baseline=existing, graph=graph,
                                        related_incidents=[i for i in incidents if trace_id in i["traces"]],
                                        report=[{"title": "Summary", "text": f'{row["spans"]} recorded spans and {row["duration_ms"]} ms of elapsed time.'},
                                                {"title": "Primary suspected contributor", "text":
                                                 f'{candidates[0]["service"]} · {candidates[0]["operation"]}' if actionable and candidates else "No operational finding in this fixture."}])
    assert any(item["anomaly_score"] < 0 for item in findings), "Demo must include a model-flagged trace"
    assert len(incidents) >= 2, "Demo must include both incident scenarios"
    return dict(traces=traces, findings=findings, incidents=incidents, investigations=investigations,
                history_size=len(history), features=FEATURES)


if __name__ == "__main__":
    data = generate()
    (ROOT / "apps/web/app/demo/fixtures.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
