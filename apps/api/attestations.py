"""Workspace-specific offline verifier receipts. The API cannot mint verification by user action."""
import hashlib
import hmac
import json
import os
import re
import time


def canonical(fields):
    return json.dumps(fields, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def proof(key, workspace, incident, revision, image, resolution, runs, issued):
    if not (re.fullmatch(r"[a-f0-9]{40}", revision) and re.fullmatch(r"sha256:[a-f0-9]{64}", image)
            and type(issued) is int and re.fullmatch("[a-f0-9]{64}", runs)):
        raise ValueError("Invalid verification target")
    if len(key.encode()) < 32:
        raise ValueError("No signing key")
    # Sign the whole report, not just a caller-supplied status or solution name.
    evidence = dict(workspace=workspace, incident=incident, revision=revision, image=image,
                    resolution=resolution, runs=runs, issued=issued, version=1)
    return hmac.new(key.encode(), canonical(evidence), "sha256").hexdigest()


def check(workspace, incident, resolution):
    receipt = resolution.pop("receipt", None)
    if resolution.get("verification_level") != "behaviorally_verified":
        return receipt is None
    if not receipt or not (resolution.get("patch_diff") or "").strip():
        return False
    try:
        expected = proof(os.environ.get("TRACEFORGE_VERIFIER_SECRET", ""), workspace, incident,
                         receipt["revision"], receipt["image"], resolution, receipt["runs"], receipt["issued"])
        return (0 <= time.time() - receipt["issued"] <= 86400 and
                hmac.compare_digest(expected.encode(), receipt["signature"].encode()))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
