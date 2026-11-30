CREATE TABLE IF NOT EXISTS otel_traces_lite (
    Timestamp DateTime64(9, 'UTC'),
    TraceId String,
    SpanId String,
    ParentSpanId String,
    SpanName LowCardinality(String),
    SpanKind LowCardinality(String),
    ServiceName LowCardinality(String),
    ResourceAttributes Map(LowCardinality(String), String),
    ScopeName String,
    ScopeVersion String,
    SpanAttributes Map(LowCardinality(String), String),
    Duration UInt64,
    StatusCode LowCardinality(String),
    `Events.Timestamp` Array(DateTime64(9, 'UTC')),
    `Events.Name` Array(LowCardinality(String)),
    `Events.Attributes` Array(Map(LowCardinality(String), String)),
    `Links.TraceId` Array(String),
    `Links.SpanId` Array(String),
    `Links.Attributes` Array(Map(LowCardinality(String), String)),
    WorkspaceId String MATERIALIZED ResourceAttributes['traceforge.workspace_id'],
    INDEX trace_time Timestamp TYPE minmax GRANULARITY 1
)
ENGINE = ReplacingMergeTree
ORDER BY (WorkspaceId, TraceId, SpanId)
TTL toDateTime(Timestamp) + INTERVAL 7 DAY;

CREATE VIEW IF NOT EXISTS otel_traces_lite_read AS
SELECT *, WorkspaceId FROM otel_traces_lite FINAL;
