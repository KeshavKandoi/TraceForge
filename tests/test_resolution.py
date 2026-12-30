import asyncio
import os
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from intelligence_api import create_router, persist
from intelligence import incident_groups
from test_intelligence import feature


@pytest.mark.skipif(not os.getenv("TF_DISPOSABLE_PG"), reason="Only run against disposable PostgreSQL")
def test_operator_resolution(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["TF_DISPOSABLE_PG"])
    events = [feature(10, 300, 1), feature(11, 320, 1)]
    groups = list(incident_groups(events))
    item = asyncio.run(persist("first", groups))[0]
    app = FastAPI()
    app.state.multi_user = True

    async def authorize(request: Request):
        request.state.workspace = "first"

    app.include_router(create_router(authorize, None))
    path = "/api/v1/intelligence/incidents/" + item["id"] + "/state"
    body = dict(state="resolved", resolution=dict(cause="slow query", action="optimize query",
                                                 recovery="latency recovered"))
    with TestClient(app) as client:
        assert client.post(path, json=body).status_code == 200
        assert client.post(path, json=dict(body, state="open")).status_code == 422
        assert client.post(path, json=dict(body, resolution={"cause": "untrusted"})).status_code == 422
        assert asyncio.run(persist("first", []))[0]["resolution"]["method"] == "operator"
        assert not asyncio.run(persist("second", []))
        assert client.post(path, json={"state": "open"}).status_code == 200
        assert asyncio.run(persist("first", []))[0]["resolution"] is None


@pytest.mark.skipif(not os.getenv("TF_DISPOSABLE_PG"), reason="Only use disposable PostgreSQL")
def test_deployment_order(monkeypatch):
    import accounts
    import repository
    monkeypatch.setenv("DATABASE_URL", os.environ["TF_DISPOSABLE_PG"])

    async def run():
        async with accounts.database() as conn:
            first = ("tenant", "org/app", "stage", "2024-01-01T00:00:00Z", 1, "a"*40)
            assert await repository.record(conn, first)
            assert not await repository.record(conn, first)
            assert await repository.record(conn, (*first[:4], 2, "b"*40))
            assert not await repository.record(conn, first)
    asyncio.run(run())


def test_learning_preconditions_version_stale_and_rerank():
    from learning import build_fingerprint, is_solution_stale, rerank_solutions, versions_compatible

    assert versions_compatible("15.5.29", "15.6.0")[0] is True
    assert versions_compatible("14.2.0", "15.5.29")[0] is False
    assert versions_compatible("0.9.1", "0.10.0")[0] is False

    fp = build_fingerprint("checkout", "POST /pay", "Failed traces", "sig-timeout")
    verified = {
        "solution_id": "a" * 24, "fingerprint": fp, "signature": "sig-timeout",
        "service": "checkout", "operation": "POST /pay", "pattern": "Failed traces",
        "cause": "dependency timeout", "action": "adjust timeout", "recovery": "latency recovered",
        "patch_diff": "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-get(u)\n+get(u, timeout=5)",
        "verification_level": "behaviorally_verified", "framework_version": "3.12.1",
        "preconditions": {"service": "checkout", "operation": "POST /pay", "exception_type": "TimeoutError"},
        "accepted_count": 3, "rejected_count": 0, "status": "verified", "updated_ms": 2000,
    }
    unverified_patch = {
        **verified, "solution_id": "b" * 24, "verification_level": "syntax_only", "status": "unverified_patch",
    }
    stale_solution = {
        **verified, "solution_id": "c" * 24, "accepted_count": 0, "rejected_count": 2, "status": "stale",
    }
    wrong_version = {
        **verified, "solution_id": "d" * 24, "framework_version": "2.7.18",
    }
    matching, excluded = rerank_solutions(
        [unverified_patch, stale_solution, wrong_version, verified],
        context={"service": "checkout", "operation": "POST /pay", "pattern": "Failed traces",
                 "signature": "sig-timeout", "exception_type": "TimeoutError", "fingerprint": fp},
        current_version="3.12.13",
    )
    assert [m["solution_id"] for m in matching] == ["a" * 24]
    assert excluded == {"unverified": 1, "stale": 1, "version_mismatch": 1, "precondition_mismatch": 0}
    assert is_solution_stale(stale_solution)[0] is True

    mismatched_ctx, excluded2 = rerank_solutions(
        [verified],
        context={"service": "checkout", "operation": "POST /pay", "exception_type": "ZeroDivisionError"},
        current_version="3.12.13",
    )
    assert mismatched_ctx == []
    assert excluded2["precondition_mismatch"] == 1


