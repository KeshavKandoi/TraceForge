"""Bounded local OTLP, trace analysis, and dashboard ASGI workload. No external URLs."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import math
import os
import resource
import secrets
import sys
import time
import tempfile
import threading
import random

import httpx
from fastapi.testclient import TestClient

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"apps/api"),str(ROOT/"tests"),str(ROOT)]
from test_signals import packet
from test_tinybird import spans


def traffic(client, headers, mode, seconds, workers=8):
    """Each client waits for its previous request. Simulate paced dashboard readers and exporters."""
    samples=defaultdict(list)
    results=Counter()
    begin=time.monotonic()
    barrier=threading.Barrier(workers+1, timeout=8)
    memory=[]
    cpu=time.process_time()
    def run(i):
        rand=random.Random(i)
        barrier.wait()
        count=0
        while time.monotonic()-begin < seconds:
            kind=("traces","logs","metrics")[i%3]
            if i < 4:
                payload=spans() if kind=="traces" else packet(kind)
                request=("POST","/v1/"+kind,dict(headers=headers,content=payload))
            elif i < 6:
                kind="investigation"
                request=("GET","/api/v1/traces/"+"61"*16,{})
            else:
                kind="dashboard"
                request=("GET",("/api/v1/overview","/api/v1/traces","/api/v1/signals","/api/v1/services/graph")[count%4],{})
            start=time.monotonic()
            outcome=0
            try:
                response=client.request(request[0],request[1],**request[2])
                outcome=response.status_code
                if outcome==200 and kind=="investigation" and not response.json()["spans"]:
                    outcome=599
            except (httpx.HTTPError,TimeoutError):
                outcome=598
            samples[kind].append((time.monotonic()-start)*1000)
            results[kind,str(outcome)]+=1
            count+=1
            if seconds > 300:
                delay = 120 if i < 4 else 300
                time.sleep(min(delay, max(0, seconds - (time.monotonic() - begin))))
            else:
                time.sleep(rand.uniform(.17,.34) if i<4 else rand.uniform(.26,.5))
    depths=[]
    def peak():
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*(1 if sys.platform=="darwin" else 1024)
    def rss():
        if Path("/proc/self/statm").exists():
            return int(Path("/proc/self/statm").read_text().split()[1])*os.sysconf("SC_PAGE_SIZE")
        # Cumulative high-water marks on Darwin. Do not inspect other processes.
        return peak()
    with ThreadPoolExecutor(workers) as pool:
        tasks=[pool.submit(run,i) for i in range(workers)]
        barrier.wait()
        while not all(t.done() for t in tasks):
            memory.append(rss())
            store = getattr(client.app.state, "tinybird", None)
            if store:
                depths.append((store.batches, len(store.flights), store.buffered_bytes))
            time.sleep(1)
        for task in tasks:
            task.result()
    elapsed=time.monotonic()-begin
    def summarize(values):
        values.sort()
        return dict(n=len(values),latency_ms={str(p):round(values[math.ceil(len(values)*p/1000)-1],3)
                                            for p in (500,950,990,995)})
    return dict(rss_sampling="current RSS" if sys.platform.startswith("linux") else "peak RSS to date",scope=mode,workers=workers,wall_seconds=elapsed,cpu_s=time.process_time()-cpu,
                peak_batches=max((d[0] for d in depths), default=0),
                peak_flights=max((d[1] for d in depths), default=0),
                peak_buffered_bytes=max((d[2] for d in depths), default=0),
                total=sum(results.values()),requests_s=sum(results.values())/elapsed,
                warm_rss_bytes=memory[min(10,len(memory)-1)], final_rss_bytes=memory[-1],rss_history=memory,
                max_rss_bytes=peak(),statuses={k+"_"+v:n for (k,v),n in results.items()},
                operations={name:summarize(series) for name,series in samples.items()})


def embedded(seconds):
    import chdb
    import tinybird_store as tb
    import main
    from tinybird_schema import SPAN_FIELDS, SIGNAL_FIELDS
    from urllib.parse import parse_qs
    import asyncio

    for key in list(os.environ):
        if key.startswith(("TINYBIRD_", "CLICKHOUSE_", "TRACEFORGE_", "TELEMETRY_")) or key in ("DATABASE_URL","HTTP_PROXY","HTTPS_PROXY","ALL_PROXY"):
            os.environ.pop(key)
    os.environ["NO_PROXY"]="*"
    with tempfile.TemporaryDirectory() as folder,chdb.session.Session() as db:
        for source,fields in [(tb.TRACES,SPAN_FIELDS),(tb.SIGNALS,SIGNAL_FIELDS)]:
            columns=", ".join(k+" "+v for k,v in fields.items())
            db.query(f"CREATE TABLE {source} (Workspace String, EventTime DateTime, {columns}) ENGINE=Memory")
        os.environ.update(TELEMETRY_STORAGE_BACKEND="tinybird",TRACEFORGE_MODE="lite",
            TRACEFORGE_TOKEN=secrets.token_hex(32),TRACEFORGE_INGESTION_KEY=secrets.token_hex(32),
            TRACEFORGE_MULTI_USER="0", TINYBIRD_READ_TOKEN="mock-reader",TINYBIRD_WRITE_TOKEN="mock-writer",
            TINYBIRD_BATCH_MS="250",TINYBIRD_STATE_DIR=folder,TINYBIRD_CACHE_SECONDS="120" if seconds > 300 else "15")
        headers={"authorization":"Bearer "+os.environ["TRACEFORGE_INGESTION_KEY"],"content-type":"application/x-protobuf"}
        def perform(request):
            if request.url.path.endswith("events"):
                source=request.url.params["name"]
                assert source in (tb.TRACES,tb.SIGNALS)
                records=request.content.splitlines()
                db.query("INSERT INTO "+source+" FORMAT JSONEachRow\n"+request.content.decode())
                return httpx.Response(200,json={"successful_rows":len(records)})
            query=parse_qs(request.content.decode())["q"][0]
            return httpx.Response(200,json=json.loads(str(db.query(query))))
        gate=asyncio.Lock()
        async def respond(request):
            await asyncio.sleep(.015)
            async with gate:
                return await asyncio.to_thread(perform,request)
        with TestClient(main.app) as client:
            client.headers["authorization"]="Bearer "+os.environ["TRACEFORGE_TOKEN"]
            main.app.state.client=httpx.AsyncClient(transport=httpx.MockTransport(respond))
            check=client.post("/v1/traces",headers=headers,content=spans())
            check.raise_for_status()
            client.get("/api/v1/traces/"+"61"*16).raise_for_status()
            report=traffic(client,headers,"ASGI + embedded SQL, synthetic HTTP, local SQLite, no cloud",seconds)
            report["usage"]=main.app.state.tinybird.report()
            print(json.dumps(report,indent=2))


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int,choices=range(10,7201),default=90,metavar="10..7200")
    embedded(parser.parse_args().seconds)
