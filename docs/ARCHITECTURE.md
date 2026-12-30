# Investigation architecture

## Temporal analysis and bounded polling

A trace query supplies parent links, failures and a release attribute. The standard graph supplies validated edges, origins, missing parents and cycles. A separate pass follows failed children toward failed parents only for compatible start/end intervals. The model retains handled exceptions, incomplete ancestry and competing explanations as contradictions. It abstains on non-issues, ambiguity and truncation. Optional log joins require a matching trace, exact span, service and error severity. Service-minute metrics describe overlapping conditions. The graph response carries a bounded list of paths, evidence, contrary facts, calls and uncertainty. UI reports show that decision without reordering the established engine.

A full service.version SHA can be correlated with a workspace-bound deployment observed before the trace. The deployment table retains the last success per environment. A missing match is inconclusive. Source review parses pinned blobs with Python ast and the TypeScript compiler without module resolution. Function boundaries, enclosing conditions, exit counts and same-line calls guide the manual diff review. Comparison considers up to 50 files, 4 KiB per hunk excerpt and dependency manifests. Line overlap includes context. A release match cannot prove causation.

Overview extraction supplies RED and SLO panels at no incremental SQL cost. Metrics are based on retained root traces per service. The 99.9% objective applies to a retained window and five-minute subwindow. Burn requires 20 samples in the window and five in the short window, with high rates in both. Budget remaining can be negative. Changes use a median and MAD with bounded cumulative deviations and an adaptive mean. Historical samples, service mix and caps constrain reliability. See [benchmarks](BENCHMARKS.md). Existing dependency maps, incident timelines and polling remain available without external AI.

Background work is opt-in. One lifespan task on a multi-user process walks up to three configured workspaces sequentially through the same cached overview and database gates, at most once per interval. Stop cancels that scheduler. A later observation starts a recurrence when a resolved cluster has a matching signature and a distinct trace set. Burn and recovery notifications use the process log with hashed service handles. Alert deduplication is process-local. PostgreSQL owns incident state. Pausing or restarting polling cannot reconstruct telemetry dropped by sampling or exhausted quotas.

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
