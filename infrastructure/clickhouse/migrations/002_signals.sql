CREATE TABLE IF NOT EXISTS tf_signals (
    Workspace String,
    Recorded DateTime64(3, 'UTC'),
    Service LowCardinality(String),
    Revision String,
    Trace String,
    Span String,
    Signal LowCardinality(String),
    Label String,
    Severity UInt8,
    Reading Float64,
    Fingerprint String
) ENGINE = MergeTree
PARTITION BY toDate(Recorded)
ORDER BY (Workspace, Recorded, Service, Trace)
TTL toDateTime(Recorded) + INTERVAL 7 DAY;