@pytest.mark.skipif(not os.getenv("TF_DISPOSABLE_PG"), reason="Only run against disposable PostgreSQL")
def test_continuous_learning_lifecycle_and_retrieval_accuracy(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["TF_DISPOSABLE_PG"])
    events = [feature(10, 300, 1), feature(11, 320, 1)]
    groups = list(incident_groups(events))
    item = asyncio.run(persist("learn-ws-1", groups))[0]
    app = FastAPI()
    app.state.multi_user = True
    current_ws = {"id": "learn-ws-1"}

    async def authorize(request: Request):
        request.state.workspace = current_ws["id"]

    app.include_router(create_router(authorize, None))
    inc_path = f"/api/v1/intelligence/incidents/{item['id']}/state"
    with TestClient(app) as client:
        # Before learning: zero retrieved solutions (Top-1 retrieval = 0.0)
        before = client.get(
            "/api/v1/intelligence/solutions",
            params={"service": item["service"], "operation": item["operation"], "signature": item["signature"]},
        )
        assert before.status_code == 200
        assert before.json()["items"] == []

        # Submit unverified syntax-only patch -> must NOT pollute trusted retrieval
        unverified_res = client.post(inc_path, json={
            "state": "resolved",
            "resolution": {
                "cause": "dependency timeout", "action": "adjust timeout", "recovery": "latency recovered",
                "patch_diff": "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-pass\n+pass",
                "verification_level": "syntax_only", "framework_version": "3.12.1",
            },
        })
        assert unverified_res.status_code == 200
        assert unverified_res.json()["solution_status"] == "unverified_patch"
        unverified_id = unverified_res.json()["solution_id"]
        assert client.post(
            f"/api/v1/intelligence/solutions/{unverified_id}/feedback",
            json={"verdict": "accepted", "recovery": "manual"},
        ).status_code == 422

        after_unverified = client.get(
            "/api/v1/intelligence/solutions",
            params={"service": item["service"], "operation": item["operation"], "signature": item["signature"]},
        ).json()
        assert after_unverified["items"] == []
        assert after_unverified["excluded"]["unverified"] == 1

        # Reopen and resolve with a behaviorally verified patch + version + precondition
        submitted = {
            "state": "resolved",
            "resolution": {
                "cause": "dependency timeout", "action": "adjust timeout", "recovery": "reproduction passed",
                "patch_diff": "--- a/c.py\n+++ b/c.py\n@@ -1 +1 @@\n-requests.get(u)\n+requests.get(u, timeout=5)",
                "verification_level": "behaviorally_verified", "framework_version": "3.12.0",
                "preconditions": {"exception_type": "TimeoutError"},
            },
        }
        # A browser cannot promote a candidate simply by editing the label.
        assert client.post(inc_path, json=submitted).status_code == 422
        from attestations import proof
        from intelligence_api import Resolution
        import time
        issued = int(time.time())
        key = "test-only"*6
        monkeypatch.setenv("TRACEFORGE_VERIFIER_SECRET", key)
        report = Resolution(**submitted["resolution"]).model_dump(exclude={"receipt"})
        rev, image, runs = "b"*40, "sha256:"+"c"*64, "d"*64
        signed = proof(
            key, current_ws["id"], item["id"], rev, image, report, runs, issued)
        submitted["resolution"]["receipt"] = dict(revision=rev, image=image, runs=runs,
                                                   issued=issued, signature=signed)
        verified_res = client.post(inc_path, json=submitted)
        assert verified_res.status_code == 200
        assert verified_res.json()["solution_status"] == "verified"
        verified_id = verified_res.json()["solution_id"]

        # Precondition mismatch excludes it; matching precondition retrieves it at rank 1
        wrong_exc = client.get(
            "/api/v1/intelligence/solutions",
            params={"service": item["service"], "operation": item["operation"], "signature": item["signature"],
                    "exception_type": "KeyError", "framework_version": "3.12.13"},
        ).json()
        assert wrong_exc["items"] == []

        after_verified = client.get(
            "/api/v1/intelligence/solutions",
            params={"service": item["service"], "operation": item["operation"], "signature": item["signature"],
                    "exception_type": "TimeoutError", "framework_version": "3.12.13"},
        ).json()
        assert len(after_verified["items"]) == 1
        assert after_verified["items"][0]["solution_id"] == verified_id

        # Workspace isolation: second workspace cannot see or rate first workspace's solutions
        current_ws["id"] = "learn-ws-2"
        other_ws = client.get("/api/v1/intelligence/solutions").json()
        assert other_ws["items"] == []
        assert client.post(
            f"/api/v1/intelligence/solutions/{verified_id}/feedback",
            json={"verdict": "accepted", "recovery": "cross-tenant"},
        ).status_code == 404

        # Developer rejection marks verified patch stale and excludes it
        current_ws["id"] = "learn-ws-1"
        fb = client.post(
            f"/api/v1/intelligence/solutions/{verified_id}/feedback",
            json={"verdict": "rejected", "recovery": "timeout still occurred under load"},
        )
        assert fb.status_code == 200
        assert fb.json()["status"] == "stale"
        after_reject = client.get(
            "/api/v1/intelligence/solutions",
            params={"service": item["service"], "operation": item["operation"], "signature": item["signature"],
                    "exception_type": "TimeoutError", "framework_version": "3.12.13"},
        ).json()
        assert after_reject["items"] == []
        assert after_reject["excluded"]["stale"] == 1
        # Replaying a still-valid receipt must not erase an intervening rejection.
        replay = client.post(inc_path, json=submitted)
        assert replay.status_code == 409




