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
