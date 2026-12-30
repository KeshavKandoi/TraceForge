"""Tinybird adapter probe. Offline unless an explicit live mode is selected."""
import argparse
import asyncio
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

import httpx
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api"))
import native
import signals
import tinybird_store as tb


def samples(tenant, marker):
    stamp = time.time_ns() - 1_000_000
    trace = bytes.fromhex(marker)
    spans = ExportTraceServiceRequest()
    resource = spans.resource_spans.add()
    resource.resource.attributes.add(key=native.WORKSPACE).value.string_value = "spoofed"
    resource.resource.attributes.add(key="service.name").value.string_value = "tf-smoke"
    resource.scope_spans.add().spans.add(name="probe", kind=2, trace_id=trace,
                                         span_id=secrets.token_bytes(8), start_time_unix_nano=stamp,
                                         end_time_unix_nano=stamp + 1000)
    yield tb.TRACES, native.normalize_traces(spans.SerializeToString(), tenant).payload

    for kind in ("logs", "metrics"):
        message = signals.TYPES[kind]()
        group = getattr(message, "resource_" + kind).add()
        group.resource.attributes.add(key=native.WORKSPACE).value.string_value = "spoofed"
        group.resource.attributes.add(key="service.name").value.string_value = "tf-smoke-" + marker
        scope = getattr(group, "scope_" + kind).add()
        if kind == "logs":
            scope.log_records.add(trace_id=trace, time_unix_nano=stamp, severity_number=9)
        else:
            scope.metrics.add(name="probe").gauge.data_points.add(as_double=1, time_unix_nano=stamp)
        yield tb.SIGNALS, signals.normalize(message.SerializeToString(), kind, tenant)


async def run(args):
    offline = not (args.read_only or args.approved_write)
    if offline:
        os.environ.update(TINYBIRD_READ_TOKEN="offline-reader", TINYBIRD_WRITE_TOKEN="offline-writer")
    else:
        for key in ("TINYBIRD_READ_TOKEN", "TINYBIRD_WRITE_TOKEN"):
            if not os.environ.get(key):
                if not sys.stdin.isatty():
                    raise SystemExit("Use a terminal or inject private tokens")
                os.environ[key] = getpass.getpass(key + ": ")
    os.environ["TINYBIRD_CACHE_SECONDS"] = "0"
    store = tb.Tinybird()
    if store.url != tb.HOST:
        raise ValueError("Unexpected regional host")
    tenants = {"smoke-" + secrets.token_hex(10): secrets.token_hex(16) for _ in range(2)}
    tables = [(tb.TRACES, "otel_traces", "TraceId", 1), (tb.SIGNALS, "tf_signals", "Service", 2)]
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        for source, table, field, count in tables:
            schema = Path(__file__).resolve().parents[1] / "tinybird/datasources" / (source + ".datasource")
            fields = set(re.findall(r"^    `(\w+)`", schema.read_text(), re.M))
            for tenant, marker in tenants.items():
                for name, payload in samples(tenant, marker):
                    if name != source:
                        continue
                    row = json.loads(tb.encode_rows(name, payload, tenant))
                    if set(row) != fields:
                        raise ValueError("Schema mismatch")
                    if row["Workspace"] != tenant or "spoofed" in json.dumps(row):
                        raise ValueError("Workspace normalization failed")
                sql = f"SELECT {field} AS marker FROM {table} LIMIT 4"
                tb.compile_query(sql, {}, tenant, store.days)
            if not offline:
                rows = await store.query(client, f"SELECT {field} FROM {table} LIMIT 0", {}, tenant)
                if rows != []:
                    raise ValueError("Unexpected preflight output")
        if args.approved_write:
            for tenant, marker in tenants.items():
                for source, payload in samples(tenant, marker):
                    await store.write(client, source, payload, tenant)
            for source, table, field, count in tables:
                markers = [value if source == tb.TRACES else "tf-smoke-" + value for value in tenants.values()]
                sql = f"SELECT {field} AS marker FROM {table} WHERE {field} IN ({{a:String}}, {{b:String}}) LIMIT 4"
                for tenant, expected in zip(tenants, markers):
                    rows = await store.query(client, sql, dict(a=markers[0], b=markers[1]), tenant)
                    if [row["marker"] for row in rows] != [expected] * count:
                        raise ValueError("Unexpected row count or cross-workspace result")
    print("PASS", "offline encoding and SQL" if offline else
          "six rows and isolated reads" if args.approved_write else "both authenticated reads",
          "HTTP attempts:", store.report().get("attempts", 0))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--read-only", action="store_true")
    mode.add_argument("--approved-write", choices=["traceforge_prod"])
    try:
        asyncio.run(run(parser.parse_args()))
    except Exception as error:
        sys.exit("Probe failed: " + type(error).__name__ + ". Check scopes, region and schema before retrying.")
