# Logs and metrics

Send uncompressed OTLP/HTTP protobuf directly to the API. Use the same workspace ingestion bearer key as traces. Do not put the key in the URL. With an OTLP HTTP exporter set the logs endpoint to /v1/logs and the metrics endpoint to /v1/metrics. The Collector, trace sampling and existing SDK auto-setup can operate independently.

- POST /v1/logs accepts service name, version, event or exception type, numeric severity, timestamp and optional trace/span identifiers. The new signal table omits arbitrary message text, log bodies, custom dimensions and raw stack contents. Use non-sensitive identifiers. A label allowlist cannot recognize every secret.
- POST /v1/metrics accepts gauges, sums and count/sum summaries of histograms and exponential histograms. Series with different attributes are combined. Values are grouped sample statistics. Cumulative counters need independent rate analysis. Histograms lose bucket boundaries and quantiles.
- GET /api/v1/signals accepts severity 0–24 and optional lowercase 32-hex trace_id. The default window is the last hour. Trace view selects same-trace logs plus metrics in service/minute pairs observed in up to 5,000 matching spans. Treat these pairs as temporal associations. Truncation is reported after 100 groups. Use Trace Explorer → Load all levels, expand a group, then open the trace or span. Trace-local exceptions appear in Failure hypotheses.
- Maximum 256 KiB uncompressed request, 1,000 normalized rows per batch, seven-day lookback and five-minute positive skew. Empty time uses receipt time. Seven-day ClickHouse TTL is asynchronous. Unsupported metrics and invalid batches can fail the whole export. Batch compatible types together. Retries can duplicate counts.

Run the SDK smoke application in an isolated exporter environment using the procedure in [testing](TEST_REPORT.md). Logs and metrics use the same service resource as the controlled division failure. Its trace context is local to the SDK probe.
