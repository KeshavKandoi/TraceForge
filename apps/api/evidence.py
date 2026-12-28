"""Bounded trace-local evidence. No raw messages or source lines in summaries."""
import hashlib
import re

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


def rank(spans):
    by_id = {s["span_id"]: s for s in spans}
    failed = {key for key, s in by_id.items() if s.get("failed")}
    children = {by_id[key].get("parent_id") for key in failed}
    candidates = []
    for key, span in by_id.items():
        errors = {}
        for attrs in span.get("event_attributes", [])[:32]:
            if "exception.type" in attrs or "exception.stacktrace" in attrs:
                kind, frames = exception(attrs)
                signature = "|".join([span["service"], kind, *frames])
                digest = hashlib.sha256(signature.encode()).hexdigest()[:24]
                item = errors.setdefault(digest, dict(kind=kind, frames=frames, count=0))
                item["count"] += 1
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
