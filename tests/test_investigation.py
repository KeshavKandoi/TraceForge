from intelligence import analyze_graph
from investigation import causal, changes, monitor


def node(sid, parent="", failed=True, start=0, end=30):
    return dict(span_id=sid, parent_id=parent, start_ns=str(start*1000000),
                end_ns=str(end*1000000), service=sid, operation="read", failed=failed)


def test_temporal_paths_and_conflicting_telemetry():
    rows = [node("api"), node("db","api",True,1,29), node("worker","api",False)]
    graph = analyze_graph(rows)
    samples = [dict(Service="db", Signal="log", Severity=17, Span="db"),
               dict(Service="db", Signal="gauge", minute="1970-01-01 00:00:00"),
               dict(Service="worker", Signal="log", Span="db", Severity=20)]
    result = causal(rows, graph, samples)
    assert result["primary"]["path"] == ["db","api"]
    assert len(result["primary"]["support"]) == 4
    assert len(result["dependencies"]) == 2
    for case in ([node("api",failed=False),node("db","api")],
                 [node("api"),node("db","api",True,10,50)],
                 [node("api"),node("db","api"),node("other","api")], [node("api",failed=False)]):
        assert causal(case,analyze_graph(case))["primary"] is None


def test_sustained_change_and_budget():
    assert changes([20]*10,[20,200,20,20])["state"] == "stable"
    assert changes([20]*10,[80]*10)["state"] == "shift"
    assert changes([],[])["state"] == "insufficient_history"
    rows=[dict(trace_id=str(i),service="api",start_ms=i*60000,duration_ms=60,errors=i<2) for i in range(21)]
    assert monitor([],rows,lambda r:r["errors"],1200000,60)[0]["recovered_in_sample"]
    rows[-1]["errors"]=True
    assert monitor([],rows,lambda r:r["errors"],1200000,60)[0]["burn_alert"]


def test_temporal_overlay_is_tenant_agnostic_after_filtering():
    chain=[node("api"), node("db","api")]
    decision=causal(chain,analyze_graph(chain))
    assert decision["primary"]["path"]==["db","api"]
    assert decision["dependencies"][0]["calls"]==1


def test_clean_request_handled_error_and_ambiguous_shortlist():
    clean=[node("a",failed=False),node("b","a",failed=False)]
    assert not analyze_graph(clean)["candidate_ranking"]
    clean[1]["failed"]=True
    assert not analyze_graph(clean)["candidate_ranking"]
    rows=[node("entry"),node("alpha","entry"),node("beta","entry")]
    temporal=causal(rows, analyze_graph(rows))
    assert temporal["primary"] is None
    assert {item["service"] for item in temporal["ranked"]} == {"alpha","beta"}


def test_retry_is_not_promoted_when_later_call_succeeds():
    first = node("attempt", "entry", True, 1, 8)
    second = dict(node("retry", "entry", False, 9, 15), service=first["service"])
    rows = [node("entry"), first, second]
    report = causal(rows, analyze_graph(rows))
    assert report["primary"] is None
    assert any("retry" in msg for msg in report["alternatives"][0]["contradictions"])
    rows.append(node("db", "entry", True, 16, 22))
    assert causal(rows, analyze_graph(rows))["primary"]["service"] == "db"


def test_partial_recording_never_names_a_primary():
    rows = [node("entry"), node("cache", "entry")]
    assert causal(rows, analyze_graph(rows, True))["primary"] is None
    rows.append(node("lost", "unrecorded"))
    assert causal(rows, analyze_graph(rows))["primary"] is None
