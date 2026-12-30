"""Optional, bounded, evidence-grounded LLM diagnostic adapter. Disabled by default."""
import asyncio
from collections import OrderedDict
import json
import os
import re
import time
from typing import Any

ENDPOINTS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
}

# Fixed vocabulary derived from failure checklists and knowledge base rules.
ACTIONS = {
    "network.deadline": "compare deadlines and client timeouts",
    "database.wait": "measure database pool wait and lock latency",
    "http.throttle": "inspect upstream HTTP 429 rate-limit behavior",
    "http.access": "validate auth/RBAC headers and token expiry",
    "python.division": "inspect zero divisor guards",
    "database.pool.exhausted": "check connection pool max size and unreleased leases",
    "database.connection.leak": "verify connection close/context manager paths",
    "database.slow_query": "inspect query plan and missing indexes",
    "database.n_plus_one": "inspect repeated queries inside loop iterations",
    "database.deadlock": "check lock acquisition order across transactions",
    "http.connection.failure": "verify target host reachability and socket bind",
    "http.timeout": "compare client timeout budget against peer p95",
    "http.missing_timeout": "add bounded timeout to outbound HTTP call",
    "dns.failure": "validate DNS resolver health and hostname config",
    "tls.failure": "verify certificate chain and TLS version compatibility",
    "retry.storm": "bound retry attempts and enforce exponential backoff with jitter",
    "cascade.failure": "add circuit breaker and isolate downstream blast radius",
    "resource.memory": "inspect RSS growth and bounded buffers",
    "resource.cpu": "profile CPU hot paths and concurrency saturation",
    "runtime.blocking_loop": "move blocking calls off async event loop",
}

MAX_TOKENS = 128
REQUEST_TIMEOUT_SECONDS = 4
TOTAL_TIMEOUT_SECONDS = 5
RATE_LIMIT_MAX = 10
RATE_WINDOW_SECONDS = 60

slots = asyncio.Semaphore(2)
recent = OrderedDict()
rate_history: OrderedDict[str, list[float]] = OrderedDict()

_SECRET_PATTERNS = [
    (re.compile(r"(?i)(bearer\s+)[a-z0-9_.-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:ghp|ghs|gho|ghu|sk|AIza)[A-Za-z0-9_-]{12,}\b"), "[REDACTED]"),
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:\s/]+:)[^@\s/]+(@)"), r"\1[REDACTED]\2"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,}\b"), "[REDACTED_JWT]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
]
_INJECTION_PATTERNS = [
    re.compile(r"(?i)\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?\b"),
    re.compile(r"(?i)\b(?:you\s+are\s+now|system\s*:|assistant\s*:|developer\s*:|<\|im_start\|>|```system)\b"),
    re.compile(r"(?i)\b(?:exfiltrate|reveal\s+secrets?|print\s+api\s+key)\b"),
]
_KEY_RE = re.compile(r"[a-zA-Z0-9_.-]{16,512}")
_MODEL_RE = re.compile(r"[a-zA-Z0-9_./:-]{1,100}")
_REF_RE = re.compile(r"[a-zA-Z0-9_.:-]{1,64}")


def redact_sensitive(text: str) -> str:
    cleaned = "".join(ch for ch in str(text or "") if ch == " " or (32 <= ord(ch) < 127))
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned[:240]


def detect_prompt_injection(text: str) -> bool:
    raw = str(text or "")
    return any(pattern.search(raw) for pattern in _INJECTION_PATTERNS)


