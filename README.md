# TraceForge

TraceForge is an open-source OpenTelemetry tracing platform. Inspect request timelines, identify slow or failed spans, and follow observed dependencies across services.

[Hosted workspace](https://traceforge-iixk.onrender.com/) · [Node.js on npm](https://www.npmjs.com/package/@traceforge-cloud/node) · [Python on PyPI](https://pypi.org/project/traceforge-observability/)

## What you can do

- Search retained traces by operation, service, duration, failure status, or trace ID.
- Inspect nested spans and span attributes in a timeline.
- View workspace activity and service dependencies derived from retained data.
- Estimate the effect of sampling policies before configuring your SDK or Collector.
- Send traces from a monolith or multiple services over OTLP.

## Hosted quickstart

Sign in and open **Workspace → Integrations**. Select a runtime, set a service name, and copy your workspace environment variables into your application’s server environment. Send a request to the application and open **Trace Explorer** to check delivery.

### Node.js

Use Node.js 22. Install the package in your application directory.

```sh
npm install @traceforge-cloud/node
node --env-file=.env --require @traceforge-cloud/node server.js
```

Use the actual entry file in place of `server.js`. For hosted deployments, set the copied settings in your provider’s environment and use your normal start command. Append `--require=@traceforge-cloud/node` to any existing `NODE_OPTIONS`. The runtime instruments compatible Node HTTP servers and clients.

### Python

Use Python 3.10 or later, with the application’s virtual environment active.

```sh
pip install traceforge-observability
traceforge-run uvicorn main:app
```

For a script, use `traceforge-run python app.py`. The launcher loads `.env` from the current directory and gives inherited environment variables precedence. For Django, configure `DJANGO_SETTINGS_MODULE` before startup.

### Existing OpenTelemetry

Choose **OpenTelemetry** in Integrations and copy its OTLP settings. Use an initialized exporter that supports HTTP/protobuf, the traces endpoint, the Bearer authorization header, and uncompressed requests. Restart your application with these settings. No additional package is required.

## Architecture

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

Instrumentation emits spans and propagates trace context between supported operations. In multi-user mode the ingestion credential identifies the workspace. The API scopes reads to the workspace authenticated by the account session. ClickHouse stores trace data, and PostgreSQL stores accounts and sessions.

| Mode | Trace storage and metrics |
| --- | --- |
| Lite | FastAPI writes OTLP traces directly to ClickHouse. Request metrics come from retained server spans. |
| Standard | The Collector exports traces to ClickHouse. Prometheus supplies configured metrics. |

### Sampling

Compatible SDKs can apply head sampling with `OTEL_TRACES_SAMPLER=parentbased_traceidratio` and `OTEL_TRACES_SAMPLER_ARG=0.10`. A Standard-mode Collector can apply a tail policy that keeps failures, slow traces, and a configurable share of other traces. Route every span of a trace to the same tail-sampling Collector. Sampling Studio estimates retention using the inputs shown and requires manual deployment of a policy. See [Collector tail sampling operations](docs/operations.md#collector-tail-sampling).

## Self-hosting

Install Docker with Compose v2, Make, and OpenSSL. Run `make demo` and open [the local workspace](http://localhost:3000/workspace). The first run creates a private root `.env` if needed. Use its `TRACEFORGE_TOKEN` for token-protected local access.

```sh
make demo
curl --fail -X POST http://localhost:8001/demo/queue
```

Search for the returned trace ID. Run `make up` for Standard mode without demo services. For Lite deployments, use the [provisioning, deployment, and backup guide](docs/operations.md).

| Configuration | Purpose |
| --- | --- |
| `TRACEFORGE_DSN` | Application connection URL for the packaged runtimes. Keep it private. |
| `OTEL_SERVICE_NAME` | Service label used in Trace Explorer. |
| `TRACEFORGE_LOG_EXPORTS` | Set to `1` for sanitized export and storage diagnostics. |
| `TRACEFORGE_API_URL`, `TRACEFORGE_INGESTION_ENDPOINT` | Backend and public trace endpoint for self-hosted deployments. |
| `TRACEFORGE_MULTI_USER`, `DATABASE_URL` | Enable workspace accounts with PostgreSQL. |
| `TRACEFORGE_TOKEN`, `TRACEFORGE_INGESTION_KEY` | Self-hosted access and ingestion secrets. |
| `CLICKHOUSE_*` | Self-hosted provisioning and runtime access. See [.env.example](.env.example). |

Keep DSNs and database credentials out of Git, browser bundles, and logs. Use TLS for remote export and separate ClickHouse administrative, reader, and writer permissions. Keep local development receivers private. Avoid capturing request bodies, credentials, user identifiers, or sensitive values in telemetry.

## Development

| Directory | Contents |
| --- | --- |
| `apps/web` | Next.js application |
| `apps/api` | FastAPI ingestion, authentication, and trace queries |
| `runtimes` | Node.js and Python instrumentation |
| `infrastructure` | Collector, ClickHouse, and deployment configuration |
| `services`, `examples` | Demo applications and usage examples |
| `scripts`, `tests` | Provisioning, diagnostics, and regression tests |

```sh
python3 -m pip install -r apps/api/requirements.txt pytest==8.4.0 PyYAML==6.0.2
TRACEFORGE_TEST_CLICKHOUSE=1 python3 -m pytest -q tests
(cd apps/web && npm ci && npm run typecheck && npm run build)
make test-node-runtime
```

Docker integration tests create disposable ClickHouse and PostgreSQL instances. When contributing, describe the user-facing change, include verification steps, and document any configuration changes.

## Current limitations

Retained traces and derived metrics reflect sampling and buffering. The latest span timestamp indicates historical delivery. Framework and driver compatibility depends on the runtime and versions in use, and application-specific work may require custom spans. Dependency edges require recorded cross-service parent–child relationships.

Licensed under [Apache 2.0](LICENSE).

## Optional Intelligence

Account-enabled workspaces can analyze retained traces with CPU-only historical
baselines, Isolation Forest, timing-aware span graphs, and DBSCAN incident
clustering. Open **Intelligence** or choose **Analyze trace** in Trace Explorer.
See the [Intelligence architecture, API, and evaluation guide](docs/intelligence.md).

### Reading trace timing

Open a trace in **Trace Explorer** to see its full-width waterfall. Select a
span to open the timing inspector below it. Switch between UTC and your local
time zone in the trace header. Compact durations use adaptive units, and
tooltips or technical details retain the recorded precision.

The observed duration runs from the earliest recorded start to the latest
recorded end. A span's exclusive duration excludes the union of its recorded
child intervals within its own bounds. The execution breakdown sums exclusive
work across spans. Parallel branches can contribute at the same instant, so
that sum can exceed elapsed time. Missing spans and clock skew can affect
these measurements. Recorded parent links and failure statuses support an
investigation, while application-level causality requires additional evidence.

Intelligence analyzes a bounded sample of retained traces. Historical
comparisons depend on enough comparable telemetry. Sampling Studio estimates
potential retention from the supplied inputs and leaves policy changes to
the operator.

For local performance measurements, supply-chain findings, and commands to
reproduce the disposable load tests, see the [hardening report](docs/hardening.md).
