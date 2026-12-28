# Investigation architecture

```mermaid
flowchart TD
    App[OTLP HTTP] -->|workspace credential| API
    API -->|Standard traces| Collector
    Collector --> CH[(ClickHouse)]
    API -->|Lite traces and both modes of signals| CH
    UI[Next.js workspace] -->|session or preview token| API
    API -->|scoped parameters| CH
    API -->|incident state and deployments| PG[(PostgreSQL)]
    API -->|optional exact revision| GitHub
    API -->|optional checklist IDs| Provider
    Review[Developer review] --> Fixture[Local verification runner]
```

The API remains stateless for signal storage, with per-process admission limits. Trace writes use the existing sampling, attribution and collector paths. Signal writes share their admission semaphore. Source analysis runs on bounded files, with no checkout or repository execution in FastAPI. Verification is a separate CLI. A disabled provider or unavailable signal store leaves the trace detail route usable.

See [telemetry](TELEMETRY_CORRELATION.md), [hypotheses](TEMPORAL_EVIDENCE_GRAPH.md), [incidents](CONTINUOUS_LEARNING.md), [repository access](GITHUB_INTEGRATION.md), [repairs](PATCH_GENERATION.md) and [validation](VALIDATION_REPORT.md).