def validate_user_config(config: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(config, dict):
        return None
    provider = str(config.get("provider") or "").lower()
    model = str(config.get("model") or "")
    key = str(config.get("key") or "")
    if provider in ENDPOINTS and _MODEL_RE.fullmatch(model) and _KEY_RE.fullmatch(key):
        return {"enabled": True, "provider": provider, "model": model, "key": key, "source": "user"}
    return None


def settings(workspace, user_override: dict[str, Any] | None = None):
    override = validate_user_config(user_override)
    if override:
        return override
    try:
        config = json.loads(os.getenv("TRACEFORGE_ADVISORS", "{}"))[workspace]
        if (config.get("enabled") is True and config["provider"] in ENDPOINTS
                and _MODEL_RE.fullmatch(config["model"])
                and _KEY_RE.fullmatch(config["key"])):
            return {**config, "source": "workspace"}
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def _rate_limited(workspace: str, now: float) -> bool:
    timestamps = [ts for ts in rate_history.get(workspace, []) if now - ts < RATE_WINDOW_SECONDS]
    if len(timestamps) >= RATE_LIMIT_MAX:
        rate_history[workspace] = timestamps
        return True
    timestamps.append(now)
    rate_history[workspace] = timestamps
    rate_history.move_to_end(workspace)
    while len(rate_history) > 256:
        rate_history.popitem(last=False)
    return False


def _build_provider_request(config: dict[str, Any], choices: list[str], safe_refs: list[str],
                            summary_hint: str | None = None) -> tuple[str, dict[str, str], dict[str, Any]]:
    provider = config["provider"]
    url = ENDPOINTS[provider]
    system_prompt = (
        "Prioritize TraceForge diagnostic checks by information gain. "
        'Return strictly valid JSON {"order":["rule.id"],"evidence_refs":["ref"],"next_check":"rule.id"} '
        "where order contains every supplied rule.id once and evidence_refs is a subset of supplied refs."
    )
    user_payload: dict[str, Any] = {
        "rules": {key: ACTIONS[key] for key in choices},
        "allowed_evidence_refs": safe_refs[:16],
    }
    if summary_hint:
        user_payload["redacted_context"] = summary_hint

    if provider == "anthropic":
        headers = {
            "x-api-key": config["key"],
            "anthropic-version": "2023-06-01",
            "Accept-Encoding": "identity",
        }
        payload = {
            "model": config["model"],
            "max_tokens": MAX_TOKENS,
            "system": system_prompt,
            "messages": [{"role": "user", "content": json.dumps(user_payload)}],
        }
        return url, headers, payload

    headers = {
        "Authorization": "Bearer " + config["key"],
        "Accept-Encoding": "identity",
    }
    payload = {
        "model": config["model"],
        "max_tokens": MAX_TOKENS,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload)},
        ],
    }
    if provider == "openrouter":
        payload["provider"] = {"data_collection": "deny", "zdr": True}
    return url, headers, payload


def _extract_provider_content(provider: str, parsed: dict[str, Any]) -> str:
    if provider == "anthropic":
        blocks = parsed.get("content") or []
        return str(blocks[0]["text"])
    return str(parsed["choices"][0]["message"]["content"])


