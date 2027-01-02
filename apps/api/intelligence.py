"""Bounded, deterministic analysis of retained telemetry."""
from bisect import bisect_right
from collections import Counter, defaultdict
import hashlib
import logging
import re
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from math import log1p
from statistics import median, variance

ANALYSIS_RUN = ContextVar("intelligence_run", default="-")
MIN_SAMPLES = 40
FEATURES = ("duration_ms", "spans", "services", "errors", "database_ms", "external_ms")
SCHEMA_VERSION = 1
EVIDENCE_WEIGHTS = {"timing": 35, "origin": 35, "propagation": 15, "history": 15}


def safe_label(value, limit):
    value = str(value)[:limit]
    if re.search(r"[@?=]|https?://|['\"]|(?:bearer|token|password)\s", value, re.I):
        return "Redacted"
    return re.sub(r"\b[0-9a-f]{16,}\b|\b\d{6,}\b", "[id]", value, flags=re.I)


def baseline(values):
    if not values:
        return {"samples": 0, "p50": None, "p95": None, "p99": None, "mad": None, "ewma": None, "robust_variance": None}
    ordered = sorted(values)
    center = median(ordered)
    mad = median(abs(value - center) for value in ordered)
    def quantile(fraction):
        return ordered[round((len(ordered) - 1) * fraction)]
    ewma = center
    for value in values:
        ewma = .9 * ewma + .1 * min(quantile(.95), max(quantile(.05), value))
    return {"samples": len(values), "p50": center, "p95": quantile(.95), "p99": quantile(.99),
            "mad": mad, "ewma": ewma, "robust_variance": (1.4826 * mad) ** 2}


def interval_union(intervals):
    total = 0
    end = 0
    for left, right in sorted(intervals):
        if right > max(left, end):
            total += right - max(left, end)
        end = max(end, right)
    return total


