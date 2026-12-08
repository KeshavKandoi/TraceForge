import asyncio
import os

import pytest

from intelligence import MIN_SAMPLES, analyze_graph, baseline, evaluate_window, fit, incident_groups, safe_label
from intelligence_api import persist


def span(sid, parent, start, end, failed=False):
    return dict(span_id=sid, parent_id=parent, start_ns=str(start * 1000000), end_ns=str(end * 1000000),
                failed=failed, service=sid, operation="HTTP GET")


def feature(index, duration=20, errors=0):
    return dict(trace_id=f"{index:032x}", start_ms=index * 1000, service="api", operation="GET",
                duration_ms=duration, spans=3, services=2, errors=errors, database_ms=duration / 2, external_ms=0)


def test_compatible_siblings_and_error_propagation():
    result = analyze_graph([
        span("api", "", 0, 100, True), span("db", "api", 5, 58, True),
        span("cache", "api", 10, 38), span("worker", "api", 62, 94),
    ])
    assert result["duration_ms"] == 100
    assert result["exclusive_ms"]["api"] == 15
    assert result["critical_span_ids"] == ["api", "db", "worker"]
    assert result["parallel_parent_count"] == 1
    assert result["candidate_ranking"][0]["failure_chain"] == ["db", "api"]


def test_missing_skew_cycles_and_large_graph():
    rows = [span("root", "child", 0, 100), span("child", "root", 0, 110), span("orphan", "missing", 0, 12)]
    result = analyze_graph(rows, truncated=True)
    assert result["cycle_count"] == result["orphan_count"] == 1
    assert any("Partial" in item for item in result["limitations"])
    deep = analyze_graph([span(str(i), str(i-1) if i else "", 0, 1000-i) for i in range(1000)])
    assert len(deep["critical_span_ids"]) == 1000


def test_robust_history_cold_start_and_reproducible_model():
    history = [feature(i, 18 + i % 5) for i in range(120)]
    assert fit(history[:MIN_SAMPLES-1]) is None
    assert baseline([])["p95"] is None
    assert baseline([20]*100+[900])["p95"] == 20
    current = [feature(1000, 350, 1), feature(1001, 20)]
    first, _, _ = evaluate_window(history, current, fit(history))
    second, _, _ = evaluate_window(history, current, fit(history))
    assert first == second
    assert first[0]["trace_id"] == current[0]["trace_id"]
    assert first[0]["anomaly_score"] is not None
    assert first[0]["method"] in {"historical_threshold", "isolation_forest"}


def test_dbscan_noise_and_label_redaction():
    rows = [feature(10, 300, 1), feature(11, 320, 1), feature(10000, 300, 1), feature(12, 20)]
    groups = list(incident_groups(rows))
    assert len(groups) == 1 and len(groups[0][1]) == 2
    assert safe_label("GET https://example.invalid/?key=secret", 256) == "Redacted"
    assert safe_label("GET /orders/123456789", 256) == "GET /orders/[id]"


@pytest.mark.skipif(os.getenv("TRACEFORGE_TEST_CLICKHOUSE") != "1", reason="Disposable database tests are opt-in")
def test_incident_reconciliation_and_workspace_isolation(disposable_postgres, monkeypatch):
    asyncio.run(check_incident_reconciliation(disposable_postgres, monkeypatch))


