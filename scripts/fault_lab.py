"""Bounded, offline fault injection. Controls run the same code paths with corrective conditions."""
import concurrent.futures
from contextlib import closing
import gc
import json
from pathlib import Path
from queue import Empty, Queue
import random
import secrets
import sqlite3
import threading
import time
import tracemalloc
import zlib

ROOT=Path(__file__).resolve().parents[1]


def observe(family, trial, control):
    # Interleave unique IDs, span export order, healthy siblings, nesting and durations.
    rng=random.Random(91251+trial)
    spans=[]
    lock=threading.Lock()
    def call(service, parent, fn):
        with lock:
            key=f"{rng.getrandbits(64):016x}"
            row=dict(span_id=key,parent_id=parent,service=service,operation="execute",failed=False,
                     start_ns=str(time.monotonic_ns()),exception_observed=False,
                     database_span=service=="inventory",kind="Server",link_traces=[],link_spans=[])
            spans.append(row)
        try:
            return fn(key)
        except Exception as error:
            row.update(failed=True,exception_observed=True, event_names=["exception"],
                       event_attributes=[{"exception.type":type(error).__name__}])
            raise
        finally:
            if family=="release" and service=="pricing":
                row["observed_release"]=("b" if control else "c")*40
            row["end_ns"]=str(time.monotonic_ns())
            row["duration_ms"]=(int(row["end_ns"])-int(row["start_ns"]))/1e6

    def lock_contention(_):
        url="file:queue-"+secrets.token_hex(6)+"?mode=memory&cache=shared"
        with closing(sqlite3.connect(url,uri=True,timeout=.05)) as owner:
            with closing(sqlite3.connect(url,uri=True,timeout=.05)) as contender:
                owner.execute("create table stock(id int)")
                owner.execute("begin immediate")
                try:
                    if control:
                        owner.commit()
                    contender.execute("insert into stock values(1)")
                    contender.commit()
                finally:
                    owner.rollback()

    def race(_):
        version=[0]
        barrier=threading.Barrier(2,timeout=1)
        mutex=threading.Lock()
        def increment():
            before=version[0]
            barrier.wait()
            with mutex:
                version[0]=(version[0] if control else before)+1
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            list(ex.map(lambda i:increment(),range(2)))
        if version[0]!=2:
            raise ArithmeticError("lost update")

    def retain(_):
        was_enabled=tracemalloc.is_tracing()
        if not was_enabled:
            tracemalloc.start()
        try:
            retained=[]
            gc.collect()
            before=tracemalloc.get_traced_memory()[0]
            for _ in range(32):
                retained.append(bytearray(8192))
                if control:
                    retained.pop()
            increase=tracemalloc.get_traced_memory()[0]-before
            if increase>200000:
                raise MemoryError("retained allocation threshold")
        finally:
            if not was_enabled:
                tracemalloc.stop()

    def exhaust(_):
        available=Queue(1)
        with closing(sqlite3.connect(":memory:")) as handle:
            available.put(handle)
            lease=available.get()
            if control:
                available.put(lease)
            available.get(timeout=.003).execute("SELECT 1")

    def decompress(_):
        valid=zlib.compress(b"ok")
        zlib.decompress(valid if control else valid[:-1])

    def release(_):
        v1=lambda obj: obj["units"]
        v2=lambda obj: obj["count"]
        before=v1({"units": 1})
        (v1 if control else v2)({"units": before})

    def cascade(sid):
        return call("shipping", sid, lambda parent:call("archive",parent,decompress))

    faults={"cascade": [("warehouse",cascade)],"concurrency":[("counter",race)],
            "memory":[("indexer",retain)],"transaction":[("inventory",lock_contention)],
            "pool":[("sessions",exhaust)],"release":[("pricing",release)],
            "parallel":[("price",release),("decoder",decompress)]}
    def handle(sid):
        def fallback(parent):
            try:
                call("cache",parent,lambda _:int("absent"))
            except ValueError:
                call("replica",parent,lambda _:int("1"))
        call("lookup",sid,fallback)
        call("authentication",sid,lambda _:time.sleep((trial%3+1)/10000))
        errors=[]
        def trigger(pair):
            label,fn=pair
            try:
                call(label,sid,fn)
            except (KeyError,ArithmeticError,MemoryError,Empty,zlib.error,sqlite3.OperationalError) as exc:
                errors.append(type(exc).__name__)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            list(pool.map(trigger,faults[family]))
        if len(errors)!=(0 if control else len(faults[family])):
            raise AssertionError("Fault was not reproduced")
        if errors:
            raise RuntimeError("request failed")

    try:
        call("orders","",lambda parent:call("worker",parent,handle))
    except RuntimeError as error:
        if str(error)!="request failed" or control:
            raise
    rng.shuffle(spans)
    return dict(family=family,trial=trial,spans=spans,expected=[] if control else
                (["archive"] if family=="cascade" else [x for x,_ in faults[family]]))


def produce():
    for family in ("cascade","concurrency","memory","transaction","pool","release","parallel"):
        for trial in range(8):
            for control in (False,True):
                yield observe(family,trial,control)


if __name__ == "__main__":
    file=ROOT/"docs/validation/held-injections.jsonl"
    cases=list(produce())
    file.write_text("".join(json.dumps(item,separators=(",",":"))+"\n" for item in cases))
    print(len(cases))
