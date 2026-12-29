# Tinybird backend · Hong Kong

The new path uses authenticated direct OTLP ingestion on the existing API. The API owns two separate server-side tokens. Neither is an OTLP key or a browser credential. The Tinybird workspace is selected by those tokens. Each TraceForge workspace is independently selected by server authorization. Do not hand out the backing read token to workspace users.

## Operator commands after explicit release approval

Use a clean, dedicated Tinybird CLI profile. Check both workspace and regional host in the login output. Stop if either differs. These commands target the requested production workspace. Deployment creates or changes data sources and requires explicit approval. The audit did not run them.

```sh
cd tinybird
tb login --host https://api.ap-east-1.aws.tinybird.co --workspace traceforge_prod
tb deploy
```

Deploy only the two reviewed .datasource files. This repository has no local data generator or automatic propagation into cloud storage on startup. To change physical retention, run `python scripts/tinybird_schema.py --days 7` from repository root, review the datafile diff, and use the same deployment procedure after approval. Align the API retention variable and the engine TTL. The former is a read cutoff and the latter removes stored events asynchronously. Expiring rows takes time. Actual storage, quarantine rows and provider billing must be checked in the organization console.

Create a backend read token scoped to DATASOURCES:READ on tf_spans and tf_signals plus any Query API access your workspace requires. Create a separate append token restricted to DATASOURCES:APPEND on both. Use no admin token at runtime. Workspace-scoped API access to raw SQL may require additional permissions. Verify with a disposable workspace before rollout. Never place either secret in a browser build or dashboard URL.

## Render API, Singapore

Use the existing API Dockerfile from apps/api. A single process is assumed. Set the following in Render's private environment editor. Replace all angle-bracket values, keep existing authentication secrets, and leave optional GitHub, AI and local verifier credentials disabled unless separately configured.

```dotenv
TELEMETRY_STORAGE_BACKEND=tinybird
TINYBIRD_API_URL=https://api.ap-east-1.aws.tinybird.co
TINYBIRD_READ_TOKEN=<read token for both sources>
TINYBIRD_WRITE_TOKEN=<append only token for both sources>
TELEMETRY_RETENTION_DAYS=7
TINYBIRD_DAILY_REQUEST_LIMIT=900
TINYBIRD_CACHE_SECONDS=120
TINYBIRD_BATCH_MS=150
TRACEFORGE_MODE=lite
TRACEFORGE_MULTI_USER=1
TRACEFORGE_LOW_MEMORY_MODE=1
TRACEFORGE_RCA_ENGINE=graph
TRACEFORGE_SAMPLING_RATIO=1
TRACEFORGE_TOKEN=<private, separate random value of at least 32 characters>
TRACEFORGE_INGESTION_KEY=<private, different random value of at least 32 characters>
DATABASE_URL=<existing TLS PostgreSQL connection string for accounts and Intelligence>
```

TRACEFORGE_MODE is optional in this configuration because tinybird forces native OTLP decoding. In single-user mode use TRACEFORGE_MULTI_USER=0 and omit DATABASE_URL if you do not need account or incident history. Keep existing PostgreSQL for multi-user installations. Changing provider switches future writes and reads immediately. Existing ClickHouse history is not migrated. There is no dual write, collector, Prometheus, Redis, local database daemon or local Mac requirement on this path. The dashboard derives its service metrics from retained spans.

The following API variables may be removed for Tinybird only.

```text
CLICKHOUSE_DATABASE
CLICKHOUSE_READER_PASSWORD
CLICKHOUSE_READER_USER
CLICKHOUSE_URL
CLICKHOUSE_WRITER_PASSWORD
CLICKHOUSE_WRITER_USER
TRACEFORGE_COLLECTOR_URL
PROMETHEUS_URL
```

Remove Compose-only ClickHouse administrator variables from Render as well. Preserve the original ClickHouse configuration in its secure operator store for rollback. With the backend omitted or clickhouse, existing Standard and Lite compose stacks retain their original roles. For a separate authorized Tinybird-only setup use `docker compose -f docker-compose.tinybird.yml up api`. No ClickHouse interpolation or migration runs in this profile.

## Web and instrumentation

Keep TRACEFORGE_API_URL pointing at your hosted **TraceForge API**, and existing session settings. Set NEXT_PUBLIC_TELEMETRY_STORAGE_BACKEND=tinybird on Vercel before a reviewed web build for slower automatic refresh. Set the SDK OTLP HTTP base URL to the API origin. Use /v1/traces, /v1/logs and /v1/metrics with Authorization Bearer ingestion credential and uncompressed application/x-protobuf. Never point the SDK at Tinybird. Export supported signals in batches, size to fit the API admission limits, and use a long metric export interval. Lower retained volume using deterministic trace sampling when appropriate.

Use /health/live for Render process health. /health/ready issues a cached storage read. /health/ingestion checks reader availability and last actual acknowledgement. It does not claim append access without an acknowledged write. GET /api/v1/storage/usage requires workspace authorization. The integration screen shows the remaining local budget. Verify readiness, send a fresh exception with an identified trace and inspect the corresponding dashboard trace and signals in the same workspace. Verify that a different workspace sees no data.

## Free plan envelope

[Tinybird Free](https://www.tinybird.co/docs/forward/pricing/free) lists 1,000 requests per organization per day, 10 GB storage, 0.25 vCPU with a 3x burst and one thread per query. [Limits](https://www.tinybird.co/docs/forward/pricing/limits) are organization-wide. The adapter conservatively charges every HTTP attempt including writes, retries and probes. No paid tier or AI subscription is required. This can halt successful ingestion before provider billing limits. With a budget of 900, even one unbatched request every minute can exhaust the process allowance in 15 hours. Retention is not a byte quota. Inspect usage before enabling continuous export.

The process-local counter resets on restart or UTC day boundary. Separate instances, other clients and restarts are invisible to it. A workspace limit cannot bypass the shared limit. Identical concurrent queries share one request and short-lived results use a bounded tenant-keyed cache. Recent inserts become visible after cache expiry. Errors fail closed. Rate limits and connectivity have bounded retries. Network timeouts after an uncertain write can still cause duplicate exporter retries. Traces collapse by workspace, trace and span. Counter samples can repeat. A fixed quota cannot sustain arbitrary traffic. No live requests, billing checks or schema deployments were authorized.

Tinybird contracts used here: [Events](https://www.tinybird.co/docs/api-reference/events-api), [queries](https://www.tinybird.co/docs/api-reference/query-api), [data files](https://www.tinybird.co/docs/forward/dev-reference/datafiles/datasource-files), [CLI login](https://www.tinybird.co/docs/forward/dev-reference/commands/tb-login), [deployment](https://www.tinybird.co/docs/forward/dev-reference/commands/tb-deploy).
