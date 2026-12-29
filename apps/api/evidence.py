"""Bounded trace-local evidence. No raw messages or source lines in summaries."""
from collections import defaultdict
import hashlib
import os
import re

from knowledge_base import retrieve as retrieve_knowledge

FRAME = re.compile(r'File "([^"]+)", line (\d{1,9})|([^\s()]+\.[cm]?[jt]sx?):(\d{1,9}):\d+')
ERROR = re.compile(r'[\w.$]{1,128}')


def exception(attrs):
    kind = str(attrs.get("exception.type", ""))
    if not ERROR.fullmatch(kind):
        kind = "exception"
    frames = []
    for match in FRAME.finditer(str(attrs.get("exception.stacktrace", ""))[:4096]):
        path, line, js, number = match.groups()
        name = re.split(r"[/\\]", path or js)[-1]
        if re.fullmatch(r"[\w.-]{1,100}", name):
            frames.append(f"{name}:{line or number}")
    return kind, frames[:12]


def _extract_span_errors(span):
    errors = {}
    for attrs in span.get("event_attributes", [])[:32]:
        if "exception.type" in attrs or "exception.stacktrace" in attrs:
            kind, frames = exception(attrs)
            signature = "|".join([span.get("service", ""), kind, *frames])
            digest = hashlib.sha256(signature.encode()).hexdigest()[:24]
            item = errors.setdefault(digest, dict(kind=kind, frames=frames, count=0))
            item["count"] += 1
    return errors


def _ns(span, key):
    value = span.get(key)
    return int(value) if value not in (None, "") else 0


def _http_status(attrs):
    raw = attrs.get("http.response.status_code") or attrs.get("http.status_code")
    try:
        code = int(raw)
        return code if 100 <= code <= 599 else None
    except (TypeError, ValueError):
        return None


def _exception_leaves(errors):
    return {item["kind"].split(".")[-1] for item in errors.values() if item.get("kind")}


def rank_v1(spans):
    """Original trace-local ranking preserved for baseline comparison."""
    by_id = {s["span_id"]: s for s in spans}
    failed = {key for key, s in by_id.items() if s.get("failed")}
    children = {by_id[key].get("parent_id") for key in failed}
    candidates = []
    for key, span in by_id.items():
        errors = _extract_span_errors(span)
        if key not in failed:
            continue
        path = [key]
        while len(path) < 16:
            child = by_id[path[-1]]
            parent = child.get("parent_id")
            if parent not in failed or parent in path:
                break
            if int(child["end_ns"]) > int(by_id[parent]["end_ns"]):
                break
            path.append(parent)
        support, against, missing = [], [], []
        score = 0
        support.append("Recorded span failure")
        score += 2
        if errors:
            support.append("Exception recorded on this span")
            score += 2
        else:
            missing.append("Exception type")
        if not any(e["frames"] for e in errors.values()):
            missing.append("Stack frames")
        if key in children:
            against.append("A direct child also failed. Check downstream propagation.")
            score -= 1
        if len(path) > 1:
            support.append("Failed caller ended at or after this span")
            score += 1
        candidates.append(dict(span_id=key, score=score, support=support, against=against,
                               missing=missing, path=path, errors=errors,
                               checks=investigations(errors, key in failed, span.get("attributes") or {})))
    candidates.sort(key=lambda item: -item["score"])
    return candidates[:10]


