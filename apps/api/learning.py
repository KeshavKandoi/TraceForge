from __future__ import annotations

import hashlib
import re
from typing import Any

_SEMVER = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_NON_TOKEN = re.compile(r"[^a-z0-9]+")

VALID_CAUSES = frozenset({
    "dependency timeout", "connection exhaustion", "deployment regression",
    "slow query", "retry storm", "resource saturation", "other",
})
VALID_ACTIONS = frozenset({
    "rollback", "release resources", "adjust timeout", "bound retries",
    "optimize query", "scale capacity", "other",
})
VALID_RECOVERIES = frozenset({
    "error rate recovered", "latency recovered", "reproduction passed", "operator observation",
})


def build_fingerprint(
    service: str,
    operation: str,
    pattern: str,
    signature: str,
    knowledge_id: str | None = None,
) -> str:
    raw = "|".join([
        service.strip().lower(),
        operation.strip().lower(),
        pattern.strip().lower(),
        signature.strip().lower(),
        (knowledge_id or "").strip().lower(),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def parse_semver(version: str | None) -> tuple[int, ...] | None:
    if not version or not isinstance(version, str):
        return None
    match = _SEMVER.search(version)
    if not match:
        return None
    return tuple(int(group) for group in match.groups() if group is not None)


def versions_compatible(recorded_version: str | None, current_version: str | None) -> tuple[bool, str | None]:
    rec = (recorded_version or "").strip()
    cur = (current_version or "").strip()
    if not rec or not cur:
        return True, None
    rec_ver = parse_semver(rec)
    cur_ver = parse_semver(cur)
    if rec_ver is not None and cur_ver is not None:
        if rec_ver[0] != cur_ver[0]:
            return False, f"major version mismatch ({rec} vs {cur})"
        if rec_ver[0] == 0 and len(rec_ver) >= 2 and len(cur_ver) >= 2 and rec_ver[1] != cur_ver[1]:
            return False, f"0.x minor version mismatch ({rec} vs {cur})"
        return True, None
    if rec.lower() == cur.lower():
        return True, None
    return False, f"version mismatch ({rec} vs {cur})"


def preconditions_match(
    preconditions: dict[str, Any] | None,
    context: dict[str, Any] | None,
) -> tuple[bool, list[str], list[str]]:
    if not preconditions:
        return True, [], []
    ctx = context or {}
    matched: list[str] = []
    mismatches: list[str] = []
    for key, expected in preconditions.items():
        if expected is None or expected == "":
            continue
        if key == "framework_version":
            ok, reason = versions_compatible(str(expected), ctx.get("framework_version"))
            if ok and ctx.get("framework_version"):
                matched.append(key)
            elif not ok:
                mismatches.append(reason or key)
            continue
        if key not in ctx or ctx.get(key) is None or ctx.get(key) == "":
            mismatches.append(f"missing precondition {key}")
            continue
        actual = ctx[key]
        if isinstance(expected, bool):
            if bool(actual) is expected:
                matched.append(key)
            else:
                mismatches.append(f"{key}={actual!r} != {expected!r}")
        else:
            if str(actual).strip().lower() == str(expected).strip().lower():
                matched.append(key)
            else:
                mismatches.append(f"{key}={actual!r} != {expected!r}")
    return len(mismatches) == 0, matched, mismatches


def is_solution_stale(solution: dict[str, Any], current_version: str | None = None) -> tuple[bool, str | None]:
    status = str(solution.get("status") or "").lower()
    if status in ("stale", "rejected"):
        return True, f"solution marked {status}"
    accepted = int(solution.get("accepted_count") or 0)
    rejected = int(solution.get("rejected_count") or 0)
    if rejected >= 2:
        return True, "rejected by multiple developers"
    if rejected > accepted and rejected >= 1:
        return True, "negative net developer feedback"
    compat, reason = versions_compatible(solution.get("framework_version"), current_version)
    if not compat:
        return True, reason
    return False, None


def is_solution_trusted(solution: dict[str, Any]) -> tuple[bool, str | None]:
    recovery = str(solution.get("recovery") or "").strip()
    if not recovery:
        return False, "missing recovery evidence"
    status = str(solution.get("status") or "").lower()
    if status in ("unverified_patch", "unverified", "rejected", "stale"):
        return False, f"status {status} is not trusted"
    patch_diff = str(solution.get("patch_diff") or "").strip()
    level = str(solution.get("verification_level") or "operator_reported").lower()
    if patch_diff and level != "behaviorally_verified":
        return False, f"patch verification_level {level!r} is not behaviorally_verified"
    if status not in ("verified", "operator_verified", "candidate"):
        return False, f"unsupported status {status!r}"
    if patch_diff and status != "verified":
        return False, "unverified patch cannot be promoted to trusted knowledge"
    return True, None


def _tokens(*parts: Any) -> set[str]:
    joined = " ".join(str(p or "") for p in parts).lower()
    return {tok for tok in _NON_TOKEN.split(joined) if len(tok) >= 2}


def rerank_solutions(
    solutions: list[dict[str, Any]],
    context: dict[str, Any] | None = None,
    current_version: str | None = None,
    include_stale: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    ctx = dict(context or {})
    if current_version and not ctx.get("framework_version"):
        ctx["framework_version"] = current_version
    excluded = {
        "unverified": 0,
        "stale": 0,
        "version_mismatch": 0,
        "precondition_mismatch": 0,
    }
    query_tokens = _tokens(
        ctx.get("service"), ctx.get("operation"), ctx.get("pattern"),
        ctx.get("exception_type"), ctx.get("cause"), ctx.get("knowledge_id"),
    )
    ranked: list[dict[str, Any]] = []
    max_updated = max((int(s.get("updated_ms") or 0) for s in solutions), default=1) or 1

    for sol in solutions:
        compat, ver_reason = versions_compatible(sol.get("framework_version"), current_version or ctx.get("framework_version"))
        if not compat:
            excluded["version_mismatch"] += 1
            if not include_stale:
                continue

        stale, stale_reason = is_solution_stale(sol, current_version or ctx.get("framework_version"))
        if stale and compat:
            excluded["stale"] += 1
            if not include_stale:
                continue

        trusted, trust_reason = is_solution_trusted(sol)
        if not trusted:
            excluded["unverified"] += 1
            continue

        pre_ok, matched_keys, mismatches = preconditions_match(sol.get("preconditions"), ctx)
        if not pre_ok:
            excluded["precondition_mismatch"] += 1
            continue

        score = 3.0 if sol.get("verification_level") == "behaviorally_verified" else 1.5
        if ctx.get("fingerprint") and sol.get("fingerprint") == ctx.get("fingerprint"):
            score += 3.0
        if ctx.get("signature") and sol.get("signature") == ctx.get("signature"):
            score += 2.0
        if ctx.get("service") and str(sol.get("service") or "").lower() == str(ctx.get("service") or "").lower():
            score += 1.0
        if ctx.get("operation") and str(sol.get("operation") or "").lower() == str(ctx.get("operation") or "").lower():
            score += 1.0
        if ctx.get("pattern") and str(sol.get("pattern") or "").lower() == str(ctx.get("pattern") or "").lower():
            score += 0.75
        score += 0.5 * len(matched_keys)

        accepted = int(sol.get("accepted_count") or 0)
        rejected = int(sol.get("rejected_count") or 0)
        score += min(2.0, 0.5 * accepted) - (1.5 * rejected)

        if query_tokens:
            sol_tokens = _tokens(
                sol.get("service"), sol.get("operation"), sol.get("pattern"),
                sol.get("cause"), sol.get("action"),
            )
            overlap = len(query_tokens & sol_tokens) / len(query_tokens)
            score += round(1.5 * overlap, 4)

        score += 0.25 * (int(sol.get("updated_ms") or 0) / max_updated)
        if stale or not compat:
            score -= 5.0

        ranked.append({
            **sol,
            "score": round(score, 4),
            "matched_preconditions": matched_keys,
            "stale": stale or not compat,
            "stale_reason": ver_reason or stale_reason,
            "trust_reason": trust_reason,
        })

    if query_tokens and len(ranked) > 1:
        # Rank only the trusted, compatible, workspace-scoped shortlist. A rare term
        # in an excluded solution must not affect another solution's rank.
        from collections import Counter
        from math import log1p

        docs = [Counter(_NON_TOKEN.split(" ".join(str(row.get(field) or "")[:512]
                for field in ("service","operation","pattern","cause","action","recovery")).lower()))
                for row in ranked]
        frequency = Counter(term for doc in docs for term in doc)
        lengths = [sum(doc.values()) for doc in docs]
        avg_length = sum(lengths) / len(docs) or 1
        for index, row in enumerate(ranked):
            norm = 1.2 * (.25 + .75 * lengths[index] / avg_length)
            row["structured_score"] = row["score"]
            row["bm25"] = round(sum(log1p((len(docs)-frequency[word]+.5)/(frequency[word]+.5))
                          * docs[index][word]*2.2/(docs[index][word]+norm)
                          for word in sorted(query_tokens.intersection(docs[index]))), 6)
            row["fusion"] = 0.0
        for field in ("structured_score","bm25"):
            values = sorted({row[field] for row in ranked if row[field]>0},reverse=True)
            ranks = {value:index+1 for index,value in enumerate(values)}
            for row in ranked:
                if row[field] > 0:
                    row["fusion"] += 1/(60+ranks[row[field]])
        for row in ranked:
            # Preserve strong exact fingerprint and compatibility distinctions.
            row["score"] = round(row["score"] + 20 * row["fusion"], 6)

    ranked.sort(key=lambda item: (-float(item["score"]), -int(item.get("updated_ms") or 0), str(item.get("solution_id") or "")))
    return ranked, excluded
