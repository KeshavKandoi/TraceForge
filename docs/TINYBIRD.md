# Tinybird backend · Hong Kong

For TraceForge 2.0 use the [local validation, deployment and rollback checklist](RELEASE_2.md).

Optional TINYBIRD_STATE_DIR enables a private SQLite journal. Create an owned directory with mode 0700 on encrypted persistent storage shared by workers on one host. Normalized telemetry may contain sensitive fields. Drain before changing credentials or destination. The queue retains failed flushes for up to 24 hours with 32 MiB total, 16 MiB per workspace and 2,048 entries. Exporters must retry 503s. Unknown acknowledgements can duplicate rows. Shared daily reservations cover attempts including retries on this volume. Ephemeral hosting loses local state on replacement. Multi-user Tinybird uses the PostgreSQL quota ledger with or without a journal. Single-user quotas are local to the process unless a SQLite directory is configured. See [request consumption](LOCAL_VALIDATION.md).


The new path uses authenticated direct OTLP ingestion on the existing API. The API owns two separate server-side tokens. Neither is an OTLP key or a browser credential. The Tinybird workspace is selected by those tokens. Each TraceForge workspace is independently selected by server authorization. Do not hand out the backing read token to workspace users.

## Operator commands after explicit release approval

Use a clean, dedicated Tinybird CLI profile. Check both workspace and regional host in the login output. Stop if either differs. These commands target the requested production workspace. Deployment creates or changes data sources and requires explicit approval. The audit did not run them.

```sh
cd tinybird
tb login --host https://api.ap-east-1.aws.tinybird.co --workspace traceforge_prod
tb --cloud deploy --check
```

