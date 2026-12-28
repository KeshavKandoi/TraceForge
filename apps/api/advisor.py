"""An optional model can order predefined diagnostic steps. No free text crosses this boundary."""
import asyncio
from collections import OrderedDict
import json
import os
import re
import time

import httpx

ENDPOINTS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}
# Only fixed vocabulary derived from the failure checklists is eligible.
ACTIONS = {"network.deadline": "compare deadlines", "database.wait": "measure database waits",
           "http.throttle": "inspect request rate", "http.access": "validate access policy",
           "python.division": "inspect zero divisor"}
slots = asyncio.Semaphore(2)
recent = OrderedDict()


def settings(workspace):
    try:
        config = json.loads(os.getenv("TRACEFORGE_ADVISORS", "{}"))[workspace]
        if (config.get("enabled") is True and config["provider"] in ENDPOINTS
                and re.fullmatch(r"[a-zA-Z0-9_./:-]{1,100}", config["model"])
                and re.fullmatch(r"[a-zA-Z0-9_.-]{16,512}", config["key"])):
            return config
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


async def prioritize(client, workspace, rules, consent):
    choices = list(dict.fromkeys(rule for rule in rules if rule in ACTIONS))
    fallback = dict(order=choices, assisted=False)
    config = settings(workspace)
    if not consent or not config or len(choices) < 2 or slots.locked():
        return fallback
    now = time.monotonic()
    last, failures = recent.get(workspace, (-1000, 0))
    if now-last < (300 if failures >= 3 else 60):
        return fallback
    recent[workspace] = (now, failures)
    recent.move_to_end(workspace)
    if len(recent) > 256:
        recent.popitem(last=False)
    # No span names, service identifiers, source, user prose or credentials in model context.
    payload = dict(model=config["model"], max_tokens=96, messages=[
        {"role":"system", "content":'Prioritize diagnostic checks by information gain. Return only JSON {"order":["rule.id"]} containing each supplied ID once.'},
        {"role":"user", "content":json.dumps({key:ACTIONS[key] for key in choices})}])
    if config["provider"] == "openrouter":
        payload["provider"] = {"data_collection":"deny", "zdr":True}
    async with slots:
        try:
            async with asyncio.timeout(5):
                async with client.stream("POST", ENDPOINTS[config["provider"]], json=payload,
                        headers={"Authorization":"Bearer "+config["key"], "Accept-Encoding":"identity"},
                        timeout=4, follow_redirects=False) as response:
                    if response.status_code != 200:
                        raise ValueError
                    buffer = bytearray()
                    async for chunk in response.aiter_bytes(4096):
                        if len(buffer)+len(chunk) > 16384:
                            raise ValueError
                        buffer.extend(chunk)
                    decision = json.loads(json.loads(buffer)["choices"][0]["message"]["content"])
                    if set(decision) != {"order"} or type(decision["order"]) is not list or sorted(decision["order"]) != sorted(choices):
                        raise ValueError
                    recent[workspace] = (now, 0)
                    return dict(order=decision["order"], assisted=True)
        except (ValueError, TypeError, KeyError, IndexError, TimeoutError, httpx.HTTPError, RecursionError):
            recent[workspace] = (now, failures+1)
            return fallback
