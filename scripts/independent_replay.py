"""New isolated fault families for evaluation only. Never train or select a model from these results."""
import asyncio
import contextlib
import gzip
import json
import sqlite3
import time
import random
from evaluate_evidence import compare, overlay, intelligence, evidence


def db_lock():
    with contextlib.closing(sqlite3.connect("file:tf-holdout?mode=memory&cache=shared",uri=True)) as first:
        with contextlib.closing(sqlite3.connect("file:tf-holdout?mode=memory&cache=shared",uri=True)) as second:
            first.execute("CREATE TABLE orders(id integer)")
            first.execute("BEGIN IMMEDIATE")
            try:
                second.execute("INSERT INTO orders VALUES (1)")
            finally:
                first.rollback()


async def deadline():
    await asyncio.wait_for(asyncio.sleep(.04),.003)


def experiment(seed, service, operation, action, fault):
    spans=[]
    rng=random.Random(seed)

    def call(label, parent, method, invoke):
        sid=f"{rng.getrandbits(64):016x}"
        begin=time.time_ns()
        row=dict(span_id=sid,parent_id=parent,service=label,operation=method,failed=False,
                 start_ns=str(begin),kind="Server",exception_observed=False,database_span=label=="stock",
                 link_spans=[],link_traces=[],http_status_class=2)
        spans.append(row)
        try:
            return invoke(sid)
        except (TimeoutError,gzip.BadGzipFile,sqlite3.OperationalError,UnicodeDecodeError) as error:
            row.update(failed=True,exception_observed=True,http_status_class=5,
                       event_names=["exception"],event_attributes=[{"exception.type":type(error).__name__}])
            raise
        finally:
            stop=time.time_ns()
            row.update(end_ns=str(stop),duration_ms=(stop-begin)/1e6)

    def process(sid):
        # A recovered speculative operation leaves a failed child in a successful sibling.
        def fallback(parent):
            try:
                call("fallback-cache",parent,"decode",lambda _:b"\\xff".decode())
            except UnicodeDecodeError:
                return 1
        call("catalog",sid,"lookup",fallback)
        return call("billing",sid,"charge", lambda parent:call(service,parent,operation,lambda _:action()))
    try:
        call("checkout","", "order",process)
    except (TimeoutError,gzip.BadGzipFile,sqlite3.OperationalError) as error:
        if type(error) is not fault:
            raise
    else:
        if fault:
            raise ValueError("Fixture did not reproduce")
    rng.shuffle(spans)
    return dict(spans=spans,expected=[service] if fault else [])


def corpus():
    for i in range(10):
        for service,operation,invoke,error in (
             ("stock","writer",db_lock,sqlite3.OperationalError),
             ("storage","deserialize",lambda:gzip.decompress(b"not-gzip"),gzip.BadGzipFile),
             ("inventory","wait",lambda:asyncio.run(deadline()),TimeoutError),
             ("storage","deserialize",lambda:gzip.decompress(gzip.compress(b"ok")),None)):
            yield experiment(i*137+51,service,operation,invoke,error)


if __name__=="__main__":
    rows = list(corpus())
    results={name:compare(fn,rows) for name,fn in [
        ("graph",lambda rows:intelligence.analyze_graph(rows)["candidate_ranking"]),
        ("local",evidence.rank_v1),("enhanced",evidence.rank_enhanced),("temporal",overlay)]}
    print(json.dumps(dict(scope="Independent local injections, three faults and one recovered control, ten permutations each. No production traffic.",
                          scores=results,records=rows),indent=2))
