"""Evidence overlay on the existing graph. No I/O, training, or raw log content."""
from collections import Counter, defaultdict
from statistics import median
from datetime import datetime, timezone
import math


def causal(rows, graph, signals=(), revision=None):
    nodes = {}
    for row in rows:
        nodes.setdefault(row["span_id"], row)
    inbound = {}
    edges = []
    contradictions = defaultdict(list)
    dependencies = Counter()
    succeeded = {}
    for row in nodes.values():
        if not row.get("failed") and row.get("parent_id") and row.get("operation"):
            key = (row["parent_id"], row["service"], row["operation"])
            succeeded[key] = max(succeeded.get(key, -1), int(row["start_ns"]))
    for edge in graph["edges"]:
        parent, child = nodes[edge["source"]], nodes[edge["target"]]
        if edge["relationship"] != "parent":
            continue
        a, b = parent["span_id"], child["span_id"]
        if parent["service"] != child["service"]:
            dependencies[parent["service"], child["service"]] += 1
        if int(child["start_ns"]) < int(parent["start_ns"]) or int(child["end_ns"]) > int(parent["end_ns"]):
            contradictions[b].append("Outside parent interval or clock skew")
            continue
        key = (a, child["service"], child.get("operation"))
        if child["failed"] and succeeded.get(key, -1) >= int(child["end_ns"]):
            contradictions[b].append("Later successful call to the same operation. Possible recovered retry.")
        if child["failed"] and not parent["failed"]:
            contradictions[b].append("Parent succeeded, possible handled failure")
        if parent["failed"] and child["failed"]:
            inbound[b] = a
            edges.append(dict(source=b, target=a, relation="possible_propagation"))
    roots = set(graph["roots"])
    observations = defaultdict(set)
    for sample in signals[:100]:
        if not isinstance(sample, dict) or not sample.get("Service"):
            continue
        target = sample.get("Span")
        if sample.get("Signal") == "log":
            if target in nodes and int(sample.get("Severity") or 0) >= 17 and sample["Service"] == nodes[target]["service"]:
                observations[target].add("Span-linked error log")
            continue
        try:
            minute = datetime.fromisoformat(str(sample["minute"])).replace(tzinfo=timezone.utc).timestamp()
        except (TypeError, ValueError, OverflowError):
            continue
        for sid, row in nodes.items():
            if (row["service"] == sample["Service"] and int(row["start_ns"]) / 1e9 < minute + 60
                    and int(row["end_ns"]) / 1e9 >= minute):
                observations[sid].add("Service metric in overlapping minute (context only)")
    options = []
    for sid in graph["origins"]:
        path = [sid]
        while path[-1] in inbound and len(path) < 32 and inbound[path[-1]] not in path:
            path.append(inbound[path[-1]])
        row = nodes[sid]
        reasons = list(contradictions[sid])
        if path[-1] not in roots:
            reasons.append("No continuous recorded error path to the entry span")
        if len(roots) != 1 or graph["cycle_count"] or graph["orphan_count"]:
            reasons.append("Incomplete or ambiguous ancestry")
        if len(roots) == 1 and len(nodes)==1 and not any("error log" in v for v in observations[sid]):
            reasons.append("No independent observation for a single span")
        if len(path) == 1 and not row.get("exception_observed") and "Span-linked error log" not in observations[sid]:
            reasons.append("Only a failure status is available")
        support = ["Failed leaf of the recorded error chain"]
        if row.get("exception_observed"):
            support.append("Exception event")
        if len(path) > 1:
            support.append("Failed ancestors with enclosing timestamps")
        support.extend(sorted(observations[sid]))
        options.append(dict(span_id=sid, service=row["service"], path=path, support=support,
                            contradictions=reasons, score=len(path) + int(bool(row.get("exception_observed")))
                            + int("Span-linked error log" in observations[sid])))
    options.sort(key=lambda item: (bool(item["contradictions"]), -item["score"], item["span_id"]))
    eligible = [item for item in options if not item["contradictions"]]
    # A unique path is needed to name a primary, not to present competing
    # origins. Keep one result per origin service, even if the root is ambiguous.
    credible = []
    seen_services = set()
    entry_failed = any(nodes[key].get("failed") for key in roots)
    for item in options:
        sid = item["span_id"]
        node = nodes[sid]
        if item["service"] in seen_services:
            continue
        if not entry_failed or graph["cycle_count"] or graph["orphan_count"]:
            continue
        if any(key in contradictions for key in item["path"] if contradictions.get(key)):
            continue
        if item["path"][-1] not in roots:
            continue
        if len(item["path"]) == 1 and not (node.get("exception_observed") or
                any("error log" in v for v in observations[sid]) or node.get("database_span")):
            continue
        credible.append(item)
        seen_services.add(item["service"])
    # Retain competing hypotheses for inspection even when a primary is unsafe.
    if graph.get("truncated"):
        for item in options:
            item["contradictions"].append("Span limit reached. Further dependencies may be missing.")
        eligible = []
    if len(roots) != 1 or any(contradictions[sid] for item in options for sid in item["path"][1:]):
        eligible = []
    decision = eligible[0] if len(eligible)==1 and len(credible)==1 and eligible[0] is credible[0] else None
    return dict(decision="candidate" if decision else "abstain", primary=decision, ranked=credible[:5],
                uncertainty="One supported failure path. Validate with reproduction." if decision else
                "Multiple independent origins" if eligible else "No unique supported propagation path",
                alternatives=options[:5], edges=edges[:250], revision=revision,
                dependencies=[dict(caller=a, callee=b, calls=n) for (a,b), n in dependencies.most_common(40)])