def rank_enhanced(spans):
    """Causal, temporal, retry, and propagation-aware trace-local root cause ranking."""
    by_id = {s["span_id"]: s for s in spans}
    failed = {key for key, s in by_id.items() if s.get("failed")}
    if not failed:
        return []

    all_children = defaultdict(list)
    failed_children = defaultdict(list)
    errors_by_id = {}
    leaves_by_id = {}
    for key, span in by_id.items():
        errors = _extract_span_errors(span)
        errors_by_id[key] = errors
        leaves_by_id[key] = _exception_leaves(errors)
        parent = span.get("parent_id")
        if parent in by_id and parent != key:
            all_children[parent].append(key)
            if key in failed:
                failed_children[parent].append(key)

    # Group sequential identical retries under the same parent so earlier attempts do not
    # double-count evidence or outrank distinct causes.
    superseded_retries = set()
    retry_group_sizes = {}
    for parent, kids in failed_children.items():
        by_target = defaultdict(list)
        for kid in kids:
            span = by_id[kid]
            sig = (span.get("service", ""), span.get("operation", ""), tuple(sorted(leaves_by_id[kid])))
            by_target[sig].append(kid)
        for group in by_target.values():
            if len(group) < 2:
                continue
            ordered = sorted(group, key=lambda sid: (_ns(by_id[sid], "start_ns"), _ns(by_id[sid], "end_ns"), sid))
            # Confirm sequential execution (non-overlapping or staggered retries, not parallel fanout).
            sequential = any(
                _ns(by_id[b], "start_ns") >= _ns(by_id[a], "end_ns")
                for a, b in zip(ordered, ordered[1:])
                if _ns(by_id[a], "end_ns") > 0 and _ns(by_id[b], "start_ns") > 0
            )
            if sequential:
                for earlier in ordered[:-1]:
                    superseded_retries.add(earlier)
                retry_group_sizes[ordered[-1]] = len(ordered)

    candidates = []
    for key, span in by_id.items():
        if key not in failed:
            continue
        errors = errors_by_id[key]
        leaves = leaves_by_id[key]
        attrs = span.get("attributes") or {}
        status = _http_status(attrs)
        start_ns = _ns(span, "start_ns")
        end_ns = _ns(span, "end_ns")

        path = [key]
        skew_detected = False
        while len(path) < 16:
            child = by_id[path[-1]]
            parent = child.get("parent_id")
            if parent not in failed or parent in path:
                break
            if _ns(child, "end_ns") > _ns(by_id[parent], "end_ns"):
                skew_detected = True
                break
            path.append(parent)

        support, against, missing = [], [], []
        score = 0.0

        support.append("Recorded span failure")
        score += 2.0

        if errors:
            support.append("Exception recorded on this span")
            score += 2.0
        elif status is not None and (status >= 500 or status in {401, 403, 429}):
            support.append(f"Recorded HTTP {status} status")
            score += 1.0
        else:
            missing.append("Exception type")

        if not any(e["frames"] for e in errors.values()):
            missing.append("Stack frames")

        direct_failed = failed_children.get(key, [])
        sync_failed_children = [cid for cid in direct_failed if _ns(by_id[cid], "end_ns") <= end_ns]
        # Traverse through un-failed intermediate wrapper spans (e.g., set_status_on_exception=False)
        # to spot failed downstream descendants enclosed within this span's window.
        desc_failed = []
        seen_desc = {key}
        stack = [cid for cid in all_children.get(key, []) if cid not in direct_failed]
        while stack and len(seen_desc) < 128:
            cur = stack.pop()
            if cur in seen_desc:
                continue
            seen_desc.add(cur)
            if cur in failed:
                desc_failed.append(cur)
            else:
                stack.extend(all_children.get(cur, []))
        sync_desc_failed = [cid for cid in desc_failed if _ns(by_id[cid], "end_ns") <= end_ns]

        if sync_failed_children:
            against.append("A direct child also failed. Check downstream propagation.")
            child_has_evidence = any(
                errors_by_id[cid] or (_http_status(by_id[cid].get("attributes") or {}) or 0) >= 500
                for cid in sync_failed_children
            )
            score -= 1.5 if child_has_evidence else 1.0
        elif sync_desc_failed:
            against.append("A downstream descendant also failed across an un-failed intermediate span.")
            desc_has_evidence = any(
                errors_by_id[cid] or (_http_status(by_id[cid].get("attributes") or {}) or 0) >= 500
                for cid in sync_desc_failed
            )
            score -= 1.5 if desc_has_evidence else 1.0
        elif direct_failed:
            against.append("Direct child failed after this span ended (async work or clock skew).")
            score -= 0.5

        if skew_detected:
            against.append("Span ended after its failed parent (clock skew or async execution).")

        if len(path) > 1:
            support.append("Failed caller ended at or after this span")
            score += 1.0 + 0.1 * min(len(path) - 2, 5)
        else:
            # Check failed ancestor reachable across un-failed intermediate spans within window.
            cur_anc = span.get("parent_id")
            steps = 0
            while cur_anc in by_id and steps < 12:
                steps += 1
                anc = by_id[cur_anc]
                if end_ns > _ns(anc, "end_ns"):
                    break
                if cur_anc in failed:
                    support.append("Failed ancestor ended at or after this span")
                    score += 1.0
                    break
                cur_anc = anc.get("parent_id")

        parent_id = span.get("parent_id")
        if key in superseded_retries:
            against.append("Superseded by a subsequent failed retry on the same dependency.")
            score -= 2.5
        elif key in retry_group_sizes:
            support.append(f"Final attempt of {retry_group_sizes[key]} sequential failed retries")
            score += 0.5

        # Analyze sibling temporal ordering and propagation under a failed parent.
        if parent_id in failed and parent_id != key and key not in superseded_retries:
            siblings = [sid for sid in all_children.get(parent_id, []) if sid != key]
            later_failed_siblings = [
                sid for sid in siblings
                if sid in failed and sid not in superseded_retries
                and (by_id[sid].get("service", ""), by_id[sid].get("operation", "")) != (span.get("service", ""), span.get("operation", ""))
                and start_ns > 0 and end_ns > 0 and _ns(by_id[sid], "start_ns") >= end_ns
            ]
            later_healthy_siblings = [
                sid for sid in siblings
                if sid not in failed
                and start_ns > 0 and end_ns > 0 and _ns(by_id[sid], "start_ns") >= end_ns
            ]
            earlier_failed_siblings = [
                sid for sid in siblings
                if sid in failed and sid not in superseded_retries
                and (by_id[sid].get("service", ""), by_id[sid].get("operation", "")) != (span.get("service", ""), span.get("operation", ""))
                and _ns(by_id[sid], "end_ns") > 0 and start_ns >= _ns(by_id[sid], "end_ns")
            ]
            if later_failed_siblings:
                against.append("Parent continued and invoked a later failed dependency (likely caught fallback).")
                score -= 2.5
            elif later_healthy_siblings:
                against.append("Parent continued executing subsequent operations after this failure.")
                score -= 1.0
            elif earlier_failed_siblings:
                support.append("Terminal failed dependency after earlier handled sibling failure")
                score += 1.5

            # Exception propagation lineage between parent/ancestors and siblings.
            ancestor_leaves = set()
            for anc_id in path[1:]:
                ancestor_leaves |= leaves_by_id.get(anc_id, set())
            if leaves and ancestor_leaves:
                if leaves & ancestor_leaves:
                    support.append("Exception type matches failed caller propagation")
                    score += 1.5
                else:
                    sibling_matched = any(
                        leaves_by_id.get(sid, set()) & ancestor_leaves
                        for sid in failed_children.get(parent_id, [])
                        if sid != key
                    )
                    if sibling_matched:
                        against.append("Caller propagated a different exception type matched by a sibling.")
                        score -= 1.5

        kb_matches = knowledge_for(span, errors, len(path), retry_group_sizes.get(key, 1))

        candidates.append(dict(
            span_id=key,
            score=round(score, 2),
            support=support,
            against=against,
            missing=missing,
            path=path,
            errors=errors,
            checks=investigations(errors, key in failed, attrs),
            knowledge_matches=kb_matches,
        ))

    candidates.sort(key=lambda item: (-item["score"], -_ns(by_id[item["span_id"]], "end_ns"), item["span_id"]))
    return candidates[:10]


