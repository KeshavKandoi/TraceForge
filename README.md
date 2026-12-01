# TraceForge

**See every dependency. Understand every delay.**

TraceForge is an early single-workspace distributed tracing application for local self-hosting. It reads retained OpenTelemetry spans directly from ClickHouse and reads HTTP performance metrics from a separate Prometheus pipeline.

```mermaid
flowchart LR
  App[Instrumented application] -->|OTLP or Zipkin| Collector
  Collector -->|Batched span inserts| ClickHouse
  Demo[Demo API and Celery] -->|Prometheus scrape| Prometheus
  Collector -->|Prometheus scrape| Prometheus
  ClickHouse --> API[FastAPI query service]
  Prometheus --> API
  API --> Web[Next.js dashboard]
```

## Try TraceForge

The home page includes an interactive sample trace waterfall that visitors can explore directly in their browser. When hosting a public preview, share the homepage URL. Workspace access requires the instance's operator token.

## Run your own instance

For testing on your Mac without entering a token, run `make preview` and open http://localhost:3000/workspace. The preview lets the local browser read trace data through the server. Use it only on your own machine and keep it off public reverse proxies. Run `make demo` to return to the standard token-protected workspace.

After downloading the source, open a terminal in the project directory. With Docker and Compose v2 running and Make and OpenSSL available, start the demo:

```sh
make demo
```

On first run, Make creates a private `.env` with random local credentials. It reuses your settings on subsequent runs. Open http://localhost:3000, click **Open workspace**, and enter the `TRACEFORGE_TOKEN` from `.env`.

Generate a sample trace with `curl --fail -X POST http://localhost:8001/demo/queue`. Paste the returned trace ID into Trace Explorer. Batch exports and background tasks can take several seconds. Use `docker compose --profile demo logs collector api worker` to check startup or ingest errors.

Run `make up` to connect your own application without the demo. The demo generates synthetic traffic when a scenario endpoint is called. Available scenarios are `fast`, `slow`, `database`, `queue`, `delayed`, `task-error`, `retry`, `error`, and `workflow`. The workflow uses synthetic model activity and never calls a provider. The worker delay histogram includes deliberate scheduling delay and uses wall-clock timestamps from the producer and worker.

## Optional PostgreSQL connection

Set `DATABASE_URL` in the root `.env` to your PostgreSQL connection string. For Neon, copy the full URL from **Connect**, including its TLS parameters. Compose passes the URL to FastAPI. The demo continues to use its own local PostgreSQL service.

After starting the API, run `curl --fail http://localhost:8000/health/postgres` to check the connection. The endpoint runs a read-only query. Multi-user mode initializes its account and session tables in this database.

## Instrument an application

### Connect an application from another server

The default deployment supports authenticated OTLP/HTTP ingestion into a shared workspace. Set `TRACEFORGE_INGESTION_KEY` in the host's backend environment to a separate secret generated with `openssl rand -hex 32`. Set `TRACEFORGE_INGESTION_ENDPOINT` to your public HTTPS URL ending in `/v1/traces`, then restart the API and web services. Share the key privately with app operators.

Configure your TLS reverse proxy to forward only `POST /v1/traces` on the ingestion hostname to FastAPI on port 8000, preserving the Authorization header. Set a request-size limit of 4 MiB and rate limits appropriate for your traffic. Keep the Collector and ClickHouse internal. Serve the workspace over HTTPS behind access control for your team.

For an app running on the TraceForge Node.js runtime, open **Integrations**, copy the `TRACEFORGE_DSN` connection line into the app's server environment, and redeploy. Other runtimes with an existing SDK can use **Advanced OpenTelemetry configuration**.

Make a request to your app and look for it in **Trace Explorer**. The gateway accepts uncompressed OTLP/HTTP protobuf batches up to 4 MiB. Keep the connection URL in server-side configuration. For separate customer workspaces, use the multi-user configuration below.

### Connect an existing Node.js app

In **Integrations**, select **Existing Node.js 22 app**. Run the installation
command from the app's startup directory, or add it to the hosting build step.
It installs TraceForge in `.traceforge/` alongside the app. Keep that directory
available at runtime.

Copy the environment settings from Integrations. They include `TRACEFORGE_DSN`,
`NODE_OPTIONS` to load the runtime, `OTEL_SERVICE_NAME`, and test export logging.
If your app already uses `NODE_OPTIONS`, append the preload option to the existing
value. For a local dotenv file, use `node --env-file=.env server.js` with your
actual entry file in place of `server.js`. A hosted app can keep its regular
start command when the host injects the environment before Node starts.

