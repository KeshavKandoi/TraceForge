"""Apply the frozen graphs to unseen fixtures without importing the injection module."""
from pathlib import Path
from collections import Counter
import hashlib
import json
import sys
import time
import math
import statistics

ROOT=Path(__file__).resolve().parents[1]
VALIDATION=ROOT/"docs/validation"
sys.path.insert(0,str(ROOT/"apps/api"))

import evidence
import intelligence
import investigation


def rank(engine, rows):
    if engine=="enhanced":
        return evidence.rank_enhanced(rows)
    if engine=="local":
        return evidence.rank_v1(rows)
    if engine not in {"graph", "temporal", "primary"}:
        raise ValueError(f"Unknown ranking engine: {engine}")
    graph=intelligence.analyze_graph(rows)
    if engine=="graph":
        return graph["candidate_ranking"]
    report=investigation.causal(rows,graph)
    if engine=="primary":
        return [report["primary"]] if report["primary"] else []
    return report["ranked"]


def compare(engine, rows):
    times=[]
    healthy=positive=correct=found=returned=false=0
    rr=[]
    total_causes=hits=0
    families={}
    results=[]
    for case in rows:
        expected=set(case["expected"])
        candidates=case["spans"]
        names={span["span_id"]:span["service"] for span in candidates}
        started=time.perf_counter_ns()
        result=rank(engine,candidates)
        times.append((time.perf_counter_ns()-started)/1e6)
        order=list(dict.fromkeys(names[match["span_id"]] for match in result))
        found_rank=next((i+1 for i,item in enumerate(order) if item in expected),None)
        results.append(dict(family=case["family"],trial=case["trial"],expected=sorted(expected),ranked=order))
        if order:
            returned+=1
        group=families.setdefault(case["family"],Counter())
        if expected:
            group["failures"]+=1
            group["correct"]+=int(found_rank==1)
            positive+=1
            correct+=int(found_rank==1)
            found+=int(found_rank is not None and found_rank<=3)
            rr.append(1/found_rank if found_rank else 0)
            hits+=len(expected.intersection(order[:3]))
            total_causes+=len(expected)
        else:
            group["controls"]+=1
            group["false_positives"]+=bool(order)
            healthy+=1
            false+=bool(order)
    times.sort()
    return dict(recall_at_1=correct/positive,recall_at_3=found/positive,
                all_causes_coverage_at_3=hits/total_causes,mrr=statistics.mean(rr),
                controls=healthy,positive=positive,precision=correct/max(1,returned),recall=correct/positive,
                f1=2*correct/(positive+returned),fpr=false/healthy,
                correct_abstention=1-false/healthy,abstention_precision=(healthy-false)/max(1,len(rows)-returned),
                false_positives=false,abstentions=len(rows)-returned,decision_coverage=returned/len(rows),
                latency_ms={str(pt):times[math.ceil(pt*len(times)/1000)-1] for pt in (500,950,990,995)},
                families=families,rows=results)


if __name__=="__main__":
    locked=json.loads((VALIDATION/"freeze-rca.json").read_text())
    for module, value in locked["digests"].items():
        if hashlib.sha256((ROOT/"apps/api"/(module+".py")).read_bytes()).hexdigest()!=value:
            raise ValueError("Ranking drift. Start another prospective evaluation.")
    corpus=(VALIDATION/"held-injections.jsonl").read_bytes()
    scenarios=[json.loads(record) for record in corpus.splitlines()]
    print(json.dumps(dict(sha256=hashlib.sha256(corpus).hexdigest(),locked=locked,
                          results={e:compare(e,scenarios) for e in ["graph","local","enhanced","temporal","primary"]}),indent=2))