def knowledge_for(span, errors, depth, attempts):
    key = span["span_id"]
    attrs = span.get("attributes") or {}
    status = _http_status(attrs)
    leaves = _exception_leaves(errors)
    start_ns, end_ns = _ns(span, "start_ns"), _ns(span, "end_ns")
    kb_context = {
        "failed": bool(span.get("failed")),
        "exception_types": sorted(leaves),
        "http_status": status,
        "db_system": attrs.get("db.system.name") or attrs.get("db.system") or "",
        "http_client": bool(attrs.get("http.request.method") or attrs.get("http.method")) or str(span.get("kind", "")).lower() == "client",
        "http_method": attrs.get("http.request.method") or attrs.get("http.method") or "",
        "duration_ms": (end_ns - start_ns) / 1e6 if end_ns > start_ns > 0 else 0,
        "retry_count": attempts,
        "failure_chain_depth": depth,
        "has_stacktrace": any(e["frames"] for e in errors.values()),
    }
    return [
        {
            "id": m.entry_id,
            "title": m.title,
            "category": m.category,
            "score": m.score,
            "validation_status": m.validation_status,
            "matched_evidence": m.matched_evidence,
            "recommended_fixes": m.recommended_fixes,
            "trusted_references": m.trusted_references,
        }
        for m in retrieve_knowledge(kb_context, limit=3, verified_only=True)
    ]