After restarting, look for `[TraceForge] HTTP tracing enabled`. Send a request
to an HTTP endpoint and check for a storage acknowledgement and a trace under
your service name. If you already use the pre-instrumented image, select
**TraceForge runtime already installed** to omit the local preload path.

### Offer the pre-instrumented Node.js runtime

The deployment operator runs `make node-runtime` to build `traceforge-node:22`. Use that image as the application's Node.js 22 base image and keep its existing application installation and start command. For a remote deployment, publish the base image to a registry your host can pull from. Keep the runtime's `NODE_OPTIONS` preload in effect and supply the DSN through the deployment environment before Node starts.

Apps on this runtime need only `TRACEFORGE_DSN` to enable incoming Node HTTP tracing. It records HTTP method, response status, and timing. Application-specific work such as calls inside a WebSocket handler still needs instrumentation that understands those operations. Tracing stays off when the DSN is absent. Use a reachable HTTPS ingestion URL for apps running in a separate container or on another server.

Run `make test-node-runtime` to exercise the unchanged HTTP fixture with and without a DSN.

The runtime defaults to a 60-second OTLP export timeout and a 65-second batch
export timeout. To override them on the instrumented application's host,
set `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` and optionally `OTEL_BSP_EXPORT_TIMEOUT`
in milliseconds. The batch timeout defaults to five seconds longer than the
export timeout and must exceed it.

Export failures log a sanitized reason, such as a timeout or HTTP 401. Set
`TRACEFORGE_LOG_EXPORTS=1` temporarily to log acknowledged batch sizes and
timings. These logs omit the DSN, credentials, span attributes and server
response bodies. An empty OTLP probe can return HTTP 200 without writing
anything to ClickHouse. To verify delivery, send a request to the instrumented
app and look for both a non-empty acknowledgement and the trace in Trace Explorer.

Run the HTTPS-to-ClickHouse regression test with Node.js 22, OpenSSL and Docker:

```sh
npm ci --prefix runtimes/node --omit=dev --ignore-scripts
TRACEFORGE_TEST_CLICKHOUSE=1 python3 -m pytest -q tests/test_node_delivery.py
```

### Deploy with separate customer workspaces

1. Deploy Compose on a server and point the dashboard and ingestion hostnames to it. Keep the API, Collector, and databases on loopback or the internal Docker network.
2. Set `TRACEFORGE_MULTI_USER=1`, `DATABASE_URL`, and `TRACEFORGE_INGESTION_ENDPOINT=https://ingest.example.com/v1/traces` in the deployment environment. Set `TRACEFORGE_INGESTION_KEY` to a random signing secret separate from `TRACEFORGE_TOKEN`. Keep the signing secret stable across restarts because changing it changes all workspace connection URLs.
3. Install trusted HTTPS certificates and configure the reverse proxy. [Example Nginx configuration](infrastructure/nginx/traceforge.conf) exposes the dashboard and the authenticated ingest route, and applies rate limits.
4. Run `make up`. Visit the HTTPS dashboard, create an account, and copy the workspace connection line from Integrations. Test with two accounts before inviting customers.

Each account owns one isolated workspace. Users can create an account at `/signup` and sign in at `/login` using email and password. Signup signs users in immediately. In **Settings**, users can view their email and change their password by providing their current password. A password change revokes the account’s previous sessions and keeps the current browser signed in.

To test the account pages on your Mac, enable multi-user mode with PostgreSQL and the signing secret, leave the public ingestion endpoint unset, and open http://localhost:3000/signup. Public account access uses HTTPS.

From the signed-in workspace at `http://localhost:3000`, **Integrations** also offers a loopback connection URL for a backend running directly on the same machine. Copy the line into that backend’s environment. This route uses the same workspace key and trace isolation as HTTPS ingestion.

Existing demo traces stay in the local workspace. The hosted workspace provides trace search, detail, and service maps. The demo Prometheus metrics are available in the local workspace. Password recovery, per-workspace quotas and key rotation, and production backups and monitoring remain deployment considerations.

### Local development

Local receivers listen on `127.0.0.1`. On the Compose network, use `collector` instead.

| Protocol | Local endpoint |
|---|---|
| OTLP HTTP/protobuf | `http://localhost:4318/v1/traces` |
| OTLP gRPC | `localhost:4317` |
| Zipkin v2 | `http://localhost:9411/api/v2/spans` |

For an existing FastAPI application, install the OpenTelemetry distro, FastAPI instrumentation and HTTP exporter, then launch the existing ASGI app through the instrumented entry point.