async def check_incident_reconciliation(disposable_postgres, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", disposable_postgres)
    events = [feature(10, 300, 1), feature(11, 320, 1)]
    group = list(incident_groups(events))
    first = await persist("workspace-a", group)
    second = await persist("workspace-a", group)
    assert first[0]["id"] == second[0]["id"]
    assert second[0]["retained_trace_count"] == 2
    assert await persist("workspace-b", []) == []


def test_regressions_require_three_consecutive_buckets():
    history = [feature(i, 20) for i in range(100)]
    events = [{**feature(1000+index, 80, 1), "start_ms": (30+bucket)*300000+index}
              for bucket in range(3) for index in range(bucket*5, bucket*5+5)]
    assert not evaluate_window(history, events[:5], None)[1]
    regressions = evaluate_window(history, events, None)[1]
    assert {signal["metric"] for signal in regressions} == {"duration_ms", "database_ms", "error_rate"}


def test_sustained_latency_needs_three_consecutive_elevated_buckets():
    history = [feature(i) for i in range(60)]

    def window(elevated):
        return [
            feature(bucket * 300 + offset, 90 if bucket in elevated else 20)
            for bucket in range(10, 14)
            for offset in range(3)
        ]

    for elevated in ({10}, {10, 11, 13}):
        findings, regressions, _ = evaluate_window(history, window(elevated), None)
        assert findings and not regressions
    _, regressions, profiles = evaluate_window(history, window({10, 11, 12}), None)
    assert profiles[("api", "GET")]["samples"] == 60
    assert next(item for item in regressions if item["metric"] == "duration_ms") == {
        "service": "api", "operation": "GET", "metric": "duration_ms",
        "historical_reference": 20, "elevated_buckets": 3,
    }


@pytest.mark.parametrize(("rows", "origins"), [
    ([span("gateway", "", 0, 300, True), span("payment", "gateway", 5, 290, True),
      span("database", "payment", 10, 280, True)], {"database"}),
    ([span("gateway", "", 0, 300, True), span("database", "gateway", 5, 290)], {"gateway"}),
    ([span("gateway", "", 0, 300, True), span("database", "gateway", 10, 280, True),
      span("external", "gateway", 12, 290, True)], {"database", "external"}),
    ([span("gateway", "", 0, 300), span("database", "gateway", 10, 280)], set()),
])
def test_controlled_failure_origins_keep_independent_branches(rows, origins):
    result = analyze_graph(rows)
    assert set(result["origins"]) == origins
    if origins:
        ranked = [item["span_id"] for item in result["candidate_ranking"]]
        assert ranked[0] in origins
        assert origins <= set(ranked[:3])


def test_operation_identity_survives_label_changes_and_excludes_ambiguous_history():
    from intelligence_api import identified

    def typed(row, label, route):
        return {**row, **identified({
            "operation_context": [label, ["http.server", "GET", route, "", ""], "HTTP GET"],
        })}

    history = [
        *[typed(feature(i, 20), "Health check", "/health") for i in range(50)],
        *[typed(feature(i + 50, 200), "Old memory label", "/memory") for i in range(50)],
        *[typed(feature(i + 100, 1000), "HTTP GET", "") for i in range(50)],
    ]
    slow_health = typed(feature(1000, 100), "Readiness endpoint", "/health")
    normal_memory = typed(feature(1001, 230), "List memories", "/memory")
    unknown = typed(feature(1002, 900), "Read endpoint", "")
    findings, _, profiles = evaluate_window(history, [slow_health, normal_memory, unknown], None)
    assert [item["operation"] for item in findings] == ["Readiness endpoint"]
    assert findings[0]["baseline"]["p95"] == 20
    assert sorted(profile["samples"] for profile in profiles.values()) == [50, 50]
    assert unknown["operation"] == "HTTP GET"
    assert unknown["operation_identity"] is None
    assert list(incident_groups([unknown, {**unknown, "trace_id": "other"}])) == []


def test_clickhouse_rollup_and_graph_use_shared_operation_context(disposable_clickhouse):
    import time

    import httpx
    import setup_clickhouse as setup
    from intelligence_api import FEATURE_QUERY, GRAPH_SPAN_QUERY, identified
    from queries import REMOTE_DEPENDENCIES_QUERY

    admin, url, password, _, _ = disposable_clickhouse
    setup.apply_migrations(admin, setup.discover(setup.MIGRATIONS))
    start = int(time.time() * 1000) - 60_000
    admin.execute(f"""
        INSERT INTO traceforge.otel_traces_lite
        (Timestamp, TraceId, SpanId, ParentSpanId, SpanName, SpanKind,
         ServiceName, ResourceAttributes, SpanAttributes, Duration, StatusCode)
        SELECT fromUnixTimestamp64Milli({start} + number),
            if(number = 1, repeat('b',32), repeat('a',32)), toString(number),
            if(number = 2, '0', ''), 'HTTP GET', if(number = 2, 'Client', 'Server'),
            'fixture', map('traceforge.workspace_id', 'workspace-a'),
            multiIf(number = 0, map('http.route','/health'),
                    number = 1, map('http.route','/memory'),
                    map('server.address','api.github.com','http.route','/user/repos')),
            1000000, 'Ok'
        FROM numbers(3)
    """, "Insert operation evidence")

    def run(sql, **params):
        sql = sql.replace('otel_traces', 'otel_traces_lite_read').replace(
            "ResourceAttributes['traceforge.workspace_id']", "WorkspaceId",
        )
        with httpx.Client(auth=("provisioner", password)) as client:
            response = client.post(url, params={"database": "traceforge", "readonly": 1,
                                   **{f"param_{key}": value for key, value in params.items()}},
                                   content=sql + " FORMAT JSON")
        assert response.is_success, response.text
        return response.json()["data"]

    rows = run(FEATURE_QUERY, workspace="workspace-a", start=start - 1, end=start + 1000, limit=10)
    assert [identified(row)["operation"] for row in rows] == ["Read endpoint · /memory", "Health check"]
    assert [identified(row)["operation_identity"][2] for row in rows] == ["/memory", "/health"]
    graph = run(GRAPH_SPAN_QUERY, workspace="workspace-a", trace_id="a" * 32)
    assert [identified(row)["operation"] for row in graph] == ["Health check", "GitHub · Fetch repositories"]
    assert run(GRAPH_SPAN_QUERY, workspace="workspace-b", trace_id="a" * 32) == []
    remote = run(REMOTE_DEPENDENCIES_QUERY, workspace="workspace-a", minutes=5)
    assert len(remote) == 1
    assert remote[0]["destination"] == "api.github.com" and remote[0]["dependency_kind"] == "http"
    assert remote[0]["p95_ms"] is None and remote[0]["trace_id"] == "a" * 32
    assert run(REMOTE_DEPENDENCIES_QUERY, workspace="workspace-b", minutes=5) == []


def test_statistical_novelty_and_expected_rejection_are_not_operational_failures():
    from types import SimpleNamespace
    from intelligence import operational_failure

    requests = [
        {**feature(4, 1), "operation_class": "health", "http_status": 200},
        {**feature(5, 1), "operation_class": "preflight", "http_status": 204},
        {**feature(6, 1, 1), "operation_class": "sign_in", "http_status": 401, "root_error": True},
        {**feature(7, 1, 2), "operation_class": "sign_in", "http_status": 401, "root_error": True},
        {**feature(8, 1), "operation_class": "health", "http_status": 503},
    ]
    findings, _, _ = evaluate_window([], requests, SimpleNamespace(decision_function=lambda _: [-1] * 5))
    assert [row["actionable"] for row in findings] == [False, False, False, True, True]
    assert all(operational_failure(row) == row["actionable"] for row in findings)
    history = [{**feature(i, 3), "operation": "Health check"} for i in range(50)]
    slow = {**requests[0], "trace_id": "slow-health", "operation": "Health check", "duration_ms": 500}
    slow_findings, _, _ = evaluate_window(history, [slow], None)
    assert slow_findings[0]["actionable"] and slow_findings[0]["method"] == "historical_threshold"