def analyze_graph(rows, truncated=False, historical=None, weights=None):
    weights = weights or EVIDENCE_WEIGHTS
    nodes = {str(row["span_id"]): row for row in rows}
    parents = {}
    children = defaultdict(list)
    missing = 0
    cycles = 0
    skew = 0
    for sid, row in nodes.items():
        parent = row.get("parent_id")
        if parent in nodes:
            parents[sid] = parent
        elif parent:
            missing += 1
    visited = set()
    for sid in nodes:
        chain = set()
        current = sid
        while current in parents and current not in visited:
            if current in chain:
                del parents[current]
                cycles += 1
                break
            chain.add(current)
            current = parents[current]
        visited.update(chain)
    for child, parent in parents.items():
        children[parent].append(child)
    ranges = {sid: (int(row["start_ns"]), max(int(row["start_ns"]), int(row["end_ns"]))) for sid, row in nodes.items()}
    exclusive = {}
    parallel = 0
    for sid, (start, end) in ranges.items():
        intervals = []
        for child in children[sid]:
            left, right = ranges[child]
            if left < start or right > end:
                skew += 1
            if max(left, start) < min(right, end):
                intervals.append((max(left, start), min(right, end)))
        covered = interval_union(intervals)
        parallel += int(sum(right - left for left, right in intervals) > covered)
        exclusive[sid] = (end - start - covered) / 1e6

    roots = [sid for sid in nodes if sid not in parents]
    # Weighted interval scheduling selects a compatible series of recorded child intervals.
    paths = {}
    pending = [(root, False) for root in roots]
    while pending:
        sid, ready = pending.pop()
        if not ready:
            pending.append((sid, True))
            pending.extend((child, False) for child in children[sid])
            continue
        left, right = ranges[sid]
        viable = [child for child in children[sid] if left <= ranges[child][0] <= ranges[child][1] <= right]
        viable.sort(key=lambda child: ranges[child][1])
        finishes = [ranges[child][1] for child in viable]
        scores = [0.0]
        choices = []
        for index, child in enumerate(viable):
            previous = bisect_right(finishes, ranges[child][0], hi=index)
            include = paths[child][0] + scores[previous]
            choices.append(previous if include > scores[-1] else None)
            scores.append(max(include, scores[-1]))
        selected = []
        index = len(viable) - 1
        while index >= 0:
            previous = choices[index]
            if previous is None:
                index -= 1
            else:
                selected.append(viable[index])
                index = previous - 1
        paths[sid] = (exclusive[sid] + scores[-1], selected)
    critical = []
    root = max(roots, key=lambda sid: paths[sid][0], default=None)
    pending_ids = [root] if root else []
    while pending_ids:
        sid = pending_ids.pop()
        critical.append(sid)
        pending_ids.extend(paths[sid][1])
    failed = {sid for sid, row in nodes.items() if row.get("failed")}
    # An error below a successful span is separate evidence, not continuous propagation.
    origins = failed - {parent for child, parent in parents.items() if child in failed and parent in failed}
    # Timing always has a largest value. Require an actual request-level failure
    # before treating ANY error as an origin. Completed fallback branches remain
    # visible in the graph even when they cannot explain a failed entry span.
    reachable = {root for root in roots if root in failed}
    queue = list(reachable)
    while queue:
        parent = queue.pop()
        for child in children[parent]:
            if child in failed and child not in reachable:
                reachable.add(child)
                queue.append(child)
    supported = origins & reachable
    if missing and not roots:
        supported = set()
    latency_candidates = []
    candidates = []
    max_exclusive = max(exclusive.values(), default=0) or 1
    for sid, row in nodes.items():
        chain = [sid]
        while len(chain) < 32 and chain[-1] in parents and parents[chain[-1]] in failed and sid in failed:
            chain.append(parents[chain[-1]])
        window = ranges[sid]
        span_ms = (window[1] - window[0]) / 1e6
        history_p95 = historical.get("p95") if historical and sid in roots and len(roots) == 1 else None
        comparison = span_ms / history_p95 if history_p95 and historical["samples"] >= MIN_SAMPLES else None
        score = (
            weights["timing"] * (exclusive[sid] / max_exclusive if sid in critical else 0)
            + weights["origin"] * int(sid in origins)
            + weights["propagation"] * min(1, (len(chain)-1)/2)
            + weights["history"] * min(1, max(0, (comparison or 0)-1)/4)
        )
        if not score:
            continue
        evidence = [f"Observed exclusive time: {exclusive[sid]:.2f} ms"]
        if sid in origins:
            evidence.append("Failed span without a directly recorded failed child")
        if row.get("exception_observed"):
            evidence.append("An exception event was recorded")
        if row.get("http_status_class") in {4, 5}:
            evidence.append(f"Recorded HTTP {row['http_status_class']}xx")
        if row.get("database_span"):
            evidence.append("Database span")
        if sid in failed and sid in parents and parents[sid] not in failed:
            evidence.append("The recorded parent did not report an error")
        if len(chain) > 1:
            evidence.append(f"Recorded failure chain includes {len(chain)-1} failed ancestors")
        if comparison is not None:
            evidence.append(f"Root duration is {comparison:.2f}× the historical trace P95")
        if sid not in supported:
            if not comparison or comparison <= 1 or failed or truncated:
                continue
            latency_candidates.append(dict(span_id=sid, duration_ratio=round(comparison,3)))
            continue
        candidates.append({"span_id": sid, "service": row["service"], "operation": row["operation"],
            "score": round(score, 2), "category": "origin candidate" if sid in origins else "latency contributor",
            "evidence": evidence, "failure_chain": chain if sid in failed else [],
            "investigate": "Compare this span with healthy calls to the same operation and inspect dependency errors." if sid in failed
                           else "Compare this operation’s exclusive time with healthy traces.",
            "limitations": ["The recorded span has no error status"] if sid not in failed else []})
    # Independent failing branches share the shortlist. Structural support
    # precedes exclusive duration, which otherwise rewards waiting callers.
    for candidate in candidates:
        sid = candidate["span_id"]
        child = nodes[sid]
        parent = nodes.get(parents.get(sid))
        if parent:
            same_failure = parent.get("http_status_class") == child.get("http_status_class") == 5
            repeated = [nodes[k] for k in children[parents[sid]]
                        if nodes[k]["service"]==child["service"] and nodes[k].get("operation")==child.get("operation")
                        and ranges[k][0] >= ranges[sid][1] and k != sid]
            if any(not item.get("failed") for item in repeated):
                candidate["limitations"].append("A later attempt of the same operation succeeded")
                candidate["score"] *= .25
            if same_failure and child.get("exception_observed"):
                candidate["evidence"].append("Exception recorded at failing dependency")
    candidates.sort(key=lambda row: (-row["score"], row["span_id"]))
    limitations = []
    if missing or truncated:
        limitations.append("Partial trace. Some parents or spans are unavailable.")
    if cycles:
        limitations.append("Cyclic parent links were excluded.")
    if skew:
        limitations.append("Out-of-envelope child timings were clipped for exclusive duration and excluded from the timing lineage.")
    if len(roots) > 1:
        limitations.append("Multiple recorded roots. Causality between them is unknown.")
    if len(nodes) <= 1:
        limitations.append("A single span cannot establish a distributed failure path.")
    if len(candidates) > 1:
        limitations.append("Several failure paths remain. The first service is a hypothesis, not a confirmed cause.")
    if truncated:
        for candidate in candidates:
            candidate["limitations"].append("Trace clipped at the span limit. Further downstream failures may be missing.")
    return {"truncated": bool(truncated), "duration_ms": (max(end for _, end in ranges.values()) - min(start for start, _ in ranges.values())) / 1e6 if ranges else None,
            "exclusive_ms": exclusive, "critical_span_ids": critical, "parallel_parent_count": parallel,
            "timing_contribution_ms": sum(exclusive[sid] for sid in critical),
            "edges": [{"source": parent, "target": child, "relationship": "parent"} for child, parent in parents.items()]
            + [{"source": linked, "target": sid, "relationship": "recorded_link"} for sid, row in nodes.items()
               for linked in dict.fromkeys(row.get("linked", [])) if linked in nodes and linked != sid],
            "roots": roots, "origins": sorted(origins),
            "orphan_count": missing, "cycle_count": cycles, "services": sorted({r["service"] for r in nodes.values()}),
            "timing_outliers": latency_candidates[:5],
            "candidate_ranking": candidates[:5], "limitations": limitations}


