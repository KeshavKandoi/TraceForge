"""Reproducible, chronological synthetic evaluation of the local Intelligence engine."""
import json
import random
import resource
import sys
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api"))
from intelligence import analyze_graph, evaluate_window, fit, incident_groups, vector  # noqa: E402
from sklearn.metrics import average_precision_score, precision_recall_fscore_support  # noqa: E402


def main():
    rng = random.Random(21)
    start = 1_700_000_000_000
    def feature(index, scenario="normal"):
        duration = max(20, rng.gauss(110, 18))
        db = duration * .35
        external = duration * .2
        errors = 0
        if scenario == "slow_database":
            duration, db = rng.uniform(300, 460), rng.uniform(210, 290)
        elif scenario == "timeout":
            duration, external, errors = rng.uniform(180, 250), rng.uniform(130, 160), 2
        elif scenario == "retry":
            duration, errors = rng.uniform(100, 145), 3
        return {"trace_id": f"{index:032x}", "start_ms": start + index * 3500,
                "service": "orders", "operation": "checkout", "duration_ms": duration,
                "spans": 10 if scenario == "retry" else 4 + (index % 3), "services": 3,
                "errors": errors, "database_ms": db, "external_ms": external}
    history = [feature(i) for i in range(1000)]
    scenarios = ["normal", "normal", "normal", "slow_database", "normal", "timeout", "normal", "retry"]
    holdout = [feature(1000+i, scenarios[i % len(scenarios)]) for i in range(200)]
    labels = [scenarios[i % len(scenarios)] != "normal" for i in range(len(holdout))]
    tracemalloc.start()
    cpu = time.process_time()
    begin = time.perf_counter()
    model = fit(history)
    training_ms = (time.perf_counter()-begin)*1000
    begin = time.perf_counter()
    findings, _, _ = evaluate_window(history, holdout, model)
    groups = list(incident_groups(findings))
    window_ms = (time.perf_counter()-begin)*1000
    scores = [-float(score) for score in model.decision_function([vector(row) for row in holdout])]
    def metrics(predicted):
        precision, recall, f1, _ = precision_recall_fscore_support(labels, predicted, average="binary", zero_division=0)
        return {"precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3),
                "false_positive_rate": round(sum(p and not y for p, y in zip(predicted, labels))/sum(not y for y in labels), 3)}
    ranks = []
    for row, fault in zip(holdout, labels):
        if not fault:
            continue
        end = int(row["duration_ms"]*1e6)
        def span(sid, parent, start_ns, end_ns, failed):
            return {"span_id": sid, "parent_id": parent, "start_ns": start_ns, "end_ns": end_ns,
                    "failed": failed, "service": sid, "operation": sid}
        cause = "db" if row["database_ms"] > row["external_ms"] else "external"
        result = analyze_graph([
            span("api", "", 0, end, bool(row["errors"])),
            span(cause, "api", end//12, end*9//10, bool(row["errors"])),
            span("cache", "api", end//8, end//4, False),
        ])
        ranked = [candidate["span_id"] for candidate in result["candidate_ranking"]]
        ranks.append(ranked.index(cause)+1 if cause in ranked else 0)
    _, peak = tracemalloc.get_traced_memory()
    print(json.dumps({
        "synthetic": True, "training": len(history), "held_out": len(holdout),
        "isolation_forest": {**metrics([score > 0 for score in scores]),
                             "average_precision": round(average_precision_score(labels, scores), 3)},
        "duration_rule_gt_180_ms": metrics([row["duration_ms"] > 180 for row in holdout]),
        "graph_recall_at_1": round(sum(rank == 1 for rank in ranks)/len(ranks), 3),
        "graph_recall_at_3": round(sum(0 < rank <= 3 for rank in ranks)/len(ranks), 3),
        "graph_mrr": round(sum(1/rank for rank in ranks if rank)/len(ranks), 3),
        "incident_clusters": len(groups), "training_ms": round(training_ms, 2), "window_ms": round(window_ms, 2),
        "total_cpu_ms": round((time.process_time()-cpu)*1000, 2), "python_peak_bytes": peak,
        "process_peak_rss_platform_units": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }, indent=2))


if __name__ == "__main__":
    main()
