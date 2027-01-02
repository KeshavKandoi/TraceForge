"""Current code on previously inspected replay inputs. Keep the frozen scorer intact."""
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from score_injections import rank

DATA = Path(__file__).resolve().parents[1] / "docs" / "validation"


def review(cases, engine):
    counts = Counter()
    misses = Counter()
    for case in cases:
        spans = deepcopy(case["spans"])
        expected = set(case["expected"])
        names = {row["span_id"]: row["service"] for row in spans}
        order = list(dict.fromkeys(names[item["span_id"]] for item in rank(engine, spans)))
        counts["predictions"] += bool(order)
        if not expected:
            counts["controls"] += 1
            counts["false_alarms"] += bool(order)
            continue
        counts["faults"] += 1
        counts["top3"] += bool(expected.intersection(order[:3]))
        if order and order[0] in expected:
            counts["first"] += 1
        else:
            misses[case.get("category", case.get("family", "unknown"))] += 1
    returned, faults, hit = counts["predictions"], counts["faults"], counts["first"]
    return dict(precision=hit/max(1, returned), recall=hit/faults, f1=2*hit/(faults+returned),
                recall_at_1=hit/faults, recall_at_3=counts["top3"]/faults,
                false_positive_rate=counts["false_alarms"]/counts["controls"],
                abstention=1-returned/len(cases), counts=dict(counts), misses=dict(misses))


if __name__ == "__main__":
    sdk = [json.loads(line) for line in (DATA / "rca-scenarios.jsonl").read_text().splitlines()]
    suites = {"sdk": [case for case in sdk if case["split"].startswith("held")],
              "controlled": [json.loads(line) for line in (DATA / "held-injections.jsonl").read_text().splitlines()]}
    for name, suite in suites.items():
        for engine in ("graph", "local", "enhanced", "temporal", "primary"):
            print(name, engine, json.dumps(review(suite, engine)))
