# TraceForge

## Local investigation and storage

The existing graph ranks trace candidates. The investigation adds support, contradictions, propagated error paths and abstention. The overview shows retained-sample reliability, drift and affected operations. Review source at a pinned revision, compare changes, reproduce a candidate in isolated fixtures and record the reviewed recovery. The default checks require no AI account. Use Cloud Tinybird or an existing ClickHouse stack with PostgreSQL for accounts and incident history.

[Workspace and storage setup](docs/TINYBIRD.md) · [Investigation architecture](docs/ARCHITECTURE.md) · [Controlled evaluation](docs/BENCHMARKS.md) · [Current status](docs/IMPLEMENTATION_STATUS.md)


[Tinybird deployment and retention settings](docs/TINYBIRD.md) support direct ingestion in Hong Kong without ClickHouse or a Collector.

**Open-source distributed tracing and observability for OpenTelemetry applications.**

[![License](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![CI](https://github.com/KeshavKandoi/TraceForge/actions/workflows/ci.yml/badge.svg)](https://github.com/KeshavKandoi/TraceForge/actions/workflows/ci.yml)
[![npm](https://img.shields.io/npm/v/@traceforge-cloud/node)](https://www.npmjs.com/package/@traceforge-cloud/node)
[![PyPI](https://img.shields.io/pypi/v/traceforge-observability)](https://pypi.org/project/traceforge-observability/)

[Hosted workspace](https://trace-forge-two.vercel.app/) · [Node.js on npm](https://www.npmjs.com/package/@traceforge-cloud/node) · [Python on PyPI](https://pypi.org/project/traceforge-observability/)

[Operations guide](docs/operations.md) · [Intelligence reference](docs/intelligence.md) · [Performance and testing](docs/hardening.md)

## Explore the public demo

**Demo route** `/demo`. [Hosted demo URL after deployment](https://trace-forge-two.vercel.app/demo)

1. Open **Explore Live Demo** and pick a recent trace. Compare a successful sign-in, a slow customer lookup and a failed external call in the waterfall and Span Inspector.
2. Open **Service Map** to follow the checkout gateway, identity service and customer store. A notification worker and its remote mail dependency show the background-job scenario.
3. Open **Intelligence** to inspect Isolation Forest scores and DBSCAN incidents. Open a slow or failed trace and choose **View trace investigation** to see ranked candidates and the recorded evidence.
4. Open **Sampling Studio** to estimate retention from the demo sample or try another policy.

The demo uses the same workspace UI with a browser-local, read-only data source. It needs no account, ingestion key, database, Collector or API server. Synthetic trace times are positioned relative to the start of each visit so the recent time filters remain populated. The fixed sample spans roughly 12 minutes. Wider windows include the same trace population.

The production Intelligence code fits Isolation Forest and computes historical comparisons, DBSCAN clusters and graph rankings **offline** for this fixture. The demo displays those outputs and computes view summaries from the retained synthetic spans. Model training, ingest and incident writes use no hosted resources during a demo visit. Scores and rankings describe these synthetic examples. A ranked candidate is a clue for investigation, and synthetic evaluations establish no production accuracy.

Run locally with Node.js 22:

```sh
cd apps/web
npm ci
npm run dev
```

Open `http://localhost:3000/demo`. To regenerate the fixture, install the existing API requirements and run `python scripts/generate_demo.py` from the repository root. Only fixture regeneration needs Python.

## Product preview

![Trace Explorer showing a five-span waterfall across three services](docs/images/trace-explorer.png)

TraceForge running locally with a sanitized example trace.

## What TraceForge helps you investigate

A slow or failed request can cross several services, queues, and databases. TraceForge reconstructs the recorded timeline so you can see which calls ran in parallel, where errors first appeared, and how a trace compares with recent history.

## Core features

- Search retained traces by operation, route, destination, service, duration, failure status, or trace ID. Hide confirmed CORS preflight requests.
- Inspect nested spans and span attributes in a timeline.
- View workspace activity and service dependencies derived from retained data.
- Estimate the effect of sampling policies before configuring your SDK or Collector.
- Send traces from a monolith or multiple services over OTLP.
- Compare traces against historical statistics and Isolation Forest scores, and review groups of related traces identified by DBSCAN.

## Architecture and data flow

```mermaid
flowchart LR
    App[Instrumented applications] -->|OTLP| API[TraceForge API]
    API -->|Lite ingestion| CH[(ClickHouse)]
    API -->|Standard forwarding| Collector[OpenTelemetry Collector]
    Collector --> CH
    Prom[Prometheus] --> API
    API <-->|Accounts and sessions| PG[(PostgreSQL)]
    CH -->|Workspace-filtered queries| API
    Web[Next.js workspace] --> API
```

The application uses a Next.js and TypeScript workspace with a FastAPI API. Docker Compose runs the self-hosted stack. Instrumentation emits spans and propagates trace context between supported operations. In multi-user mode the ingestion credential identifies the workspace. The API scopes reads to the workspace authenticated by the account session. ClickHouse stores trace data, and PostgreSQL stores accounts and sessions.

### Lite and Standard modes

| Mode | Trace storage and metrics |
| --- | --- |
| Lite | FastAPI writes OTLP traces directly to ClickHouse. Request metrics come from retained server spans. |
| Standard | The Collector exports traces to ClickHouse. Prometheus supplies configured metrics. |

## Hosted quickstart

Sign in to the hosted application and open **Workspace → Integrations**. Select a runtime, set a service name, and copy your workspace environment variables into your application’s server environment. Send a request to the application and open **Trace Explorer** to check delivery.

### Node.js

Use Node.js 22.15 or later in the 22.x release line. Install the package in your application directory.

```sh
npm install @traceforge-cloud/node
node --env-file=.env --require @traceforge-cloud/node server.js
```

Use the actual entry file in place of `server.js`. For hosted deployments, set the copied settings in your provider’s environment and use your normal start command. Append `--require=@traceforge-cloud/node` to any existing `NODE_OPTIONS`. The runtime instruments Node HTTP/HTTPS and native fetch through Undici.
See the [Node.js integration guide](runtimes/node/README.md) for Express, Fastify,
Next.js App Router, package-manager options and integration with existing providers.

### Python

Use Python 3.10–3.14, with the application’s virtual environment active.

```sh
python -m pip install traceforge-observability
python -m pip check
traceforge-run uvicorn main:app
```

FastAPI 0.142+ uses native tracing. Install the `fastapi` extra for earlier versions.
For Flask or Django, install the `flask` or `django` extra. Start Flask with
`traceforge-run python -m flask --app app run` or Django with
`traceforge-run python manage.py runserver`. For a script, use
`traceforge-run python app.py`. The launcher loads `.env` from the current directory
and gives inherited environment variables precedence. See the [Python integration guide](runtimes/python/README.md).

### Existing OpenTelemetry

Choose **OpenTelemetry** in Integrations and copy its OTLP settings. Use an initialized exporter that supports HTTP/protobuf, the traces endpoint, the Bearer authorization header, and uncompressed requests. Restart your application with these settings. No additional package is required.

### Verify trace delivery

Use the SDK's diagnostic to submit a uniquely identified trace, then verify its
ID and service in **Workspace → Integrations**. See the
[compatibility matrix, troubleshooting and release instructions](docs/sdk-integration.md).

See [operation naming and scheduled jobs](docs/sdk-integration.md#operation-naming-and-scheduled-jobs).

## Waterfall and execution timing

Trace Explorer shows each retained span’s recorded start, duration, attributes, and parent relationship. Select a span to inspect its timing, or switch the display between UTC and local time. Exclusive duration subtracts the union of child intervals inside the parent’s bounds. Parallel spans can accumulate more exclusive work than the trace’s wall-clock duration.

## Root cause analysis

In an account-enabled workspace, select **Analyze trace** to rank suspected contributors using timing, failure origins, propagation, and comparable history. The graph ranks evidence from recorded spans. Application-level causality requires additional evidence, especially when spans are missing or clocks differ.

### Statistical and model-based anomaly detection

TraceForge calculates historical percentiles and median absolute deviation from comparable retained traces. Isolation Forest scores trace features such as duration, errors, and recorded database time. When the model is cold, the trace investigation returns the graph and available historical baseline while a bounded background fit runs. The page checks for the score automatically. Models are cached per process for compatible workspace and historical windows. A process restart rebuilds models on demand.

### Incident clustering

DBSCAN groups related candidates using operation, root service, error presence, duration, span count, and temporal proximity. PostgreSQL retains incident records in account-enabled deployments. Clusters represent related observations and depend on the available sample. [Intelligence implementation and limits](docs/intelligence.md)

## Head and tail sampling

Compatible SDKs can apply head sampling with `OTEL_TRACES_SAMPLER=parentbased_traceidratio` and `OTEL_TRACES_SAMPLER_ARG=0.10`. A Standard-mode Collector can apply a tail policy that keeps failures, slow traces, and a configurable share of other traces. Route every span of a trace to the same tail-sampling Collector. Sampling Studio estimates retention using the inputs shown and requires manual deployment of a policy. See [Collector tail sampling operations](docs/operations.md#collector-tail-sampling).

## Self-hosting

Install Docker with Compose v2, Make, and OpenSSL. Run `make demo` and open [the local workspace](http://localhost:3000/workspace). The first run creates a private root `.env` if needed. Use its `TRACEFORGE_TOKEN` for token-protected local access.

```sh
make demo
curl --fail -X POST http://localhost:8001/demo/queue
```

Search for the returned trace ID. Run `make up` for Standard mode without demo services. To run Lite against a configured ClickHouse instance, follow the operations guide to populate the root environment file, then run:

```sh
python3 scripts/setup_clickhouse.py
make lite
```

The [operations guide](docs/operations.md) covers the ClickHouse permissions, Render deployment, backups, and password rotation.

### Render keep-alive

The **Render keep-alive** workflow sends a GET to the API's lightweight
`/health/live` endpoint every ten minutes. After the workflow is on the
default branch, check **Actions → Render keep-alive** for runs triggered by
`schedule`. Check the time between successful pings against Render's
15-minute idle window. **Run workflow** tests the endpoint from a
GitHub-hosted runner. Automatic execution is verified by scheduled runs.

Render free web services spin down after 15 minutes without inbound traffic.
GitHub can delay or drop scheduled runs and
disables schedules in inactive public repositories after 60 days. The workflow
reduces idle spin-downs on a best-effort basis.
[Render free limits](https://render.com/docs/free) ·
[GitHub schedule behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

## Environment variables

| Configuration | Purpose |
| --- | --- |
| `TRACEFORGE_DSN` | Application connection URL for the packaged runtimes. Keep it private. |
| `OTEL_SERVICE_NAME` | Service label used in Trace Explorer. |
| `TRACEFORGE_LOG_EXPORTS` | Set to `1` for sanitized export and storage diagnostics. |
| `TRACEFORGE_API_URL`, `TRACEFORGE_INGESTION_ENDPOINT` | Backend and public trace endpoint for self-hosted deployments. |
| `TRACEFORGE_MULTI_USER`, `DATABASE_URL` | Enable workspace accounts with PostgreSQL. |
| `TRACEFORGE_TOKEN`, `TRACEFORGE_INGESTION_KEY` | Self-hosted access and ingestion secrets. |
| `CLICKHOUSE_*` | Self-hosted provisioning and runtime access. See [.env.example](.env.example). |

## Security and privacy

Keep DSNs and database credentials out of Git, browser bundles, and logs. Use TLS for remote export and separate ClickHouse administrative, reader, and writer permissions. Keep local development receivers private. Avoid capturing request bodies, credentials, user identifiers, or sensitive values in telemetry.

For a suspected vulnerability, use the repository owner’s private contact channel or GitHub’s **Report a vulnerability** option if available. Omit credentials and live customer telemetry from any report.

## Repository structure

| Directory | Contents |
| --- | --- |
| `apps/web` | Next.js application |
| `apps/api` | FastAPI ingestion, authentication, and trace queries |
| `runtimes` | Node.js and Python instrumentation |
| `infrastructure` | Collector, ClickHouse, and deployment configuration |
| `services`, `examples` | Demo applications and usage examples |
| `scripts`, `tests` | Provisioning, diagnostics, and regression tests |

## Reproducible benchmarks

Run the disposable Lite ingestion benchmark with Docker and the test dependencies below. It compares stored, queryable spans with successful ingestion acknowledgements.

```sh
TRACEFORGE_TEST_CLICKHOUSE=1 TRACEFORGE_TEST_LOAD=1 python3 -m pytest -s -q tests/test_local_load.py
```

In one documented disposable Lite run, the optimized repeat at 5,000 offered spans/s acknowledged 4,999.9 spans/s with a batch P95 of 10.8 ms. A separate 60-second run at 500 spans/s stored all 30,000 spans with P95 28.4 ms. The ramp varied between runs, so it does not establish a production capacity limit. The documented chronological synthetic holdout measured Isolation Forest precision of 0.734, recall of 0.642 and F1 of 0.684.

The [performance report](docs/hardening.md) records controlled local workloads, hardware and test commands. Those results describe the test environment. Ingestion throughput and latency depend on storage, deployment resources, and request patterns.

## Development and testing

Use Python 3.12 and Node.js 22 to match CI. The database test suite also requires Docker.

```sh
python3 -m pip install -r apps/api/requirements.txt pytest==8.4.0 PyYAML==6.0.2
TRACEFORGE_TEST_CLICKHOUSE=1 python3 -m pytest -q tests
(cd apps/web && npm ci && npm run typecheck && npm run build)
node --test tests/test_trace_timing.cjs tests/test_live_refresh.cjs
make test-node-runtime
```

Docker integration tests create disposable ClickHouse and PostgreSQL instances.

## Contributing

Open an issue for a reproducible bug or discuss substantial changes before submitting a pull request. Include the user-facing impact, reproduction or verification steps, and any configuration changes. Use synthetic trace fixtures when sharing examples.

## Current limitations

Retained traces and derived metrics reflect sampling and buffering. The latest span timestamp indicates historical delivery. Framework and driver compatibility depends on the runtime and versions in use, and application-specific work may require custom spans. Instrumented service edges require recorded cross-service parent–child relationships. External dependency edges rely on client-span metadata.

## License

[Apache License 2.0](LICENSE).

See the [trace evidence implementation and validation report](docs/IMPLEMENTATION_STATUS.md)
for failure hypotheses, offline timeout proposals and reproduction commands.