def ranking_engine():
    return os.getenv("TRACEFORGE_RCA_ENGINE", "graph").strip().lower()


def rank(spans, mode=None, *, truncated=False):
    engine = (mode or ranking_engine()).lower()
    if engine == "enhanced":
        return rank_enhanced(spans)
    if engine in {"v1", "trace_local_v1"}:
        return rank_v1(spans)
    if not any(span.get("failed") for span in spans):
        return []
    from intelligence import analyze_graph
    # Offline OTLP records can omit service and time fields. Normalize them for the graph.
    rows = [{**span, "service": span.get("service") or "unknown",
             "operation": span.get("operation") or "unknown",
             "start_ns": _ns(span, "start_ns"), "end_ns": _ns(span, "end_ns")} for span in spans]
    graph = analyze_graph(rows, truncated=truncated)
    by_id = {row["span_id"]: row for row in spans}
    result = []
    for item in graph["candidate_ranking"]:
        row = by_id[item["span_id"]]
        errors = _extract_span_errors(row)
        attrs = row.get("attributes") or {}
        result.append(dict(span_id=item["span_id"], score=item["score"],
            support=item["evidence"], against=item["limitations"],
            missing=graph["limitations"], path=item["failure_chain"][:16] or [item["span_id"]],
            errors=errors, checks=investigations(errors, row.get("failed"), attrs),
            knowledge_matches=knowledge_for(row, errors, len(item["failure_chain"]), 1)))
    return result


# Operator checklists. Require independent observations before surfacing guidance.
def investigations(errors, failed, attributes):
    if not failed:
        return []
    kinds = {event["kind"].split(".")[-1] for event in errors.values()}
    status = str(attributes.get("http.response.status_code") or attributes.get("http.status_code", ""))
    database = attributes.get("db.system.name") or attributes.get("db.system")
    suggestions = []
    if kinds & {"ConnectTimeout", "ReadTimeout", "TimeoutError"} and (
            attributes.get("http.request.method") or attributes.get("http.method")):
        suggestions.append(("network.deadline", "Compare the caller deadline with connect and read durations.",
                            "A client timeout can also follow local pool saturation. Inspect pending connections before changing deadlines.",
                            "Replay a delayed request and confirm both bounded latency and normal response handling."))
    if kinds & {"OperationalError", "TimeoutError", "PoolTimeout"} and database:
        suggestions.append(("database.wait", "Compare pool acquisition time with query execution time.",
                            "A slow statement or locked row can keep a healthy pool busy. Check active transactions and wait events.",
                            "Repeat the workload and check that borrowed connections return to baseline after failures."))
    if status == "429":
        suggestions.append(("http.throttle", "Compare request bursts with server quota and retry timing.",
                            "Check which gateway emitted the response and whether traffic is already rate limited.",
                            "Simulate throttling and check bounded attempts and deadline handling."))
    if status in {"401", "403"}:
        suggestions.append(("http.access", "Check token expiry, intended audience and required permission.",
                            "Confirm whether denial is the expected result for this operation. Keep credentials out of logs.",
                            "Repeat with authorized and denied identities and check both outcomes."))
    if "ZeroDivisionError" in kinds and any(e["frames"] for e in errors.values()):
        suggestions.append(("python.division", "Inspect the divisor at the reported source location.",
                            "Check whether an empty input group is expected and how callers handle it.",
                            "Test zero, empty and nonzero inputs against the intended contract."))
    return [dict(rule=key, inspect=step, alternative=against, verify=check)
            for key, step, against, check in suggestions]
