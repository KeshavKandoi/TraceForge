from concurrent.futures import ThreadPoolExecutor
import asyncio
import httpx
from fastapi import HTTPException
import pytest
import local_state
import tinybird_store as tb


def journal(tmp_path):
    return local_state.Journal(tmp_path/"private", "destination")


def test_atomic_local_budget_and_restart(tmp_path):
    owners=[journal(tmp_path) for _ in range(3)]
    with ThreadPoolExecutor(6) as workers:
        statuses=list(workers.map(lambda i: owners[i%3].reserve(str(i%2),11,6)[0],range(60)))
    assert sum(statuses)==11
    denied,used,spent=journal(tmp_path).reserve("third",11,6)
    assert not denied and used==11 and spent==0
    with pytest.raises(RuntimeError):
        local_state.Journal(tmp_path/"private","different")

def test_lease_expiry_and_isolated_recovery(tmp_path, monkeypatch):
    clock=[1920000000]
    monkeypatch.setattr(local_state.time,"time",lambda:clock[0])
    first=journal(tmp_path)
    second=journal(tmp_path)
    key,_=first.enqueue("owner-a",tb.SIGNALS,b"same",1)
    job=first.claim(key)
    assert second.claim() is None
    other,_=second.enqueue("owner-b",tb.SIGNALS,b"same",1)
    assert key!=other
    second.finish(second.claim(other),True)
    assert second.enqueue("owner-b",tb.SIGNALS,b"same",1)[1]
    clock[0]+=61
    new=second.claim(key)
    assert new and new[1]=="owner-a" and new[-1]!=job[-1]
    first.finish(job,True)
    second.finish(new,False)
    clock[0]+=16
    assert second.claim(key)
    clock[0]+=86500
    assert not second.claim()
    first.throttle(60)
    assert not second.reserve("tenant",5,5)[0]


def test_durable_dispatch_restart_and_budget(tmp_path,monkeypatch):
    monkeypatch.setenv("TINYBIRD_STATE_DIR",str(tmp_path/"private"))
    monkeypatch.setenv("TINYBIRD_READ_TOKEN","dummy-reader")
    monkeypatch.setenv("TINYBIRD_WRITE_TOKEN","dummy-writer")
    clock=[1920000000]
    monkeypatch.setattr(local_state.time,"time",lambda:clock[0])
    sent=[]
    async def answer(request):
        sent.append(request.content)
        if len(sent)==1:
            return httpx.Response(503)
        return httpx.Response(200,json={"successful_rows":1})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            first=tb.Tinybird()
            with pytest.raises(HTTPException) as failure:
                await first.dispatch(client,"tenant",tb.SIGNALS,b'{"tenant":"tenant"}')
            assert failure.value.status_code==503
            clock[0]+=40
            second=tb.Tinybird()
            assert second.report()["attempts"]==1
            batch=second.journal.claim()
            assert batch and batch[1]=="tenant"
            assert await second.deliver(client,batch)
            assert not second.journal.claim()
            assert sent[0]==sent[1]
            assert await second.dispatch(client,"tenant",tb.SIGNALS,sent[0])
            assert len(sent)==2
            assert tb.Tinybird().report()["attempts"]==2
    asyncio.run(run())


def test_schedule_recovers_without_immediate_repeat(tmp_path, monkeypatch):
    tick=[1950000000]
    monkeypatch.setattr(local_state.time,"time",lambda:tick[0])
    db=journal(tmp_path)
    assert db.schedule("one",300)
    assert not journal(tmp_path).schedule("one",300)
    assert journal(tmp_path).schedule("two",300)
    tick[0]+=301
    assert journal(tmp_path).schedule("one",300)


def test_retry_holdoff_ack_cleanup_and_pressure(tmp_path,monkeypatch):
    clock=[2040000000]
    monkeypatch.setattr(local_state.time,"time",lambda:clock[0])
    db=journal(tmp_path)
    db.throttle(20)
    assert not journal(tmp_path).reserve("x",5,4)[0]
    clock[0]+=30
    assert db.reserve("x",5,4)[0]
    first=db.enqueue("x",tb.SIGNALS,b"row-one",1)[0]
    data=db.claim(first)
    assert data
    db.finish(data,True)
    with db.transaction() as conn:
        assert conn.execute("SELECT payload FROM delivery WHERE id=?",(first,)).fetchone()[0] is None
    chunk=b"a"*8_000_000
    db.enqueue("x",tb.TRACES,chunk,1)
    db.enqueue("x",tb.SIGNALS,chunk,1)
    with pytest.raises(BufferError):
        db.enqueue("x",tb.TRACES,b"new",1)
    assert db.enqueue("y",tb.TRACES,b"fresh",1)
    clock[0]+=86401
    assert not journal(tmp_path).claim()


def test_permanent_and_expired_delivery(tmp_path, monkeypatch):
    clock = [1920000000]
    monkeypatch.setattr(local_state.time, "time", lambda: clock[0])
    store = journal(tmp_path)
    key, _ = store.enqueue("a", tb.SIGNALS, b"rejected", 1)
    store.finish(store.claim(key), False, terminal=True)
    store.enqueue("a", tb.SIGNALS, b"expired", 1)
    clock[0] += 86401
    assert not store.claim()
    with store.transaction() as db:
        counts = dict(db.execute("SELECT name,value FROM setting"))
        assert counts["expired"] == counts["rejected"] == "1"


def test_postgres_worker_replacement(monkeypatch):
    import os
    import subprocess
    import sys
    from telemetry_ledger import Ledger
    if not os.getenv("TF_DISPOSABLE_PG"):
        pytest.skip("Needs disposable PostgreSQL")
    monkeypatch.setenv("DATABASE_URL", os.environ["TF_DISPOSABLE_PG"])
    ledger = Ledger()
    ledger.initialize()
    with ledger.transaction() as db:
        db.execute("TRUNCATE traceforge_allowance, traceforge_receipt")
    child = subprocess.run([sys.executable, "-c",
        "import os, telemetry_ledger as t; t.Ledger().reserve('a',11,7); os._exit(17)"])
    assert child.returncode == 17
    with ThreadPoolExecutor(4) as workers:
        grants = list(workers.map(lambda n: Ledger().reserve(str(n%2),11,7)[0], range(30)))
    assert sum(grants) == 10
    assert Ledger().reserve("a",11,7,False)[1:] == (11,1)
    ledger.throttle(60)
    assert not Ledger().reserve("new",900,450)[0]
    with ledger.transaction() as db:
        db.execute("UPDATE traceforge_allowance SET day=day-1,until_at=now()")
    assert Ledger().reserve("a",11,7) == (True,1,1)
    keys = [b"first", b"second"]
    old, selected = ledger.claim(keys)
    assert selected == keys
    with pytest.raises(HTTPException):
        Ledger().claim(keys)
    with ledger.transaction() as db:
        db.execute("UPDATE traceforge_receipt SET expires=now()")
    valid, claimed = Ledger().claim(keys)
    ledger.finish(old, keys, False)
    ledger.finish(valid, claimed, True)
    assert not Ledger().claim(keys[::-1])[1]
