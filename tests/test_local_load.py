"""Opt-in, disposable Lite ingestion benchmark with storage verification."""
import asyncio
import os
import resource
import sys
import statistics
import time

import httpx
import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

import setup_clickhouse as setup
from main import app


def payload(first, count, service):
    packet = ExportTraceServiceRequest()
    group = packet.resource_spans.add()
    group.resource.attributes.add(key="service.name").value.string_value = service
    scope = group.scope_spans.add()
    now = time.time_ns()
    for number in range(first, first + count):
        trace, position = divmod(number, 5)
        span = scope.spans.add(
            trace_id=(trace + 1).to_bytes(16, "big"), span_id=(number + 1).to_bytes(8, "big"),
            name="GET /orders", kind=2, start_time_unix_nano=now + position * 10_000,
            end_time_unix_nano=now + 1_000_000 + position * 10_000,
        )
        if position:
            span.parent_span_id = (trace * 5 + 1).to_bytes(8, "big")
        if trace % 20 == 0:
            span.status.code = 2
    return packet.SerializeToString()


@pytest.mark.skipif(os.getenv("TRACEFORGE_TEST_LOAD") != "1", reason="Disposable load benchmark is opt-in")
def test_local_load(disposable_clickhouse, monkeypatch):
    admin, url, _, reader, writer = disposable_clickhouse
    setup.apply_migrations(admin, setup.discover(setup.MIGRATIONS))
    for username, password, grants in (
        ("trace_reader", reader, (f"SELECT ON {setup.TABLE}", f"SELECT ON {setup.VIEW}")),
        ("trace_ingest", writer, (f"INSERT ON {setup.TABLE}",)),
    ):
        setup.provision_user(admin, setup.ClickHouse(url, username, password), username, password, grants, "CREATE")
    token, key = "t" * 48, "k" * 48
    settings = {
        "TRACEFORGE_MODE": "lite", "TRACEFORGE_MULTI_USER": "0", "TRACEFORGE_SAMPLING_RATIO": "1",
        "TRACEFORGE_INGESTION_KEY": key, "TRACEFORGE_TOKEN": token, "CLICKHOUSE_URL": url,
        "CLICKHOUSE_READER_PASSWORD": reader, "CLICKHOUSE_WRITER_PASSWORD": writer,
        "CLICKHOUSE_DATABASE": "traceforge", "CLICKHOUSE_READER_USER": "trace_reader",
        "CLICKHOUSE_WRITER_USER": "trace_ingest",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    seconds = int(os.getenv("TRACEFORGE_LOAD_SECONDS", "3"))
    rates = [int(value) for value in os.getenv("TRACEFORGE_LOAD_RATES", "100,500,1000,2500,5000").split(",")]
    assert 1 <= seconds <= 3600 and rates == sorted(set(rates)) and all(0 < rate <= 10000 for rate in rates)
    rounds = asyncio.run(load(rates, seconds, key, token))
    for service, acknowledged in rounds:
        stored = int(admin.execute(
            f"SELECT uniqExact(TraceId, SpanId) FROM {setup.VIEW} WHERE ServiceName = '{service}'",
            "Verify load fixture rows",
        ).strip())
        print(f"{service}: queryable unique spans={stored}, acknowledged={acknowledged}")
        assert stored == acknowledged


async def load(rates, seconds, key, token):
    receipts = []
    next_span = 0
    batch_size = 50
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://local-fixture",
    ) as client:
        headers = {"authorization": f"Bearer {key}", "content-type": "application/x-protobuf"}
        for rate in rates:
            pending = set()
            received, rejected, missed = 0, 0, 0
            latencies = []
            service = f"load-fixture-{rate}"

            async def send(body):
                nonlocal received, rejected
                started = time.monotonic()
                result = await client.post("/v1/traces", headers=headers, content=body)
                latencies.append((time.monotonic() - started) * 1000)
                if result.status_code == 200:
                    received += int(result.headers["X-TraceForge-Stored-Spans"])
                else:
                    rejected += 1

            batch_count = rate * seconds // batch_size
            assert batch_count
            start = time.monotonic()
            cpu = time.process_time()
            for index in range(batch_count):
                delay = start + index * batch_size / rate - time.monotonic()
                await asyncio.sleep(max(0, delay))
                if len(pending) >= 8:
                    missed += 1
                    continue
                task = asyncio.create_task(send(payload(next_span, batch_size, service)))
                next_span += batch_size
                pending.add(task)
                # Retrieve completed results while keeping outstanding work bounded.
                for complete in tuple(pending):
                    if complete.done():
                        complete.result()
                        pending.remove(complete)
            if pending:
                await asyncio.gather(*pending)
            await asyncio.sleep(max(0, start + seconds - time.monotonic()))
            elapsed = time.monotonic() - start
            ordered = sorted(latencies)
            p95 = ordered[int((len(ordered) - 1) * .95)]
            p99 = ordered[int((len(ordered) - 1) * .99)]
            print(f"{service}: offered={batch_count * batch_size / seconds:.0f}/s "
                  f"acknowledged={received / elapsed:.1f}/s p50={statistics.median(ordered):.1f}ms "
                  f"p95={p95:.1f}ms p99={p99:.1f}ms rejected_batches={rejected} "
                  f"unsent_batches={missed} process_cpu={time.process_time() - cpu:.2f}s")
            peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            rss_mib = peak_rss / (1024 ** (2 if sys.platform == "darwin" else 1))
            print(f"{service}: test/API process lifetime peak RSS={rss_mib:.1f} MiB")
            receipts.append((service, received))
            if rejected or missed or p95 > 500:
                print("Stopped ramp at the first rejected or unsent batch, or P95 over 500 ms.")
                break
        recovery = await client.get("/api/v1/traces", params={"limit": 1}, headers={"authorization": f"Bearer {token}"})
        assert recovery.status_code == 200 and recovery.json()["items"]
    return receipts
