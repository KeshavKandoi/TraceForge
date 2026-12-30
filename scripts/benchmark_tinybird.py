"""Local concurrency and quota exercise with synthetic data and no outbound traffic."""
import asyncio
import json
import os
from pathlib import Path
import sys
import time

import httpx

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "apps/api"), str(root / "tests")]

import signals
from test_signals import packet
import tinybird_store as tb


async def measure():
    os.environ.update(TINYBIRD_API_URL=tb.HOST, TINYBIRD_READ_TOKEN="mock-read",
                      TINYBIRD_WRITE_TOKEN="mock-write", TINYBIRD_BATCH_MS="150",
                      TINYBIRD_CACHE_SECONDS="120", TINYBIRD_DAILY_REQUEST_LIMIT="900",
                      TINYBIRD_WORKSPACE_LIMIT="450")
    store = tb.Tinybird()
    base = json.loads(signals.normalize(packet("logs"), "logs", "a"))
    exported = []
    timings = []

    async def answer(request):
        await asyncio.sleep(.01)
        if request.url.path.endswith("events"):
            exported.extend(json.loads(line)["Trace"] for line in request.content.splitlines())
            return httpx.Response(200, json={"successful_rows": len(request.content.splitlines())})
        return httpx.Response(200, json={"data": [{"n": 1}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        async def timed(operation):
            start = time.perf_counter()
            await operation
            timings.append((time.perf_counter() - start) * 1000)

        start = time.perf_counter()
        cpu = time.process_time()
        for wave in range(4):
            groups = [json.dumps(dict(base, Trace=f"{8*wave+index+1:032x}")).encode() for index in range(8)]
            await asyncio.gather(*(timed(store.write(client, tb.SIGNALS, payload, "a")) for payload in groups))
            await asyncio.gather(*(timed(store.query(client, "SELECT 1 FROM otel_traces LIMIT 1", {}, "a"))
                                   for _ in range(8)))
        if len(set(exported)) != 32 or len(exported) != 32:
            raise ValueError("Missing or duplicated log rows")
        elapsed = time.perf_counter() - start
        timings.sort()
        return dict(delivered_log_rows=len(exported), scope="Mock HTTP, 10 ms response delay, four waves of log batches and identical reads",
                    concurrency=8, operations=len(timings), cpu_seconds=time.process_time()-cpu,
                    operations_per_second=len(timings)/elapsed, usage=store.report(),
                    latency_ms={str(p): timings[(p*len(timings)+99)//100-1] for p in (50, 95, 99)})


if __name__ == "__main__":
    print(json.dumps(asyncio.run(measure()), indent=2))