```sh
pip install opentelemetry-distro==0.55b1 opentelemetry-instrumentation-fastapi==0.55b1 opentelemetry-exporter-otlp-proto-http==1.34.1
OTEL_SERVICE_NAME=my-api OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 \
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_METRICS_EXPORTER=none OTEL_LOGS_EXPORTER=none \
opentelemetry-instrument uvicorn my_app:app
```

Configure tracing separately in Celery producers and workers. Install `opentelemetry-instrumentation-celery==0.55b1`, initialize the tracer provider before calling `CeleryInstrumentor().instrument()` in the producer and in each worker process, and preserve task headers so the instrumentor can inject and extract W3C context. See `services/demo-app/demo/tasks.py` for a solo worker example. With prefork workers, initialize telemetry in `worker_process_init`.

For a Node.js example, run `cd examples/nodejs && npm install && npm run trace`, then search the printed trace ID. Set `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` to point at a different HTTP receiver. Use the OpenTelemetry HTTP instrumentor or W3C trace-context injection and extraction for cross-process calls.

The performance dashboard queries only Prometheus series supplied by the demo. Connect compatible application counters and histograms with matching names and histogram buckets to measure other services.

## Sampling

The default Collector pipeline exports spans that SDKs send. To sample at the SDK, set `OTEL_TRACES_SAMPLER=parentbased_traceidratio` and `OTEL_TRACES_SAMPLER_ARG=0.10` in the application environment and restart each affected process. Use `always_on` or `always_off` for unconditional local decisions. Changing the variable in the dashboard host has no effect on applications.

Generate and validate a tail policy, then deploy from the host:

```sh
pip install PyYAML==6.0.2
python scripts/sampling.py --wait 10 --capacity 5000 --latency-ms 1000 --normal-percent 10 \
  > infrastructure/collector/tail.local.yaml
docker compose -f docker-compose.yml -f infrastructure/collector/tail.compose.yml \
  run --rm --no-deps collector validate --config=/etc/otelcol/collector.yaml
docker compose -f docker-compose.yml -f infrastructure/collector/tail.compose.yml \
  up -d --no-deps --force-recreate collector
```

The error and slow-trace keep policies operate independently of the baseline probabilistic policy. Use `OTEL_TRACES_SAMPLER=parentbased_always_on` across the instrumented applications for tail sampling. A single Collector sees every span sent to it. For multiple tail-sampling instances, route by trace ID before evaluation. The decision window starts at the first span received. Late spans can miss evaluation, decision caches are bounded and in memory, and recreating the Collector can lose buffered traces. For rollback, recreate the Collector using only the base Compose file. Collector health can be checked through the status of its Prometheus scrape on Overview.

## Deployment and data

This Compose deployment uses loopback ports and a single operator bearer token. Keep it on a trusted workstation or behind an authenticated TLS boundary. OTLP and Zipkin listeners in this local profile rely on loopback binding and Docker network isolation. Do not publish them directly to an untrusted network. ClickHouse, Redis, Prometheus and PostgreSQL have no host port mappings. Rotate the reader password in ClickHouse when changing its value on an initialized volume.

ClickHouse stores trace records and the exporter-generated lookup table. Retention defaults to seven days and is set at table creation. For an existing volume, alter the table TTLs explicitly. The Collector deletes selected sensitive span attributes before export. Application instrumentation must avoid collecting sensitive values in span names, events, links, attributes and status messages. PostgreSQL backs the demo SQL operation. Redis is its Celery broker.

If telemetry export is interrupted, the demo SDK exports asynchronously with a bounded queue. Spans may be dropped when SDK or Collector buffers fill, after retries expire, or on process termination. Asynchronous demo operations require the broker and database to be available.

## Validation

```sh
python -m pip install -r apps/api/requirements.txt pytest==8.4.0 PyYAML==6.0.2
python -m pytest -q tests
(cd apps/web && npm ci && npm run typecheck && npm run build)
docker compose --env-file .env.example --profile demo config --quiet
TRACEFORGE_TOKEN="$(docker compose exec -T api printenv TRACEFORGE_TOKEN)" python scripts/verify.py
```

The smoke script checks that a FastAPI request and an asynchronous Celery task can be queried through the API and that the returned worker spans link to an API span. Open a pull request with the tests you ran and any changes to deployment instructions.

The current scope covers local foundations, a trace explorer and waterfall, retained dependency relationships, a Prometheus summary, demo scenarios, and manual Collector sampling configuration. Versioned policy management, account management, incident investigation, advanced graph and comparison interfaces, workload benchmarks, and browser end-to-end automation are future work.

Licensed under Apache 2.0.

### Lite trace ingestion