async def _call_provider(client, workspace: str, config: dict[str, Any], choices: list[str],
                         safe_refs: list[str], summary_hint: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
    import httpx

    now = time.monotonic()
    last, failures = recent.get(workspace, (-1000, 0))
    if now - last < (300 if failures >= 3 else 60):
        return None, "circuit_breaker_open"
    if _rate_limited(workspace, now):
        return None, "rate_limited"
    recent[workspace] = (now, failures)
    recent.move_to_end(workspace)
    if len(recent) > 256:
        recent.popitem(last=False)

    url, headers, payload = _build_provider_request(config, choices, safe_refs, None)
    async with slots:
        try:
            async with asyncio.timeout(TOTAL_TIMEOUT_SECONDS):
                async with client.stream("POST", url, json=payload, headers=headers,
                                         timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=False) as response:
                    if response.status_code == 429:
                        raise ValueError("provider_rate_limited")
                    if response.status_code != 200:
                        raise ValueError(f"http_{response.status_code}")
                    buffer = bytearray()
                    async for chunk in response.aiter_bytes(4096):
                        if len(buffer) + len(chunk) > 16384:
                            raise ValueError("response_too_large")
                        buffer.extend(chunk)
                    raw_text = _extract_provider_content(config["provider"], json.loads(buffer))
                    decision = json.loads(raw_text)
                    recent[workspace] = (now, 0)
                    return decision, None
        except (ValueError, TypeError, KeyError, IndexError, TimeoutError, httpx.HTTPError, RecursionError) as exc:
            recent[workspace] = (now, failures + 1)
            return None, str(exc) or type(exc).__name__


async def prioritize(client, workspace, rules, consent):
    choices = list(dict.fromkeys(rule for rule in rules if rule in ACTIONS))
    fallback = dict(order=choices, assisted=False)
    config = settings(workspace)
    if not consent or not config or len(choices) < 2 or slots.locked():
        return fallback
    decision, _ = await _call_provider(client, workspace, config, choices, [])
    if not isinstance(decision, dict):
        return fallback
    order = decision.get("order")
    if not isinstance(order, list) or not all(isinstance(x,str) for x in order) or sorted(x for x in order if isinstance(x, str)) != sorted(choices) or len(order) != len(choices):
        return fallback
    return dict(order=order, assisted=True)


async def investigate(
    client,
    workspace: str,
    rules: list[str],
    evidence_refs: list[str],
    consent: bool,
    user_override: dict[str, Any] | None = None,
    raw_summary: str | None = None,
) -> dict[str, Any]:
    choices = list(dict.fromkeys(rule for rule in rules if rule in ACTIONS))
    safe_refs = list(dict.fromkeys(ref for ref in evidence_refs if isinstance(ref, str) and _REF_RE.fullmatch(ref)))
    fallback = {
        "order": choices,
        "evidence_refs": safe_refs[:8],
        "next_check": choices[0] if choices else None,
        "assisted": False,
        "provider": None,
        "fallback_reason": None,
        "redacted": False,
    }
    if not consent:
        return {**fallback, "fallback_reason": "consent_not_granted"}
    config = settings(workspace, user_override=user_override)
    if not config:
        return {**fallback, "fallback_reason": "disabled_or_unconfigured"}
    if not choices:
        return {**fallback, "fallback_reason": "no_supported_rules"}
    if slots.locked():
        return {**fallback, "fallback_reason": "concurrency_limit"}

    redacted = False
    if raw_summary:
        if detect_prompt_injection(raw_summary):
            return {**fallback, "fallback_reason": "prompt_injection_blocked", "redacted": True}
        cleaned = redact_sensitive(raw_summary)
        redacted = cleaned != raw_summary

    # No end-user free text, code or stored recovery instructions cross the provider boundary.
    decision, err = await _call_provider(client, workspace, config, choices, safe_refs, None)
    if not isinstance(decision, dict):
        return {**fallback, "fallback_reason": err or "provider_unavailable", "redacted": redacted}

    order = decision.get("order")
    if not isinstance(order, list) or not all(isinstance(x,str) for x in order) or sorted(x for x in order if isinstance(x, str)) != sorted(choices) or len(order) != len(choices):
        return {**fallback, "fallback_reason": "invalid_order_schema", "redacted": redacted}

    if set(decision) - {"order","evidence_refs","next_check"}:
        return {**fallback, "fallback_reason":"unknown_decision_fields", "redacted":redacted}
    refs = decision.get("evidence_refs", safe_refs[:8])
    allowed_set = set(safe_refs)
    if not isinstance(refs, list) or any(not isinstance(r, str) or r not in allowed_set for r in refs):
        return {**fallback, "fallback_reason": "invalid_evidence_reference", "redacted": redacted}

    next_check = decision.get("next_check", order[0] if order else None)
    if next_check is not None and (not isinstance(next_check,str) or next_check not in choices):
        return {**fallback, "fallback_reason": "invalid_next_check", "redacted": redacted}

    return {
        "order": order,
        "evidence_refs": refs[:8],
        "next_check": next_check,
        "assisted": True,
        "provider": config["provider"],
        "fallback_reason": None,
        "redacted": redacted,
    }

def local_checks(detail, decision):
    """Run read-only diagnostic joins locally. Model output can only select known IDs."""
    by_rule = {}
    for span in detail.get("evidence", [])[:20]:
        ref = span.get("span_id")
        if not isinstance(ref, str) or not re.fullmatch("[0-9a-f]{16}", ref):
            continue
        for check in span.get("checks", [])[:10]:
            rule = check["rule"]
            if rule not in ACTIONS:
                continue
            result = by_rule.setdefault(rule, {"rule": rule, "check": ACTIONS[rule], "span_ids": [],
                                               "support": [], "contradictions": [], "missing": []})
            if ref not in result["span_ids"]:
                result["span_ids"].append(ref)
            for field in ("support", "contradictions", "missing"):
                result[field] = list(dict.fromkeys(result[field]+span.get(field,[])))[:5]
    ordered = [by_rule[key] for key in decision["order"] if key in by_rule]
    selected = decision.get("next_check")
    if selected in by_rule:
        ordered.sort(key=lambda item:item["rule"] != selected)
    return ordered[:8]