def test_receipt_is_bound_to_report_workspace_and_incident(monkeypatch):
    import attestations
    import time
    secret = "disposable-test-only-" * 3
    monkeypatch.setenv("TRACEFORGE_VERIFIER_SECRET", secret)
    claim = dict(patch_diff="reviewed diff", verification_level="behaviorally_verified")
    fields = dict(revision="a"*40, image="sha256:"+"d"*64, runs="b"*64, issued=int(time.time()))
    signature = attestations.proof(secret, "first", "item", fields["revision"], fields["image"],
                                   claim, fields["runs"], fields["issued"])
    report = dict(claim, receipt=dict(fields, signature=signature))
    assert attestations.check("first","item",report.copy())
    assert not attestations.check("second","item",report.copy())
    assert not attestations.check("first","other",report.copy())
    assert not attestations.check("first","item",dict(report, patch_diff="substituted"))
    assert not attestations.check("first","item",claim.copy())
    monkeypatch.setattr(time, "time", lambda: fields["issued"] + 90000)
    assert not attestations.check("first","item",report.copy())


@pytest.mark.skipif(not os.getenv("TF_DISPOSABLE_PG"), reason="Only run against disposable PostgreSQL")
def test_one_burn_notice_per_workspace_across_connections(monkeypatch):
    import accounts
    from intelligence_api import initialize_storage,burn_transition
    async def simulate():
        await initialize_storage(accounts.database)
        async def change(team, active):
            async with accounts.database() as db:
                return await burn_transition(db,team,"cart",active)
        assert not await change("new-owner",False)
        results=await asyncio.gather(*(change("new-owner",True) for _ in range(4)))
        assert sum(results)==1
        assert await change("other-owner",True)
        assert not await change("new-owner",True)
        assert await change("new-owner",False)
        assert not await change("new-owner",False)
        assert await change("new-owner",True)
    monkeypatch.setenv("DATABASE_URL",os.environ["TF_DISPOSABLE_PG"])
    asyncio.run(simulate())
