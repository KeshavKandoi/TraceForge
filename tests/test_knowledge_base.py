"""Experimental validation and retrieval tests for the failure knowledge base."""
import asyncio
import json
import socket
import sqlite3
import ssl
from concurrent.futures import ThreadPoolExecutor
import time

import knowledge_base as kb


def test_catalog_reproducible_validation_and_counts():
    summary = kb.validate_catalog()
    assert summary["total_entries"] == 35
    assert summary["verified_count"] == 35, [r for r in summary["reports"] if not r["verified"]]
    assert summary["documented_only_count"] == 0
    for entry in kb.CATALOG:
        assert entry["validation_status"] == "experimentally_verified"
        assert entry["trusted_references"]
        assert entry["applicable_frameworks"]
        assert entry["required_evidence"]
        assert entry["contradictory_evidence"]
        assert entry["diagnostic_checks"]
        assert entry["recommended_fixes"]
        assert entry["known_limitations"]


def test_unverified_entries_never_counted_as_verified():
    unverified = kb._entry(
        "unverified.example",
        "Unverified placeholder",
        "code",
        "Should remain documented only if positive fixture fails.",
        [{"framework": "Python", "versions": "3.12", "languages": "python"}],
        ["https://docs.python.org/3/"],
        {"requires_failed": True, "any_exception_in": ["NonExistentError"]},
        {"requires_healthy_forbidden": True},
        [{"step": "Check", "alternative": "None", "verify": "Run"}],
        ["Fix"],
        ["Placeholder"],
        {"failed": False, "exception_types": []},  # Intentionally fails validation!
        {"failed": False, "exception_types": []},
    )
    report = kb.validate_entry(unverified)
    assert report["verified"] is False
    assert unverified["validation_status"] == "documented"


def test_real_executed_fault_scenarios_match_knowledge_base():
    # A missing table produces OperationalError without a deadlock.
    exc_name = ""
    try:
        with sqlite3.connect(":memory:") as conn:
            conn.execute("SELECT * FROM missing_table")
    except sqlite3.OperationalError as exc:
        exc_name = type(exc).__name__
    matches = kb.retrieve({"failed": True, "db_system": "sqlite", "exception_types": [exc_name], "duration_ms": 50})
    assert not any(m.entry_id in ("db.deadlock","db.connection_leak") for m in matches)

    # 2. Real ThreadPoolExecutor TimeoutError on HTTP client
    with ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(time.sleep, 0.03)
        try:
            fut.result(timeout=0.001)
        except TimeoutError as exc:
            t_exc = type(exc).__name__
    http_matches = kb.retrieve({
        "failed": True, "http_client": True, "http_method": "GET",
        "exception_types": [t_exc], "duration_ms": 30,
    })
    assert any(m.entry_id == "http.timeout" for m in http_matches)

    # 3. Real socket ConnectionRefusedError
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    try:
        with socket.create_connection(("127.0.0.1", closed_port), timeout=1):
            pass
    except OSError as exc:
        conn_exc = type(exc).__name__
    conn_matches = kb.retrieve({"failed": True, "http_client": True, "exception_types": [conn_exc], "http_status": None})
    assert any(m.entry_id == "http.connection_failure" for m in conn_matches)

    # 4. Real ZeroDivisionError with stacktrace
    try:
        _ = 1 / 0
    except ZeroDivisionError as exc:
        z_exc = type(exc).__name__
    crash_matches = kb.retrieve({"failed": True, "exception_types": [z_exc], "has_stacktrace": True})
    assert any(m.entry_id == "runtime.service_crash" for m in crash_matches)

    # 5. Real JSONDecodeError missing exception handling
    try:
        json.loads("{bad")
    except json.JSONDecodeError as exc:
        j_exc = type(exc).__name__
    code_matches = kb.retrieve({"failed": True, "exception_types": [j_exc], "has_stacktrace": True})
    assert any(m.entry_id == "code.missing_exception_handling" for m in code_matches)

    # 6. Real asyncio.CancelledError
    async def cancelled_task():
        task = asyncio.create_task(asyncio.sleep(1))
        await asyncio.sleep(0)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError as exc:
            return type(exc).__name__
    c_exc = asyncio.run(cancelled_task())
    async_matches = kb.retrieve({"failed": True, "exception_types": [c_exc], "has_stacktrace": True})
    assert any(m.entry_id == "async.cleanup_failure" for m in async_matches)

    # 7. Real DNS gaierror
    try:
        socket.getaddrinfo("nonexistent.invalid.traceforge.test", 80)
    except socket.gaierror as exc:
        dns_exc = type(exc).__name__
    dns_matches = kb.retrieve({"failed": True, "http_client": True, "exception_types": [dns_exc]})
    assert any(m.entry_id == "dns.failure" for m in dns_matches)

    # 8. Healthy trace returns zero knowledge matches
    assert kb.retrieve({"failed": False, "exception_types": [], "duration_ms": 12}) == []


def test_catalog_ranks_observed_controls_without_hints():
    from pathlib import Path
    from scripts.audit_catalog import evaluate_ranking

    controls = json.loads((Path(__file__).parents[1] / "docs/validation/catalog-controls.json").read_text())
    assert set(controls) == {entry["id"] for entry in kb.CATALOG}
    rows = evaluate_ranking(controls)
    assert all(row["rank"] == 1 and not row["neutral_matches"] for row in rows.values())
    for item in ("deploy.regression", "resilience.retry_storm", "resilience.cascading_failure"):
        assert "runtime.service_crash" not in rows[item]["candidates"]
