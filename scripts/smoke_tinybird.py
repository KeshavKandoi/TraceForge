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
    # Report only controlled labels and numbers. The shared ledger can include
    # other processes, so count this client's requests, including retries.
    attempts = 0
    stage = "configuration"
    isolation = "not checked"
    writes_acked = 0
    writes_total = 0

    async def count_attempt(request):
        nonlocal attempts
        attempts += 1

    def set_stage(value):
        nonlocal stage
        stage = value

    def set_isolation(value):
        nonlocal isolation
        isolation = value

    def record_write(acknowledged):
        nonlocal writes_acked, writes_total
        writes_total += 1
        if acknowledged:
            writes_acked += 1

    try:
        await probe(args, count_attempt, set_stage, set_isolation, record_write)
    except Exception as error:
        print(f"FAIL stage={stage} error={type(error).__name__}")
        raise
    finally:
        print(f"Writes acknowledged: {writes_acked}/{writes_total} | Workspace isolation: {isolation} | HTTP attempts: {attempts}")


async def probe(args, count_attempt, set_stage, set_isolation, record_write):
    diagnose = getattr(args, "diagnose_existing", False)
    offline = not (args.read_only or args.approved_write or diagnose)
    if offline:
        os.environ.update(TINYBIRD_READ_TOKEN="offline-reader", TINYBIRD_WRITE_TOKEN="offline-writer")
    elif args.read_only or diagnose:
        if not os.environ.get("TINYBIRD_READ_TOKEN"):
            if not sys.stdin.isatty():
                raise SystemExit("Use a terminal or inject TINYBIRD_READ_TOKEN")
            os.environ["TINYBIRD_READ_TOKEN"] = getpass.getpass("TINYBIRD_READ_TOKEN: ")
        if not os.environ.get("TINYBIRD_WRITE_TOKEN"):
            os.environ["TINYBIRD_WRITE_TOKEN"] = "read-only-unused-" + secrets.token_hex(8)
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
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False,
                                 event_hooks={"request": [count_attempt]}) as client:
        if diagnose:
            await diagnose_existing(store, client, set_stage, set_isolation)
            return
        for source, table, field, count in tables:
            label = "spans" if source == tb.TRACES else "signals"
            set_stage("schema." + label)
            schema = Path(__file__).resolve().parents[1] / "tinybird/datasources" / (source + ".datasource")
            fields = set(re.findall(r"^    `(\w+)`", schema.read_text(), re.M))
            for tenant, marker in tenants.items():
                set_stage("encoding." + label)
                for name, payload in samples(tenant, marker):
                    if name != source:
                        continue
                    row = json.loads(tb.encode_rows(name, payload, tenant))
                    set_stage("schema." + label)
                    if set(row) != fields:
                        raise ValueError("Schema mismatch")
                    set_stage("normalization." + label)
                    if row["Workspace"] != tenant or "spoofed" in json.dumps(row):
                        raise ValueError("Workspace normalization failed")
                    set_stage("marker_encoding." + label)
                    expected = marker if source == tb.TRACES else "tf-smoke-" + marker
                    if row[field] != expected:
                        raise ValueError("Encoded marker mismatch")
                    set_stage("timestamp_encoding." + label)
                    timestamp = row["Timestamp" if source == tb.TRACES else "Recorded"]
                    if row["EventTime"] != timestamp[:19]:
                        raise ValueError("Event timestamp mismatch")
                set_stage("compile." + label)
                sql = f"SELECT {field} AS marker FROM {table} WHERE {field} IN ({{a:String}}, {{b:String}}) LIMIT 4"
                tb.compile_query(sql, dict(a=marker, b=marker), tenant, store.days)
            if not offline:
                set_stage("preflight." + label)
                rows = await store.query(client, f"SELECT {field} FROM {table} LIMIT 0", {}, tenant)
                print(f"preflight.{label} expected=0 actual={len(rows)}")
                if rows != []:
                    raise ValueError("Unexpected preflight output")
        if args.approved_write:
            for index, (tenant, marker) in enumerate(tenants.items(), 1):
                for kind, (source, payload) in zip(("trace", "log", "metric"), samples(tenant, marker), strict=True):
                    stage = f"write.workspace{index}.{kind}"
                    set_stage(stage)
                    acknowledged = False
                    try:
                        acknowledged = await store.write(client, source, payload, tenant) is True
                    finally:
                        record_write(acknowledged)
                        print(stage, "acknowledged=" + ("yes" if acknowledged else "unconfirmed"))
                    if not acknowledged:
                        raise ValueError("Unconfirmed write")
            set_isolation("inconclusive")
            for source, table, field, count in tables:
                label = "spans" if source == tb.TRACES else "signals"
                markers = [value if source == tb.TRACES else "tf-smoke-" + value for value in tenants.values()]
                sql = f"SELECT {field} AS marker FROM {table} WHERE {field} IN ({{a:String}}, {{b:String}}) LIMIT 4"
                for index, (tenant, expected) in enumerate(zip(tenants, markers), 1):
                    check = f"workspace{index}.{label}"
                    set_stage("read." + check)
                    rows = await store.query(client, sql, dict(a=markers[0], b=markers[1]), tenant)
                    matches = sum(row.get("marker") == expected for row in rows)
                    foreign = sum(row.get("marker") == markers[2-index] for row in rows)
                    print(f"{check} expected={count} actual={len(rows)} matching={matches} foreign={foreign}")
                    if foreign:
                        set_isolation("failed")
                        set_stage("workspace_isolation." + check)
                        raise ValueError("Foreign marker")
                    if matches != len(rows):
                        set_stage("marker_comparison." + check)
                        raise ValueError("Unexpected marker")
                    if len(rows) != count:
                        set_stage("row_count." + check)
                        raise ValueError("Incorrect row count")
            set_isolation("passed")
    print("PASS", "offline encoding and SQL" if offline else
          "six rows and isolated reads" if args.approved_write else "both authenticated reads")