def vector(row, features=FEATURES):
    return [log1p(max(0, float(row[key]))) for key in features]


def fit(rows, features=FEATURES):
    if len(rows) < MIN_SAMPLES:
        return None
    started = time.perf_counter()
    from sklearn.ensemble import IsolationForest
    imported = time.perf_counter()
    features_matrix = [vector(row, features) for row in rows]
    extracted = time.perf_counter()

    model = IsolationForest(n_estimators=48, max_samples=min(256, len(rows)), random_state=11, contamination=.05, n_jobs=1)
    model.fit(features_matrix)
    logging.getLogger("uvicorn.error.intelligence").info(
        "intelligence_fit_profile run=%s samples=%s import_ms=%.1f features_ms=%.1f estimator_ms=%.1f",
        ANALYSIS_RUN.get(), len(rows), (imported - started) * 1000, (extracted - imported) * 1000,
        (time.perf_counter() - extracted) * 1000,
    )
    return model


def operation_key(row):
    identity = row.get("operation_identity", row["operation"])
    return (row["service"], identity) if identity is not None and row["service"] != "Redacted" else None

def operation_fields(row):
    result = {"operation": row["operation"], "service": row["service"]}
    identity = row.get("operation_identity")
    key = operation_key(row)
    if identity is not None and key is not None:
        result["operation_id"] = hashlib.sha256(repr(key).encode()).hexdigest()[:24]
        if identity[0].startswith("http"):
            result["route"] = identity[2]
            result["destination"] = identity[3]
    return result


def incident_groups(rows):
    categories = defaultdict(list)
    for row in rows:
        key = operation_key(row)
        if key is not None:
            categories[(*key, operational_failure(row))].append(row)
    for key, items in categories.items():
        if len(items) < 2:
            continue
        from sklearn.cluster import DBSCAN

        points = [[log1p(row["duration_ms"]) / 2, log1p(row["spans"]) / 2, row["start_ms"]/1_800_000] for row in items]
        labels = DBSCAN(eps=.85, min_samples=2, n_jobs=1).fit_predict(points)
        for label in sorted(set(labels) - {-1}):
            yield key, [row for row, assigned in zip(items, labels) if assigned == label]


def operational_failure(row):
    errors = row["errors"]
    expected_rejection = row.get("operation_class") == "sign_in" and row.get("http_status") in (401, 403)
    if expected_rejection:
        return errors > int(row.get("root_error", False))
    return bool(errors or (row.get("http_status") or 0) >= 500)


