"""Render local datafiles, never contact a remote service."""
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPAN_FIELDS = {
    "Timestamp": "String", "TraceId": "String", "SpanId": "String",
    "ParentSpanId": "String", "SpanName": "String", "SpanKind": "String",
    "ServiceName": "String", "ScopeName": "String", "ScopeVersion": "String",
    "Duration": "UInt64", "StatusCode": "String",
    **{name+"Json": "String" for name in ("ResourceAttributes", "SpanAttributes",
       "EventsTimestamp", "EventsName", "EventsAttributes", "LinksTraceId", "LinksSpanId", "LinksAttributes")},
}
SIGNAL_FIELDS = dict(Recorded="String", Service="String", Revision="String", Trace="String",
                     Span="String", Signal="String", Label="String", Severity="UInt8",
                     Reading="Float64", Fingerprint="String")


def schema(fields, sort, days):
    columns = {"Workspace": "String", "EventTime": "DateTime", **fields}
    definitions = ",\n".join(f"    `{key}` {kind} `json:$.{key}`" for key, kind in columns.items())
    return f'''TOKEN tf-render-reader READ
TOKEN tf-render-writer APPEND

SCHEMA >
{definitions}

ENGINE "MergeTree"
ENGINE_PARTITION_KEY "toDate(EventTime)"
ENGINE_SORTING_KEY "Workspace, EventTime, {sort}"
ENGINE_TTL "EventTime + toIntervalDay({days})"
'''


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7, choices=range(1, 366), metavar="1..365")
    args = parser.parse_args()
    folder = ROOT / "tinybird" / "datasources"
    folder.mkdir(exist_ok=True, parents=True)
    for name, fields, sort in [("tf_spans", SPAN_FIELDS, "TraceId, SpanId"), ("tf_signals", SIGNAL_FIELDS, "Service, Trace")]:
        (folder/(name+".datasource")).write_text(schema(fields, sort, args.days))
