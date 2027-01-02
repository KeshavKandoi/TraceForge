# TraceForge 2.0 release checklist

## Before approval

Use an existing PostgreSQL database for accounts, sessions, incidents, solutions, monitoring, quota and receipt metadata. Tinybird stores spans, supported logs and metrics. Keep seven-day event retention. There is no history migration or dual write.

1. Back up PostgreSQL and record the last working image digest, web revision, environment names, datasource versions and retained TTL. Check available database space, connections, daily API requests and telemetry bytes. Verify the provider region matches the API allowlist.
2. Review the two checked-in files under `tinybird/datasources` and the named reader and writer grants. They use daily partitions. Regenerating locally with `python scripts/tinybird_schema.py --days 7` should leave a clean schema diff. Never run a cloud apply from the startup command.
3. Account startup adds an ingestion version column and initializes `traceforge_allowance` and `traceforge_receipt`. Use an account with access to its own schema and review the additive DDL before deployment.
4. Keep server keys in the hosting secret store. Use different persistent random values for the two API secrets. Rotating the signing secret invalidates every workspace key. Keep the ledger database stable. Exporters use a workspace ingestion credential only.

## Render API

Docker service, repository root as context, `apps/api/Dockerfile.tinybird`, one instance, one worker. Leave the start override empty. Render supplies `PORT`. Use `/health/live` for automatic checks. `/health/ready` exercises storage and can cost an attempt. Check it manually during rollout.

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

Keep `TINYBIRD_STATE_DIR` unset on ephemeral storage. Keep scheduled monitoring and external integrations disabled until their bindings and budget have been reviewed. Do not set ClickHouse or Collector variables for this configuration.

## Vercel web

Select `apps/web` as project root, Next.js, Node 22, lockfile install with `npm ci`, build with `npm run build`, and the framework default output. Use the canonical HTTPS host for the application so the secure session cookie and same-origin POST checks work. Scope these values to the matching deployment environment. Rebuild after changing the public backend flag.

```dotenv
TRACEFORGE_API_URL=https://<api-host>
TRACEFORGE_INGESTION_ENDPOINT=https://<api-host>/v1/traces
TRACEFORGE_MULTI_USER=1
NEXT_PUBLIC_TELEMETRY_STORAGE_BACKEND=tinybird
```

The first URL is an origin without a trailing slash. Omit the local preview token and all database, provider, ingestion-signing and Tinybird secrets from Vercel. The authenticated guide can reveal the current workspace export key to its owner. Copy it into the exporting server's configuration. Never instrument a public browser with it. Rotation immediately revokes the old workspace key. Update every affected exporter.

## Rollout after approval

1. Review the Tinybird datasource diff against the intended workspace. Apply the reviewed datafiles only after confirming provider compatibility, seven-day TTL, token scope and migration effects. Verify that reads and append grants work on both tables.
2. Build from repository root with `docker build -f apps/api/Dockerfile.tinybird -t traceforge-api:2.0 .` or use the corresponding Render Docker build. Deploy the API first. Verify liveness, then readiness and PostgreSQL connectivity. Check deployment logs for startup failures without copying credentials.
3. Run `npm --prefix apps/web run typecheck` and `npm --prefix apps/web run build` with production web settings. Release the reviewed Vercel revision. Sign in with two test workspaces and check that an anonymous session cannot open private data.
4. Send one known trace, linked log and metric using uncompressed HTTP protobuf to the API at `/v1/traces`, `/v1/logs`, `/v1/metrics`. Check authenticated delivery, usage, search, service map, waterfall and linked signals. Verify visibility in the sender workspace and absence in the other. Verify a handled exception, an ambiguous incident, incident state, proposed repair and verification receipt. Check the live provider console for quarantined records, scanned bytes and actual request and storage limits.
5. Rotate a disposable workspace key, confirm the old key receives 401 and reconfigure its exporter. Confirm the second workspace still works. Check allowance continuity after a reviewed restart. Enable regular exporters only when the observed budget fits.

## Delivery and capacity

The 900-attempt UTC allowance includes retries. At defaults, read admission stops at 600 total attempts or 300 attempts for one multi-user workspace. Writes can continue up to 900 globally and 450 per workspace. This is an application ceiling. It cannot account for other clients. A single unbatched export every minute needs 1,440 attempts per day. Batch upstream, limit signal volume and leave live updates paused when idle.

PostgreSQL stores fingerprints, leases and confirmed receipts, not batch bodies. Without the optional persistent SQLite journal, an exporter must retain and retry unacknowledged telemetry. An unacknowledged PostgreSQL claim expires after one minute. Confirmed receipt suppression lasts up to 24 hours. The journal, when selected, uses a separate batch identity and local replay. A lost acknowledgement, partial insert, expired receipt or regrouped export can duplicate telemetry. Span reads collapse trace and span IDs within a workspace. Repeated log and metric rows can affect counts. Permanent rejection needs operator review. No exactly-once guarantee.

The Integrations page reads the current worker's latest workspace delivery status without querying Tinybird. Restart or eviction can show unknown. A report over one hour old is stale. An acknowledgement confirms a batch response, not query visibility. Cached views may lag up to 120 seconds. Routine refresh and the explicit trace verification action have different costs.

## Local release evidence

`python scripts/review_rca.py` replays the existing inspected SDK split with a separate deep copy for each engine. This is a regression check, not a new blind evaluation. The historical freeze and corpus were left intact. Current source edits invalidate the old score lock, so the old locked script should reject changes.

| Ranking | Precision | Recall@1 | F1 | Recall@3 | Control FPR | Abstention |
|---|---:|---:|---:|---:|---:|---:|
| graph | 70.8% | 70.8% | 70.8% | 87.5% | 0.0% | 20.0% |
| local | 75.0% | 75.0% | 75.0% | 100.0% | 0.0% | 20.0% |
| enhanced | 100.0% | 100.0% | 100.0% | 100.0% | 0.0% | 20.0% |
| temporal | 77.8% | 58.3% | 66.7% | 62.5% | 0.0% | 40.0% |
| primary | 75.0% | 37.5% | 50.0% | 37.5% | 0.0% | 60.0% |

Top-one correctness credits an expected service at the first position. There are 24 positive cases and six controls. The graph missed three single failures, three missing-telemetry cases and one failed fallback. Requiring a continuous failed chain from a recorded entry suppresses recovered-child alarms and can miss a real fault with incomplete propagation. Primary selection separately withholds a decision on incomplete traces, ambiguous paths and apparent successful retries. Keep graph as default. The controlled replay is synthetic and local. Independent production labels are outstanding.

The local routine workload simulation used 435 adapter attempts with three workspaces, three tabs each and three injected retry responses. A separate saturation check refused the 901st reservation. This is a policy regression test, not a measured capacity forecast. The API/SQL integration tests use mocked HTTP and embedded SQL. The browser test uses a fixture API. No hosted deployment or billing verification was performed.

The default Dockerfile requires registry, npm and Python package access during a clean build. The disconnected release smoke used an existing local API layer with a matching requirements file and a local Node/TypeScript layer. Repeat the normal clean build in the approved release environment.

## Rollback

Pause exporters and monitoring. Drain persistent queues against the original destination before changing credentials. Restore the prior Vercel release and compatible API image with their saved environment references. Retain new PostgreSQL columns, allowance and receipt rows, and both Tinybird sources. Check whether the prior image enforces rotated credential versions before resuming exports. Avoid rolling back to an image that would accept revoked keys. Verify liveness, session access, isolation and a known trace again. Handle schema or retention changes in a separately reviewed migration. Never reset production budgets during rollback.