def changes(previous, current):
    if len(previous) < 8 or len(current) < 4:
        return {"state":"insufficient_history"}
    center = median(previous)
    spread = max(1, center * .1, 1.4826 * median(abs(value-center) for value in previous))
    cumulative = 0
    first = None
    smoothed = center
    for i, point in enumerate(current):
        cumulative = max(0, cumulative + min(4, (point-center)/spread) - .5)
        smoothed = .2 * point + .8 * smoothed
        if first is None and cumulative >= 8 and smoothed > center + spread:
            first = i
    return dict(state="shift" if first is not None else "stable", change_index=first,
                baseline_ms=round(center, 3), adaptive_ms=round(smoothed, 3), cusum=round(cumulative, 2))


def monitor(history, current, fails, now, minutes, target=.999):
    """Compute sample-based RED and two-window budget burn without a new storage read."""
    services = defaultdict(list)
    reference = defaultdict(list)
    for row in history:
        reference[row["service"]].append(float(row["duration_ms"]))
    for row in current:
        services[row["service"]].append(row)
    reports = []
    for service, rows in sorted(services.items(), key=lambda pair: (-len(pair[1]), pair[0]))[:50]:
        rows.sort(key=lambda row: row["start_ms"])
        failed = [row for row in rows if fails(row)]
        durations = sorted(float(row["duration_ms"]) for row in rows)
        short = [row for row in rows if row["start_ms"] >= now-300000]
        fraction = len(failed)/len(rows)
        burn = fraction/(1-target)
        fast = sum(fails(row) for row in short)/len(short)/(1-target) if short else None
        sustained = len(rows)>=20 and len(short)>=5 and burn>=6 and fast>=14.4
        shift = changes(reference[service], [float(row["duration_ms"]) for row in rows])
        restored = bool(failed and len(short)>=5 and fast==0 and failed[-1]["start_ms"] < now-300000)
        reports.append(dict(service=service, samples=len(rows), errors=len(failed),
                            requests_per_second=len(rows)/(minutes*60), error_fraction=fraction,
                            p95_ms=durations[math.ceil(.95*len(durations))-1], slo=target,
                            budget_remaining_fraction=round(1-burn,4), burn=round(burn,3),
                            burn_5m=round(fast,3) if fast is not None else None,
                            burn_alert=sustained, shift=shift, recovered_in_sample=restored,
                            affected_operations=sorted({str(row.get("operation","unknown")) for row in failed})[:12],
                            max_services_per_failed_trace=max((row.get("services",1) for row in failed),default=0),
                            affected_traces=[row["trace_id"] for row in failed[-4:]]))
    return reports
