"""Small synthetic counterexamples, not a held-out or production accuracy estimate."""
import json
import statistics
import time
from apps.api.evidence import rank_v1 as rank
from apps.api.intelligence import analyze_graph


def step(key, parent="", error="", failed=True, start=0, end=100):
    return dict(span_id=key, service=key, operation="call", parent_id=parent,
                start_ns=str(start*1000000), end_ns=str(end*1000000), failed=failed,
                event_attributes=[{"exception.type": error}] if error else [])


cases = [
    ("cascade", "db", [step("api"), step("gateway", "api", end=90), step("db", "gateway", "PoolTimeout", end=65)]),
    ("misleading handled exception", "api", [step("api"), step("worker", "api", "TimeoutError", False, 4, 33)]),
    ("concurrent sibling", "db", [step("api"), step("cache", "api", failed=False, end=90), step("db", "api", "OperationalError", end=35)]),
    ("handled only", None, [step("api", failed=False), step("worker", "api", "ValueError", False, 5, 50)]),
    ("no observations", None, [step("api", failed=False)]),
    ("late child", "api", [step("api", error="TimeoutError"), step("worker", "api", start=11, end=200)]),
    ("caller wrap", "worker", [step("api", error="RuntimeError"), step("worker", "api", "ZeroDivisionError", end=85)]),
]
for name, algorithm in [("existing", lambda rows: analyze_graph(rows)["candidate_ranking"]), ("trace-local", rank)]:
    findings = []
    times = []
    for case, expected, spans in cases:
        for _ in range(50):
            start = time.perf_counter_ns()
            result = algorithm(spans)
            times.append(time.perf_counter_ns() - start)
        ids = [row["span_id"] for row in result]
        findings.append(dict(case=case, expected=expected, observed=ids,
                             rank=ids.index(expected)+1 if expected in ids else None))
    positives = [item["rank"] for item in findings if item["expected"]]
    negatives = [item for item in findings if not item["expected"]]
    print(json.dumps(dict(algorithm=name, findings=findings, timings_ns=times,
        top1=positives.count(1)/len(positives), top3=sum(0 < (i or 10) <= 3 for i in positives)/len(positives),
        mrr=statistics.mean(1/i if i else 0 for i in positives),
        abstained=sum(not item["observed"] for item in negatives), negative_cases=len(negatives))))
