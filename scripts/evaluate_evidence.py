"""Read-only replay of saved SDK scenarios and deterministic latency fault controls."""
from pathlib import Path
import json
import random
import sys
import time
import statistics
import resource
import concurrent.futures

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "apps/api"))
import intelligence
import evidence
import investigation


def overlay(rows):
    graph = intelligence.analyze_graph(rows)
    result = investigation.causal(rows,graph)
    return [result['primary']] if result['primary'] else []


def compare(rank, cases):
    elapsed = []
    correct = false = positive = recovered = 0
    rr = []
    for item in cases:
        rows = item["spans"]
        started = time.perf_counter_ns()
        ranked = rank(rows)
        elapsed.append((time.perf_counter_ns()-started)/1e6)
        expected = set(item["expected"])
        services = {row["span_id"]: row["service"] for row in rows}
        order = list(dict.fromkeys(services[c["span_id"]] for c in ranked))
        if expected:
            positive += 1
            pos = next((k for k, service in enumerate(order,1) if service in expected), None)
            rr.append(1/pos if pos else 0)
            correct += pos == 1
            recovered += pos is not None and pos <= 3
        elif order:
            false += 1
    prediction_count = sum(bool(rank(item["spans"])) for item in cases)
    elapsed.sort()
    return dict(positive=positive, controls=len(cases)-positive, recall_at_1=correct/positive,
                recall_at_3=recovered/positive, mrr=statistics.mean(rr), fp_controls=false,
                fpr=false/(len(cases)-positive), precision=correct/max(1,prediction_count),recall=correct/positive,
                f1=2*correct/(prediction_count+positive),
                latency_ms={str(q):elapsed[(q*len(elapsed)+999)//1000-1] for q in (500,950,990,995)})


def detection():
    randomizer = random.Random(39272)
    reports = {}
    for kind in ["steady","transient","step","drift"]:
        data=[]
        for _ in range(50):
            normal=[100+randomizer.uniform(-6,6) for _ in range(40)]
            wave=[100+randomizer.uniform(-6,6) for _ in range(20)]
            if kind=="transient":
                wave[4]+=300
            if kind=="step":
                wave[4:]=[v+70 for v in wave[4:]]
            if kind=="drift":
                wave[4:]=[v+6*(i+1) for i,v in enumerate(wave[4:])]
            data.append(investigation.changes(normal,wave).get("change_index"))
        reports[kind]=dict(detected=sum(i is not None for i in data), trials=len(data),
                           median_samples_after_start=statistics.median(i-4 for i in data if i is not None)
                           if any(i is not None for i in data) else None)
    return reports


if __name__=="__main__":
    path=next((root/"docs/validation").glob("*-scenarios.jsonl"))
    cases=[json.loads(line) for line in path.read_text().splitlines() if json.loads(line)["split"].startswith("held")]
    engines={"graph":lambda rows: intelligence.analyze_graph(rows)["candidate_ranking"],
             "local":evidence.rank_v1,"enhanced":evidence.rank_enhanced,"temporal":overlay}
    results={name:compare(func,cases) for name,func in engines.items()}
    start=time.perf_counter()
    cpu=time.process_time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(overlay,[item["spans"] for item in cases]*10))
    results.update(scope="Local SDK replay. Known split reused. Percentile keys in tenths of a percent.",
                   concurrency=4, throughput=300/(time.perf_counter()-start),cpu_seconds=time.process_time()-cpu,
                   peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*(1 if sys.platform=="darwin" else 1024),
                   drift=detection())
    print(json.dumps(results,indent=2))