async def diagnose_existing(store, client, set_stage, set_isolation):
    """Read-only diagnostic against existing synthetic smoke records without writing."""
    set_stage("diagnose.spans.raw")
    raw_spans_sql = (
        f"SELECT Workspace, TraceId AS marker, "
        f"(toUnixTimestamp(now()) - toUnixTimestamp(EventTime)) AS age_seconds, "
        f"(EventTime >= now() - toIntervalDay({store.days})) AS within_retention "
        f"FROM {tb.TRACES} "
        f"WHERE startsWith(Workspace, 'smoke-') AND ServiceName = 'tf-smoke' AND SpanName = 'probe' "
        f"ORDER BY EventTime DESC LIMIT 20 FORMAT JSON"
    )
    span_rows, _ = await store.send(client, "", query=raw_spans_sql)

    set_stage("diagnose.signals.raw")
    raw_signals_sql = (
        f"SELECT Workspace, Service AS marker, Signal, "
        f"(toUnixTimestamp(now()) - toUnixTimestamp(EventTime)) AS age_seconds, "
        f"(EventTime >= now() - toIntervalDay({store.days})) AS within_retention "
        f"FROM {tb.SIGNALS} "
        f"WHERE startsWith(Workspace, 'smoke-') AND startsWith(Service, 'tf-smoke-') "
        f"ORDER BY EventTime DESC LIMIT 40 FORMAT JSON"
    )
    signal_rows, _ = await store.send(client, "", query=raw_signals_sql)

    spans_retained = sum(bool(r.get("within_retention")) for r in span_rows)
    signals_retained = sum(bool(r.get("within_retention")) for r in signal_rows)
    span_ages = [int(r.get("age_seconds", 0)) for r in span_rows]
    age_info = f"min={min(span_ages)}s max={max(span_ages)}s" if span_ages else "none"
    print(f"raw.spans count={len(span_rows)} within_retention={spans_retained} age={age_info}")
    print(f"raw.signals count={len(signal_rows)} within_retention={signals_retained}")

    if not span_rows:
        set_isolation("inconclusive")
        print("DIAGNOSIS: no existing synthetic spans found matching smoke probe filter.")
        return

    by_ws = {}
    for r in span_rows:
        ws = r.get("Workspace", "")
        if ws and ws not in by_ws:
            by_ws[ws] = r.get("marker", "")
    workspaces = list(by_ws.items())

    total_compiled_spans = 0
    total_compiled_signals = 0
    foreign_hits = 0
    for idx, (ws, marker) in enumerate(workspaces, 1):
        other_marker = workspaces[(idx) % len(workspaces)][1]
        set_stage(f"diagnose.compiled.ws{idx}.spans")
        q_spans = await store.query(
            client,
            "SELECT TraceId AS marker FROM otel_traces WHERE TraceId IN ({a:String}, {b:String}) LIMIT 4",
            {"a": marker, "b": other_marker},
            ws,
        )
        m_spans = sum(r.get("marker") == marker for r in q_spans)
        f_spans = sum(r.get("marker") == other_marker for r in q_spans if other_marker != marker)
        total_compiled_spans += m_spans
        foreign_hits += f_spans

        sig_marker = "tf-smoke-" + marker
        other_sig = "tf-smoke-" + other_marker
        expected_sig_count = sum(1 for r in signal_rows if r.get("Workspace") == ws and r.get("marker") == sig_marker)
        set_stage(f"diagnose.compiled.ws{idx}.signals")
        q_signals = await store.query(
            client,
            "SELECT Service AS marker FROM tf_signals WHERE Service IN ({a:String}, {b:String}) LIMIT 4",
            {"a": sig_marker, "b": other_sig},
            ws,
        )
        m_sigs = sum(r.get("marker") == sig_marker for r in q_signals)
        f_sigs = sum(r.get("marker") == other_sig for r in q_signals if other_sig != sig_marker)
        total_compiled_signals += m_sigs
        foreign_hits += f_sigs
        print(
            f"compiled.ws{idx} spans_matched={m_spans} spans_returned={len(q_spans)} foreign_spans={f_spans} "
            f"| signals_expected={expected_sig_count} signals_matched={m_sigs} signals_returned={len(q_signals)} foreign_signals={f_sigs}"
        )

    set_isolation("failed" if foreign_hits else "passed" if total_compiled_spans == len(span_rows) and len(workspaces) >= 2 else "inconclusive")
    if foreign_hits:
        set_stage("diagnose.isolation")
        raise ValueError("Foreign marker")
    if spans_retained < len(span_rows) or signals_retained < len(signal_rows):
        print("DIAGNOSIS: existing synthetic rows fell outside EventTime retention window.")
    elif total_compiled_spans != len(span_rows) or total_compiled_signals != len(signal_rows):
        print("DIAGNOSIS: compile_query/bind dropped existing visible synthetic rows.")
    else:
        print("DIAGNOSIS: all existing synthetic rows match compile_query, retention, and workspace isolation (prior failure matches delayed post-write visibility).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--read-only", action="store_true")
    mode.add_argument("--diagnose-existing", action="store_true")
    mode.add_argument("--approved-write", choices=["traceforge_prod"])
    try:
        asyncio.run(run(parser.parse_args()))
    except Exception as error:
        sys.exit("Probe failed: " + type(error).__name__ + ". Check scopes, region and schema before retrying.")
