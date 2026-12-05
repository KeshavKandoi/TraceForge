# TraceForge operations

## Provision ClickHouse for Lite mode

Edit only the root `.env` in VS Code. Use `.env.example` as the field
reference. Put each variable on one line and define it once. The setup command
reads this file directly and reports duplicate keys with their line numbers.

| Variable | Value |
| --- | --- |
| `CLICKHOUSE_URL` | ClickHouse HTTP interface. For Render use a reachable HTTPS endpoint, such as the URL from ClickHouse Cloud's Connect panel. |
| `CLICKHOUSE_ADMIN_USER`, `CLICKHOUSE_ADMIN_PASSWORD` | SQL administrator allowed to create databases, tables, views and users, and grant permissions. |
| `CLICKHOUSE_READER_PASSWORD`, `CLICKHOUSE_WRITER_PASSWORD` | Distinct passwords for `trace_reader` and `trace_ingest`. New or rotated runtime passwords must be at least 16 characters and use three of uppercase letters, lowercase letters, digits and symbols. |
| `TRACEFORGE_TOKEN`, `TRACEFORGE_INGESTION_KEY` | Distinct random values of at least 32 characters. |
| `TRACEFORGE_API_URL` | Public HTTPS origin of the Render backend, such as `https://your-backend.onrender.com`. Set `TRACEFORGE_INGESTION_ENDPOINT` to the public HTTPS trace endpoint to enable remote application setup. |
| `TRACEFORGE_MULTI_USER`, `DATABASE_URL` | Set multi-user mode to `1` and supply the PostgreSQL connection string to enable accounts. |

Run this once for a new ClickHouse instance, and again after changing its URL
or credentials in the root `.env`.

```sh
python3 scripts/setup_clickhouse.py --sync-passwords
```

The command checks the existing administrator password by connecting to ClickHouse.
It creates the Lite database objects and runtime users, applies
pending SQL migrations, and verifies the resulting permissions. It records
migration checksums in `traceforge.schema_migrations`. Keep applied files
unchanged, add higher-numbered migrations, and run one setup process at a
time. Write each migration so it can be retried after a partial application.

With `--sync-passwords`, the command updates a runtime password when its
credentials fail authentication. Without the flag it reports the mismatch.
Schedule any password rotation together with the backend redeploy since the
old runtime credentials stop working. The command preserves existing data.
If moving to a new instance and you need the old trace history, restore a
backup before running setup.

## Run locally or deploy Lite to Render

- **Local Standard.** Run `make up`. Docker Compose loads the root `.env`
  and starts the bundled Collector, Prometheus and ClickHouse.
- **Local Lite.** Run setup, then `make lite`. This starts the API and web
  containers using the root `.env` and the configured ClickHouse instance.
  Use a ClickHouse URL reachable from the API container. Stop Standard
  first if it is using ports 3000 and 8000.
- **Render Lite.** After successful verification, import `.env.render.backend`
  into the backend service and `.env.render.frontend` into the frontend
  service using **Environment → Add variable → Import from .env**. Use Docker
  Web Services with roots `apps/api` and `apps/web` and their existing
  Dockerfiles. Set the backend health check to `/health/ready`. Redeploy
  both services after importing their files.
  [Render environment variables](https://render.com/docs/configure-environment-variables)

For a Vercel frontend backed by Render, set the Vercel project root to
`apps/web`. The frontend uses server-side `TRACEFORGE_API_URL` for its
same-origin proxy, `TRACEFORGE_INGESTION_ENDPOINT` for the connection guide,
and `TRACEFORGE_MULTI_USER=1` when accounts are enabled. Configure the backend
independently with its existing Lite and PostgreSQL settings. Authenticated
browser requests go to the Vercel origin. The proxy forwards the
`__Host-traceforge-session` cookie to Render. Keep HTTPS on both origins.

The generated files are for Lite deployment. Standard remains available for
the Collector and Prometheus workflow. All three local environment files are
Git-ignored and restricted to the owner. Only the backend export contains
runtime database credentials. Administrator credentials stay in the root
file. Importing and redeploying are manual.

To run the full test suite with disposable ClickHouse:

```sh
TRACEFORGE_TEST_CLICKHOUSE=1 python3 -m pytest -q tests
```

## ClickHouse backup and restore

Back up the database before applying schema changes. The database backup
should include the Lite trace table, read view and migration ledger. Keep
runtime passwords in your secret manager and back up PostgreSQL separately
for accounts and sessions.

- **ClickHouse Cloud.** In the Cloud console, open the service's **Backups**
  tab, select the recovery point, and restore it to a new service. Run the
  provisioning command against the restored service with administrator
  credentials and the desired runtime passwords. Verify a known trace and
  the migration ledger before changing the API endpoint.
  [ClickHouse Cloud backups](https://clickhouse.com/docs/products/cloud/guides/backups)
- **Self-hosted ClickHouse.** Configure a backup disk named `backups` in the
  server configuration and include it in the allowed backup disks. Run
  `BACKUP DATABASE traceforge TO Disk('backups', 'traceforge-before-upgrade.zip')`
  as a backup operator. Store an encrypted copy off the database host. Copy
  the archive into the configured backup disk on a fresh recovery instance
  and run
  `RESTORE DATABASE traceforge FROM Disk('backups', 'traceforge-before-upgrade.zip')`.
  Run provisioning on that instance to verify the restored ledger and
  recreate runtime users and grants as needed. Check known traces before
  switching the API to the recovery instance.
  [ClickHouse BACKUP and RESTORE](https://clickhouse.com/docs/operations/backup)

## Collector tail sampling

Generate and validate a policy before applying it to a self-hosted Standard instance.

```sh
python3 -m pip install PyYAML==6.0.2
python3 scripts/sampling.py --wait 10 --capacity 5000 --latency-ms 1000 --normal-percent 10 \
  > infrastructure/collector/tail.local.yaml
docker compose -f docker-compose.yml -f infrastructure/collector/tail.compose.yml \
  run --rm --no-deps collector validate --config=/etc/otelcol/collector.yaml
docker compose -f docker-compose.yml -f infrastructure/collector/tail.compose.yml \
  up -d --no-deps --force-recreate collector
```

The error and latency policies independently retain matching traces. The baseline
policy samples the remaining traces. Use a parent-based always-on SDK policy
when the Collector should make the decision. The decision window starts at the
first span received, so late spans can miss evaluation. The decision buffer is
bounded and held in memory. To revert, recreate the Collector with the base
Compose file.

## Diagnose ingestion

Run the read-only checks from the project root using the Python environment
with the API dependencies installed.

```sh
python3 scripts/diagnose_ingestion.py
```

The command reads the root `.env` and reports each health, schema, and
permission check separately. Add `TRACEFORGE_DSN` from the workspace
Integrations screen to include the authenticated empty probe. An empty probe
checks authentication and the response format. It never establishes storage.

After approving a synthetic write to the configured backend, run:

```sh
python3 scripts/diagnose_ingestion.py --live-test
```

This submits three synthetic spans and checks their exact trace ID,
workspace, and parent-child links in ClickHouse. An optional
`TRACEFORGE_SESSION_COOKIE` value from the same signed-in workspace enables
the authenticated dashboard API check. Keep both values in the ignored root
file. The command leaves test records in place.

Lite ingestion responses include a request ID and separate decoded and
stored span counts. Set `TRACEFORGE_INGESTION_DIAGNOSTICS=1` on the backend
for rate-limited structured ingestion logs. `/health/ingestion` checks the
writer grant without creating a record. Its recent acknowledgements and
failures describe the current API process. The synthetic diagnostic verifies
storage independently by querying the exact trace ID.