Install the current [Tinybird CLI](https://www.tinybird.co/docs/forward/dev-reference/commands/tb-login) first if tb is absent. Complete browser login. Keep .tinyb private. Confirm Hong Kong, traceforge_prod, and the intended organization in the CLI and console. Stop if the check proposes unrelated changes, drops, backfills, replacements or a shorter TTL on existing data. This directory represents only the two TraceForge sources. Preserve a copy of the previous complete schema and deployment ID before any change.

**Approval gate 1.** After owner approval of that exact plan, from the same tinybird directory run the following. The command auto-promotes to cloud. [CLI workflow](https://www.tinybird.co/docs/forward/development-workflow/examples)

```sh
tb --cloud deploy
cd ..
```

Deploy only the two reviewed .datasource files. This repository has no local data generator or automatic propagation into cloud storage on startup. To change physical retention, run `python scripts/tinybird_schema.py --days 7` from repository root, review the datafile diff, and use the same deployment procedure after approval. Align the API retention variable and the engine TTL. The former is a read cutoff and the latter removes stored events asynchronously. Expiring rows takes time. Actual storage, quarantine rows and provider billing must be checked in the organization console.

### Runtime tokens and smoke checks

In traceforge_prod open **Tokens** and create two static tokens. For each select only tf_spans and tf_signals. Give tf-render-reader DATASOURCES:READ on each. Give tf-render-writer DATASOURCES:APPEND on each. Inspect the four resource-specific grants and copy each secret directly into a password manager. Do not grant wildcard, ADMIN, create, delete, token-management or schema permissions. A 403 calls for a scope and workspace check. The reader can see every TraceForge tenant on these two sources. Only the API should hold it. [Token scopes](https://www.tinybird.co/docs/api-reference/token-api) · [Query API](https://www.tinybird.co/docs/forward/query-data/sql-api)

From repository root with API dependencies installed, use a private terminal and no shell tracing. Leave the two token environment variables unset to receive hidden prompts. The local probe bypasses PostgreSQL and Render. It uses the production adapter, including its OTLP decoders and workspace-specific SQL. Check the token workspace in the console first because tokens determine the destination.

```sh
.venv-tf/bin/python scripts/smoke_tinybird.py
.venv-tf/bin/python scripts/smoke_tinybird.py --read-only
```

The first command checks encoding against the two schemas without network access. The second makes two authenticated zero-row queries. It requires both tokens for adapter startup and uses only the reader. **Approval gate 2.** After approval to append six synthetic records to traceforge_prod, run once.

```sh
.venv-tf/bin/python scripts/smoke_tinybird.py --approved-write traceforge_prod
```

Expect two spans, two logs and two metrics under two random application workspaces. The probe requests both markers under each identity and fails if the other marker appears or an expected record is missing. It checks application filters within one Tinybird workspace. It does not exercise session authentication or separate Tinybird accounts. No rows are explicitly deleted. TTL is seven days plus background cleanup time. Partial writes can survive a failure. Inspect ingestion errors and quarantine before retrying.

## Render API, Singapore

Use the repository root as the Docker build context with `apps/api/Dockerfile.tinybird`. It includes the offline TypeScript parser for source review. Its Docker ignore file restricts build inputs. The smaller `apps/api/Dockerfile` is sufficient for telemetry and Python-only review. A single process is assumed. Set the following in Render's private environment editor. Replace all angle-bracket values, keep existing authentication secrets, and leave optional GitHub, AI and local verifier credentials disabled unless separately configured.

```dotenv
TELEMETRY_STORAGE_BACKEND=tinybird
TINYBIRD_API_URL=https://api.ap-east-1.aws.tinybird.co
TINYBIRD_READ_TOKEN=<read token for both sources>
TINYBIRD_WRITE_TOKEN=<append only token for both sources>
TELEMETRY_RETENTION_DAYS=7
TINYBIRD_DAILY_REQUEST_LIMIT=900
TINYBIRD_WORKSPACE_LIMIT=450
TINYBIRD_WRITE_RESERVE=300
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

Use the workspace ceiling only when it is no larger than the daily ceiling. If reducing the daily ceiling, adjust both variables. TRACEFORGE_MODE is optional in this configuration because tinybird forces native OTLP decoding. In single-user mode use TRACEFORGE_MULTI_USER=0 and omit DATABASE_URL if you do not need account or incident history. Keep existing PostgreSQL for multi-user installations. Changing provider switches future writes and reads immediately. Existing ClickHouse history is not migrated. There is no dual write, collector, Prometheus, Redis, local database daemon or local Mac requirement on this path. The dashboard derives its service metrics from retained spans.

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

Keep TRACEFORGE_API_URL pointing at your hosted **TraceForge API**, and existing session settings. Set NEXT_PUBLIC_TELEMETRY_STORAGE_BACKEND=tinybird on Vercel before a reviewed web build for on-demand refresh by default. Set the SDK OTLP HTTP base URL to the API origin. Use /v1/traces, /v1/logs and /v1/metrics with Authorization Bearer ingestion credential and uncompressed application/x-protobuf. Never point the SDK at Tinybird. Export supported signals in batches, size to fit the API admission limits, and use a long metric export interval. Lower retained volume using deterministic trace sampling when appropriate.

Use /health/live for Render process health. /health/ready issues a cached storage read. /health/ingestion is a process diagnostic in Tinybird mode. Use the authenticated /api/v1/ingestion/status for workspace delivery history. It does not claim append access without an acknowledged write. GET /api/v1/storage/usage requires workspace authorization. The integration screen shows the remaining local budget. Verify readiness, send a fresh exception with an identified trace and inspect the corresponding dashboard trace and signals in the same workspace. Verify that a different workspace sees no data.

## Free plan envelope

[Tinybird Free](https://www.tinybird.co/docs/forward/pricing/free) lists 1,000 requests per organization per day, 10 GB storage, 0.25 vCPU with a 3x burst and one thread per query. [Limits](https://www.tinybird.co/docs/forward/pricing/limits) are organization-wide. The adapter conservatively charges every HTTP attempt including writes, retries and probes. No paid tier or AI subscription is required. This can halt successful ingestion before provider billing limits. With a budget of 900, even one unbatched request every minute can exhaust the process allowance in 15 hours. Retention is not a byte quota. Inspect usage before enabling continuous export.

In account mode one PostgreSQL ledger covers API workers and restarts. Single-user deployments without a persistent journal have a process-local counter. The daily window rolls over at midnight UTC. Other clients are outside this ledger. A workspace limit cannot bypass the shared limit. Identical concurrent queries share one request and short-lived results use a bounded tenant-keyed cache. Recent inserts become visible after cache expiry. Errors fail closed. Rate limits and connectivity have bounded retries. Network timeouts after an uncertain write can still cause duplicate exporter retries. Traces collapse by workspace, trace and span. Counter samples can repeat. A fixed quota cannot sustain arbitrary traffic. No live requests, billing checks or schema deployments were authorized.

Tinybird contracts used here: [Events](https://www.tinybird.co/docs/api-reference/events-api), [queries](https://www.tinybird.co/docs/api-reference/query-api), [data files](https://www.tinybird.co/docs/forward/dev-reference/datafiles/datasource-files), [CLI login](https://www.tinybird.co/docs/forward/dev-reference/commands/tb-login), [deployment](https://www.tinybird.co/docs/forward/dev-reference/commands/tb-deploy).


### Local process limits

The adapter groups only writes to the same source and workspace. It bounds queued normalized bodies at 16 MB, eight batches and 128 payloads. Pressure returns OTLP 429. A 24-second batch deadline includes queueing. An upstream numeric Retry-After pauses requests for up to a day. After a successful acknowledgement, the last 1,024 exact payload hashes are eligible for suppression for 60 seconds. A failed acknowledgement remains retryable. Changed timestamps and partial retries can still create extra signals.

The read cache holds up to 64 serialized responses within 2 MB, with a five-second maximum for empty lists. Trace retention is checked inside the workspace filter and storage TTL applies separately. Use /health/live for routine health checks. /health/ready reads storage and can consume the daily allowance. At 900 attempts/day, one process averages a single attempt every 96 seconds. A continuously open overview fetching five queries every five minutes would consume 1,440 attempts/day before ingestion. On the free plan pause automatic refresh when idle, batch OTLP at the exporter, and monitor actual organization usage. When the web build selects Tinybird, new browsers start with automatic refresh paused. Resume live schedules one poll every 30 minutes. A previously saved live preference takes precedence. Batching only combines requests that overlap in the configured window.

Optional settings are server-side only. Use TRACEFORGE_VERIFIER_SECRET for the trusted verifier and API if signing is needed, plus TRACEFORGE_GITHUB_INSTALLATIONS and TRACEFORGE_GITHUB_WEBHOOK_SECRET for read-only source review and signed deployment tracking. The telemetry path needs none of these credentials. For operational details see [GitHub](GITHUB_INTEGRATION.md) and [isolated checks](PATCH_VERIFICATION.md).

### Free-plan dashboard defaults

Build the web service with `NEXT_PUBLIC_TELEMETRY_STORAGE_BACKEND=tinybird` and keep the read and append tokens on the API only. For new browser sessions the initial view loads once with live refresh paused. The saved pause setting overrides this default. Resuming live schedules thirty-minute refreshes. A five-query view left open continuously at that interval uses at most 240 scheduled calls per day before extra requests and retries. The 900/450 limits cover workers using the same account database. Other clients can consume provider quota outside this ledger.

## Staged cutover and rollback

1. Save the current Render release ID, private environment values and exporter destinations securely. Keep account, session and ingestion secrets stable. Select Singapore, Docker, repository root, Dockerfile ./apps/api/Dockerfile.tinybird and health check /health/live. Use one instance and the existing container command. Render supplies PORT. Stage these settings privately and choose Save only. Wait for separate release approval.
2. After approval, release the reviewed API first. Check /health/ready, send synthetic OTLP with workspace A's ingestion key, then check /health/ingestion and the dashboard in A. Use a separate signed-in workspace B to search for A's exact trace ID and verify zero results. Check B can still see its own trace. Confirm logs, metrics and request budget before redirecting exporters. Pause on 401/403, 429, quarantine, missing data or any tenant leak.
3. On failure pause exporters and disable the affected access path. Restore the previous Render release **and** saved environment and web settings together. Use clickhouse only after restoring valid reader and writer credentials and readiness. With expired credentials keep exporters paused and restore a known-good Tinybird-compatible API release when available. Preserve both sources and PostgreSQL. No automatic history migration occurs. Revoke compromised tokens immediately. Retire unused tokens once the restored service no longer needs them.
4. For schema issues review the previous complete datafiles against the current cloud plan. Require approval before applying a rollback. Avoid dropping sources or shortening TTL. Already expired data cannot be recovered by reverting configuration.

## Investigation options for the constrained API

All settings below are optional. Start with scheduled analysis and additional signal lookups disabled. The reader and writer token permissions above are sufficient for both features.

```dotenv
TRACEFORGE_MONITOR_WORKSPACES=
TRACEFORGE_MONITOR_SECONDS=1800
TRACEFORGE_CORRELATE_SIGNALS=0
```

List up to three existing workspace IDs separated by commas, without spaces, only on a multi-user API with PostgreSQL. Use a single worker. Polling at 1,800 seconds schedules 48 cycles per day per workspace while awake. A cycle can read history and current traces, so count both against the daily allowance. Optional signal correlation adds up to one scoped query per uncached trace investigation. A constrained host may suspend the process between requests. Monitoring can miss incidents during sleep. Signed-in overview refresh also triggers evaluation. Use the log event for two-window burn to configure your own log notifications.

Set `NEXT_PUBLIC_TELEMETRY_STORAGE_BACKEND=tinybird` on the web build. A new browser begins paused. Resuming live schedules thirty-minute refreshes. Explicit stored preferences take precedence. A five-query page at this interval can consume 240 scheduled calls per day before extra exploration and retries. Route liveness to /health/live. Keep authenticated SQL off high-frequency readiness checks.