def evaluate_window(history, current, model, features=FEATURES):
    profiles = defaultdict(list)
    for row in history:
        key = operation_key(row)
        if key is not None:
            profiles[key].append(row)
    latencies = {key: baseline([row["duration_ms"] for row in rows]) for key, rows in profiles.items()}
    inference_started = time.perf_counter()
    scores = model.decision_function([vector(row, features) for row in current]) if model is not None and current else []
    log = logging.getLogger("uvicorn.error.intelligence")
    log.info("intelligence_stage run=%s stage=inference duration_ms=%.1f",
             ANALYSIS_RUN.get(), (time.perf_counter() - inference_started) * 1000)
    regression_started = time.perf_counter()
    findings = []
    regressions = []
    buckets = defaultdict(lambda: defaultdict(list))
    for index, row in enumerate(current):
        key = operation_key(row)
        normal = latencies.get(key)
        score = float(scores[index]) if len(scores) else None
        robust = bool(normal and normal["samples"] >= MIN_SAMPLES
                      and row["duration_ms"] > max(1.5 * normal["p95"], normal["p50"] + 6 * max(1, normal["mad"])))
        novelty = score is not None and score < 0
        failed = operational_failure(row)
        if robust or novelty or failed:
            reason = ("Recorded operational failure" if failed else "Latency exceeds the comparable historical threshold"
                      if robust else "Unusual feature pattern without failure or comparable latency evidence")
            findings.append({**row, "anomaly_score": score, "method": "historical_threshold" if robust else
                             "recorded_failure" if failed else "isolation_forest",
                             "actionable": robust or failed, "reason": reason, "baseline": normal})
        if key is not None:
            buckets[key][row["start_ms"] // 300000].append(row)

    for key, by_window in buckets.items():
        training = profiles.get(key, [])
        for metric in ("duration_ms", "database_ms", "external_ms", "error_rate"):
            if metric == "error_rate":
                if len(training) < MIN_SAMPLES:
                    continue
                historical = sum(row["errors"] > 0 for row in training) / len(training)
                limit = max(.1, historical * 1.5, historical + .1)
                values = {bucket: sum(row["errors"] > 0 for row in rows) / len(rows)
                          for bucket, rows in by_window.items() if len(rows) >= 5}
            else:
                history_values = [row[metric] for row in training if metric == "duration_ms" or row[metric] > 0]
                if len(history_values) < MIN_SAMPLES:
                    continue
                historical = baseline(history_values)["p95"]
                limit = max(1, historical * 1.5)
                values = {}
                for bucket, rows in by_window.items():
                    observed = [row[metric] for row in rows if metric == "duration_ms" or row[metric] > 0]
                    if len(observed) >= 3:
                        values[bucket] = median(observed)
            elevated = sorted(bucket for bucket, value in values.items() if value > limit)
            if any(b-a == 1 and c-b == 1 for a, b, c in zip(elevated, elevated[1:], elevated[2:])):
                regressions.append({**operation_fields(by_window[elevated[-1]][-1]), "metric": metric,
                                    "historical_reference": historical, "elevated_buckets": len(elevated)})
    log.info("intelligence_stage run=%s stage=regression_and_thresholds duration_ms=%.1f",
             ANALYSIS_RUN.get(), (time.perf_counter() - regression_started) * 1000)
    return findings, regressions, latencies


def operation_frequency(rows):
    counts = Counter()
    operations = {}
    for row in rows:
        identity = operation_key(row)
        key = identity or (row["service"], None)
        counts[key] += 1
        operations[key] = operation_fields(row) if identity else {
            "operation": "Unidentified operations", "service": row["service"],
        }
    return [{**operations[key], "count": count} for key, count in counts.most_common(10)]


def summarize(rows):
    durations = [row["duration_ms"] for row in rows]
    return {"retained_traces": len(rows), "error_rate": sum(bool(row["errors"]) for row in rows)/len(rows) if rows else None,
            "latency": baseline(durations), "variance": variance(durations) if len(rows) > 1 else None,
            "operation_frequency": operation_frequency(rows)}


def utc_now():
    return datetime.now(timezone.utc).isoformat()