The API defaults to `TRACEFORGE_MODE=standard`. The Lite API can receive
authenticated, uncompressed OTLP/HTTP protobuf traces directly at
`POST /v1/traces`. The existing TraceForge DSN format works with either mode.
In Lite mode, ClickHouse provides trace search, span details, the service graph
and retained server-span statistics through the workspace API.


Lite acknowledges after ClickHouse confirms a synchronous insert. Retries can
write duplicate physical rows. The read view uses `FINAL` to collapse rows by
workspace, trace and span ID before analytics. Lite uses seven-day trace
retention. It limits uploads to 4 MiB, 500 spans and four concurrent uploads
per API process. Sensitive attribute keys and URL credentials, queries and
fragments are removed where recognized. Arbitrary telemetry text can still
contain sensitive data, so filter it before export.

Lite currently reports statistics from retained server spans. Those counts
can differ from total traffic when the SDK samples the traces. Standard mode
continues to provide the Collector sampling pipeline and Prometheus.

Set `TRACEFORGE_SAMPLING_RATIO` between 0 and 1 to enable deterministic
ingestion-side sampling. All batches use the same decision for a trace ID
within a workspace while that ratio is fixed. SDK-side sampling happens before
export, and the server cannot recover spans dropped by the SDK.

### Diagnose ingestion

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

The downloadable preload is a generated copy of `runtimes/node/preload.cjs`.
It requires Node 22 and the same dependencies pinned in
`runtimes/node/package.json`. Load it with
`node --require ./traceforge.cjs server.js` or preload it through
`NODE_OPTIONS`. Docker users can continue using the runtime image.

### Provision ClickHouse for Lite mode

Edit only the root `.env` in VS Code. Use `.env.example` as the field
reference. Put each variable on one line and define it once. The setup command
reads this file directly and reports duplicate keys with their line numbers.

| Variable | Value |
| --- | --- |
| `CLICKHOUSE_URL` | ClickHouse HTTP interface. For Render use a reachable HTTPS endpoint, such as the URL from ClickHouse Cloud's Connect panel. |
| `CLICKHOUSE_ADMIN_USER`, `CLICKHOUSE_ADMIN_PASSWORD` | SQL administrator allowed to create databases, tables, views and users, and grant permissions. |
| `CLICKHOUSE_READER_PASSWORD`, `CLICKHOUSE_WRITER_PASSWORD` | Distinct passwords for `trace_reader` and `trace_ingest`. New or rotated runtime passwords must be at least 16 characters and use three of uppercase letters, lowercase letters, digits and symbols. |
| `TRACEFORGE_TOKEN`, `TRACEFORGE_INGESTION_KEY` | Distinct random values of at least 32 characters. |
| `TRACEFORGE_API_URL` | Public HTTPS origin of the Render backend, such as `https://your-backend.onrender.com`. The frontend ingestion URL defaults to this origin plus `/v1/traces`. |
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

### Run locally or deploy Lite to Render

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

The generated files are for Lite deployment. Standard remains available for
the Collector and Prometheus workflow. All three local environment files are
Git-ignored and restricted to the owner. Only the backend export contains
runtime database credentials. Administrator credentials stay in the root
file. Importing and redeploying are manual.

To run the full test suite with disposable ClickHouse:

```sh
TRACEFORGE_TEST_CLICKHOUSE=1 python3 -m pytest -q tests
```

### ClickHouse backup and restore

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

### Instrumentation packages

The Node.js and Python packages are built from `runtimes/node` and
`runtimes/python`. Until a public release is verified, use the existing
OpenTelemetry option in **Workspace → Integrations**, or test the packages
from local artifacts. The Node.js setup also offers the existing preload.

```sh
npm pack ./runtimes/node --pack-destination /tmp
python3 -m build runtimes/python --outdir /tmp/traceforge-python-dist
python3 -m twine check --strict /tmp/traceforge-python-dist/*
```

Install the tarball or wheel into the application environment. Copy the
workspace's `TRACEFORGE_DSN` and set `OTEL_SERVICE_NAME` there. The Node
startup command uses `NODE_OPTIONS="--require=@keshavkandoi/traceforge-node"`
with the application's existing command. Python uses
`traceforge-run uvicorn main:app` or `traceforge-run python app.py`.

For a release, configure `publish-instrumentation.yml` as the trusted
publisher for the `npm` and `pypi` GitHub environments. Require reviewer
approval in each environment. Configure a pending publisher for the first
PyPI release. Configure npm from the package settings once the scoped package
has been created by a maintainer with publishing access. After approval,
dispatch **Publish instrumentation** for the chosen registry. Verify a clean
install from the public registry before enabling its installation command
in the Integrations page.

- [npm trusted publishing](https://docs.npmjs.com/trusted-publishers/)
- [First PyPI release through OIDC](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
