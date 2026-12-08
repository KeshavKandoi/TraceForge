# TraceForge SDK integration and release verification

The local release candidates are `traceforge-observability` **0.1.4** and
`@traceforge-cloud/node` **0.1.7**. Build and validate both packages before
releasing them or deploying the Integrations page that references their CLIs.

## Install and run

- [Node.js, Next.js, Sentry and existing OpenTelemetry](../runtimes/node/README.md)
- [Python, frameworks, environment files and existing providers](../runtimes/python/README.md)
- [Standard and Lite deployment operations](operations.md)

Install into the application’s dependency manifest, rebuild the same service
that handles requests, and set the credentials in its server environment. A
local install does not change a Render, Railway, Docker or Vercel deployment.
For Docker, pass the server variables via `docker run --env-file` or use the
application service’s `env_file` or secret configuration in Compose. On Render
or Railway, update the backend service’s build dependencies, environment and
start command. For managed or serverless Next.js deployments, first check that
the host launches the process with the preload and resolves the package. Use an
explicit Next.js instrumentation hook or an existing provider where the host
controls startup. The Edge runtime cannot use the Node preload.

| Variable | Purpose |
| --- | --- |
| `TRACEFORGE_DSN` | Server-only workspace ingest URL and credential. |
| `OTEL_SERVICE_NAME` | Name to select in Integrations and Trace Explorer. Set it explicitly in hosted deployments. |
| `NODE_OPTIONS` | Preserve existing flags and append `--require=@traceforge-cloud/node`. Supply it before Node starts. |
| `TRACEFORGE_LOG_EXPORTS` | Set to `1` for acknowledgement details on stderr. |
| `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` | Transport budget in milliseconds. Defaults to 60,000. |
| `OTEL_BSP_EXPORT_TIMEOUT` | Batch timeout in milliseconds. Defaults to the transport budget plus 5,000. |

When the platform supplies a provider, configure its OTLP/HTTP protobuf exporter
at initialization. Python’s concrete OpenTelemetry SDK provider also exposes
`add_span_processor` publicly. Add the processor only once through that provider
and manage its lifetime with the original SDK. The OpenTelemetry API’s generic
provider interface cannot guarantee this method exists. Current JavaScript
providers accept processors at construction. Use a Collector fan-out when the
application already has an OTLP destination and needs to retain it. Keep the
existing provider, context manager, sampling policy, and propagation setup.

Use the traces URL ending in `/v1/traces`, the generated Bearer authorization
header, and `none` compression for the TraceForge receiver. The receiver accepts
uncompressed OTLP/HTTP protobuf only. A self-hosted Standard collector has its own
listeners and protocol configuration.

## Verify and troubleshoot

Run the installed diagnostic without `--send` to check local setup. With
`--send`, it attempts one unique synthetic trace for the configured service.
An accepted response establishes authenticated OTLP intake. A Lite receipt can
confirm storage or report zero retained spans. Standard acknowledges at the
collector boundary. The SDK reports storage as unverified until the trace can
be queried.

In the target workspace’s Integrations page, enter the same service and paste the
printed trace ID. Verification checks that exact ID for a matching fresh span
within 15 minutes. The workspace’s history indicator covers the entire workspace.
The probe exercises export and retrieval. Application startup and framework
instrumentation need independent evidence from the application’s stderr and a
normal request in Trace Explorer. With an existing OpenTelemetry exporter, use
a fresh trace ID from that application.

| Symptom | What to check |
| --- | --- |
| `pip` missing | Use the virtual environment’s `python -m pip`, `python3 -m pip` or Windows `py -m pip`. |
| `python` or `npm` missing | Install the compatible interpreter and use the application’s intended virtual environment or Node version manager. |
| Resolver rejects installation | Run `python -m pip check` or `npm ls` and inspect the package manager’s resolver error. Preserve existing pins unless separately reviewed. |
| Package installed and app emits no spans | Check the actual server process, startup prefix, SDK-disable setting, sampler, and whether another tool owns the provider. |
| Unauthorized or revoked DSN | Copy fresh workspace settings and replace the secret on the intended service. |
| Timeout or backend unavailable | Check the application’s network path, TLS and backend readiness. Cold starts can delay intake. |
| Partial OTLP rejection or storage unavailable | Check the receiver receipt or ingestion health. For Standard, check collector and ClickHouse health separately. |
| Accepted but query fails | Check the service name and workspace, then retry after collector processing. A Lite receipt with zero retained spans can reflect sampling. |

## Operation naming and scheduled jobs

The published Python 0.1.2 wheel and Node 0.1.5 tarball were inspected
directly. Their exporters kept HTTP method and status but dropped route and
destination metadata and did not record preflight evidence. Updated backend
queries alone cannot restore those attributes for data already stored.

Trace Explorer uses the captured route template, redacted path shape,
destination, framework handler, job function or database system as evidence.
For example, a POST to a conventional login route gets **Sign-in request**.
HTTP 401 displays **Failed** and HTTP 202 displays **Accepted**. A successful
HTTP response describes the transport outcome. A trace without outcome
evidence displays **Outcome unconfirmed**. Known GitHub operations use the
destination, method and exact endpoint template.
[GitHub Git reference endpoints](https://docs.github.com/en/rest/git/refs)

For an application-defined operation, use a static dotted span name and
`traceforge.operation.source=explicit`, or supply a static dotted
`traceforge.operation.name` attribute such as `commit.schedule.execute`.
Keep credentials and user data out of span names and attributes. Operation
search also matches the recorded name, route and destination. Route and
Destination filters target exact values on a span in the trace.

**Hide preflight and unclassified OPTIONS** hides confirmed CORS preflight
and legacy root OPTIONS spans without enough evidence to classify them.
When capture can verify an ordinary OPTIONS request, that request stays
visible. It is possible for an older ordinary OPTIONS request to be hidden
because its SDK did not collect that distinction.

The Python launcher traces APScheduler 3.x thread and asyncio job execution.
Each delayed job starts its own trace. Instrumented outbound calls and
database operations share the job context. If an application carries the
scheduling span context, it can explicitly link the job to that trace.
APScheduler 4 and custom executors are outside verified coverage.

SDK exporters retain route templates and destination names, against an
allowlist for external raw-path shapes. They discard raw request targets,
query values, headers, SQL statements, database parameters, job IDs and job
arguments. Lite ingestion and the bundled Standard collector drop raw HTTP
targets and headers from incoming telemetry. Existing exporter users should
continue to ensure their custom span names and arbitrary attributes contain
only safe telemetry.

Existing traces can display richer labels when they already contain suitable
structured attributes. Any route, destination or job context dropped at
export cannot be recovered. Use updated SDK and TraceForge application builds
for new captures. Keep the existing OpenTelemetry provider when it already
owns tracing.

## Deployment onboarding

Commit the dependency declaration and startup configuration in the application
repository. Leave virtual environments, node_modules and secret env files out of
Git. A package installed with pip affects its current environment only. Include
the selected TraceForge extras in requirements.txt or pyproject.toml. Commit the
lockfile when using uv, Poetry, npm, pnpm or Yarn.

For an application image, keep the dependency-install step that reads the
manifest. Change the command that actually starts the app. This FastAPI example
uses the same module and Uvicorn flags in both commands.

```dockerfile
# Before
CMD ["uvicorn", "YOUR_MODULE:app", "--host", "0.0.0.0", "--port", "8000"]
# After
CMD ["traceforge-run", "python", "-m", "uvicorn", "YOUR_MODULE:app", "--host", "0.0.0.0", "--port", "8000"]
```

For Compose, put the startup override under the application service’s command
only if Compose already owns it. Use env_file or the deployment service’s
secret settings. Add NODE_OPTIONS at runtime for Node and Next.js, preserving
existing flags. Install the SDK into the final Node image so the preload is
resolvable by the running process. Rebuild and restart the same service, then
verify a diagnostic trace and a normal application trace separately.

Use the native Start Command on Render native runtime. Render Docker uses the
application image CMD unless a Docker Command override is set. On Railway,
check the effective service Start Command. On a VM, edit the service manager’s
command using the installed environment path. On Kubernetes, check image CMD
and any Deployment command and args overrides. The serverless option applies
to applications with a compatible existing OpenTelemetry exporter or Collector.
[Render Docker](https://render.com/docs/docker) · [Railway build and start commands](https://docs.railway.com/guides/build-and-start-commands) · [Vercel OpenTelemetry](https://vercel.com/docs/tracing)

APScheduler emits an execution span after the function returns, raises or is
cancelled. Currently running jobs do not appear as stored spans. A normal return
reports execution completed. An application can set
`traceforge.job.business_outcome` to `completed` or `failed` on the active job span
when it has confirmed that outcome, and set `traceforge.job.attempt` when it knows
the attempt number. APScheduler does not report an automatic retry count here.
TraceForge keeps a bounded exception category and omits messages and traceback
contents. The ASGI transport filter changes only waterfall visibility and hides
leaf transport spans so their descendants remain available.

## Local verification for 0.1.4 and 0.1.7

Installed the built Python wheel and Node tarball in disposable environments.
The Python fixture accepted an authentication request, ran synchronous and
asynchronous APScheduler jobs, stored the schedule and execution state in
SQLite, and performed repository lookup, commit creation, and a reference
update through a local GitHub stand-in. It also exercised named Supabase,
Google Calendar, Gmail and Gemini calls through the local proxy. Job execution
and registration remain distinct traces with a recorded span link. A legacy
FastAPI fixture verified both ASGI transport labels in ClickHouse. A disposable
Docker image installed the wheel from requirements.txt and exported an HTTP 401
from its instrumented CMD. No managed deployment or real provider was contacted.

| Three-service case | Trace ID | Services | Spans |
| --- | --- | ---: | ---: |
| Successful | `0a08a05f137cca47c4895bbba164f8ed` | 3 | 5 |
| HTTP failure | `0c872b7765bccf04b3c441b57b17c35a` | 3 | 5 |
| Slow | `a6f05f2f5f8f75423a31770d6d8e20` | 3 | 5 |
| Parallel | `72625019cb440a8d9f326a4cf149ef4a` | 3 | 9 |

These are local test trace IDs. Actual HTTP calls connected the gateway,
payment service and database fixture. Retained client/server parent IDs and
Service Map edges were checked. The scheduled execution trace IDs were
`6a1d4dadad302b30b33411441960f286` (async) and
`e0e1a85177adf5fb554414242523217c` (sync).

After publication, update the application manifest and lockfile to the new
version. Keep your installed Python integration extras. For example, an
application using HTTPX and SQLAlchemy can use the following commands in its
environment. Existing startups and server-side credentials still apply.

```sh
python -m pip install --upgrade 'traceforge-observability[httpx,sqlalchemy]==0.1.4'
python -m pip check
npm install @traceforge-cloud/node@0.1.7
```

## Audit findings and verification matrix

The old Python wheel resolved the OpenTelemetry API to 1.34.1 through SDK
1.34.1, so the exact FastAPI 0.142.2 and OpenTelemetry API 1.45.1 environment
failed to resolve. The new wheel permits SDK 1.44–1.46 and the corresponding
instrumentor families. The reported fixture resolved SDK 1.45.1 and
instrumentation 0.66b1, and passed the dependency check. Version 0.1.2 makes
Python instrumentors optional extras. FastAPI 0.142 and later use their native
instrumentation and skip the contrib middleware to avoid duplicate request
spans, even when the extra is installed. The Node package keeps its core
OpenTelemetry release train coordinated and makes Express and PostgreSQL
instrumentation optional.

The Python launcher used to attempt a second provider and change propagation
after an existing provider had already registered. The launcher lets the existing
startup hook run first, then yields to any active provider. A provider that the application installs
later cannot be anticipated reliably from the launcher, so use the existing
provider’s exporter in that configuration. Starting instrumentation before
Gunicorn’s master fork caused its workers to hang in the macOS fixture.
TraceForge now initializes inside the worker for normal Gunicorn starts.
Gunicorn application preloading is outside that automatic path.

The Node package previously accepted 22.x minors below the minimum of its
OpenTelemetry dependencies. Its engine range now starts at 22.15. The SDK does
not expand that range based on package-manager behavior. The public preload is
copied from the canonical file via `make sync-node-runtime` and checked byte
for byte in CI and in the manual release workflow.

### Earlier verification for 0.1.2 and 0.1.5

Install the SDK through the app’s dependency manifest and resolve it alongside
the app’s lockfile or constraints. The MeMorae reproduction constrained the
OpenTelemetry API to 1.45.1 and resolved SDK 1.45.1 from TraceForge’s range.

| Installed artifact | Locally verified against |
| --- | --- |
| Python wheel, OpenTelemetry 1.44.0 | FastAPI 0.115.14 with the FastAPI extra and Flask 3.0.3 on Python 3.10. |
| Python wheel, OpenTelemetry 1.45.1 | FastAPI 0.142.2 with the exact MeMorae API constraint. MeMorae's unchanged local `/health` route was exercised with its database-dependent lifespan disabled. |
| Python wheel, OpenTelemetry 1.46.1 | FastAPI 0.165.2, Django 5.2.20 and the standard OTLP exporter on Python 3.13. |
| Node tarball, Node 22.15 | Express 4.22.3 with an app dependency on API 1.9.1, and Fastify 5.12.8 with API 1.10.0. |
| Node tarball, Next.js | Next.js 15.5.29 and 16.4.6 integration fixtures. Unchanged DevTrack with Sentry 10.78.0 delivered a correlated debug health trace using local transport and a test Supabase endpoint. |
| Package managers | pip, uv and Poetry installed the Python distributions. npm, pnpm, Yarn Classic and Bun installed the tarball. The Node CLI ran on Node 22 in each case. |

The application-request checks used real OTLP ingestion into disposable
TraceForge Lite and ClickHouse, then retrieved the recorded span by trace ID.
The Next.js fixtures also check OTLP payload contents and provider preservation.

The following matrix records earlier verification. The current release storage regression runs against the installed wheel and tarball in CI.

| Combination | Evidence |
| --- | --- |
| macOS arm64, Python 3.10–3.13 | Wheel installation with existing application dependencies, dependency consistency and framework/database-library imports passed. |
| macOS arm64, Python 3.14.6 | Exact MeMorae dependency fixture passed. FastAPI, Flask and Django requests, Requests and SQLAlchemy/SQLite emitted traces in the disposable Lite delivery fixture. Standalone Redis, Psycopg and Psycopg2 operations emitted OTLP spans with query and key values omitted. |
| MeMorae `12d8857` | Installed its actual requirements with FastAPI 0.142.2 and OpenTelemetry API 1.45.1. Started the unchanged local API using its Dockerfile’s shared package path. A synthetic `GET /health` returned 200 and the exact propagated trace was queried in Standard ClickHouse with four spans. Hosted MeMorae remains untested. |
| Python pip, uv, Poetry | Wheel installed with uv and Poetry 2.5.2. Poetry’s resolver asserted when given the macOS `/tmp` symlink as an absolute wheel path. A project-relative wheel path passed with the same dependencies. Source distribution installed with `python -m pip` and passed its dependency check and entry-point smoke test. |
| Uvicorn reload subprocess, Gunicorn workers | FastAPI delivered propagated request traces from Uvicorn reload mode and two Gunicorn workers using Uvicorn’s worker class. Gunicorn `preload_app` remains outside verified coverage. |
| Node.js 22.22.3 | Packaged CommonJS and ESM, HTTP, native fetch, outbound context, restart/flush, provider preservation, Next.js development and production fixtures. Express 5.3.0 exported framework and HTTP spans, and Fastify 5.12.8 exported HTTP spans. |
| Node 20.20.2, 24.23.0, native Bun 1.4.5 | Diagnostic correctly rejects these configurations. |
| npm 10.9.8, pnpm 12.8.1, Yarn Classic 1.22.22, Bun 1.4.5 | Tarball installed and executable ran using Node.js 22. pnpm fixture used an explicit deny entry for the transitive protobufjs install script. |
| Next.js 15.5.29 App Router | Seven fixture cases passed. Four Sentry cases require a Next fixture that includes Sentry. |
| Next.js 16.4.6 App Router | Eleven fixture cases passed, including Sentry compatibility and an existing OpenTelemetry provider. |
| Next.js 15.5.29 and 16.4.6 Pages Router | All four fixture cases passed. Development and production API routes exported propagated outbound fetch spans. |
| DevTrack `0c0dca0` and Next.js 16.4.6 | Source archived unchanged. `npm run dev`, `pnpm dev`, `npm run build`, `npm start` and standalone Node produced the expected results with the locally packaged preload. The pnpm rerun disabled automatic reinstallation of the copied dependencies via its documented [dependency check setting](https://github.com/pnpm/pnpm/blob/main/pnpm/docs/settings/build.md#verifydepsbeforerun). The local receiver decoded the propagated traces and found unique span IDs. A separate standalone request returned 200 and was retrieved by its exact propagated ID from Standard ClickHouse with four spans. |
| Lite | Packaged diagnostics and application instrumentation delivered through authenticated ingestion to disposable ClickHouse. Exact trace IDs were independently queryable. Tested invalid credentials, tenant isolation, retry, storage outage and recovery. |
| Standard | TraceForge’s authenticated OTLP endpoint acknowledged the synthetic packet. The disposable Standard collector wrote it to ClickHouse, and the trace query independently returned the exact ID. |
| Browser | Chromium verified authentication navigation and service-specific retrieval. A missing trace, mismatched service and stale span failed verification. |
| Linux, Windows | Hosted CI matrix configured for package smoke tests. Current candidate runs on those platforms are pending. |
| Coverage still pending | Celery SDK launcher, hosted serverless, and systematic SDK outage/overhead comparisons. |

PR #1 was closed unmerged. Its remote branch contained the previous SDK
compatibility work and was deleted. The previous PR’s Python 3.10–3.14
package checks and general CI checks passed. No matching local branch existed.

No source or deployment changes were made to DevTrack or MeMorae. No
candidate packages were published, no deployment was made, and database
tests used disposable local instances.

## Previous release verification

The backend suite passed 82 tests with disposable PostgreSQL and ClickHouse.
Fourteen opt-in cases were skipped in that run. Separate Next.js runs passed
22 cases across the two versions, with four Sentry cases skipped on Next.js 15.
The local Lite load benchmark was run separately. The standalone Node test suite,
web type checking and production build, Chromium authentication and
verification cases, strict Twine checks, and npm package inspection passed.
Tests for existing startup hooks caught a Homebrew regression during
development. Running the existing hook before initialization resolved it. The
worker regression test uses independent HTTP connections to exercise both
Gunicorn workers even when one starts sooner.

Changed files include the Python launcher, startup hook, runtime and package
manifest, Node preload, package metadata and bin script, the public preload,
the Integrations component and its dashboard wiring, the CI and publication
workflows, the synchronization target, SDK guides, and backend and Chromium
tests. The SDK diagnostics and this guide are new. Ingestion, authorization,
query and storage implementations keep their existing interfaces.

## Previous local performance measurements

On an Apple M1 Pro (8 cores, 16 GiB, macOS arm64), an in-process ASGI client
submitted uncompressed OTLP batches of 50 spans to Lite through Docker-backed
ClickHouse. Each rate ran for three seconds with up to eight outstanding
requests.

| Offered spans/s | Acknowledged spans/s | POST p50 | POST p95 | Queried spans |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 100.0 | 19.5 ms | 20.0 ms | 300 |
| 500 | 499.8 | 13.4 ms | 28.8 ms | 1,500 |
| 1,000 | 999.6 | 11.3 ms | 16.9 ms | 3,000 |

The 1,000 spans/s window used 0.19 seconds of test/API process CPU and
reported 71.6 MiB lifetime peak RSS. No batches were rejected or skipped.
These numbers measure ingestion and storage in a short local workload.

DevTrack development smoke on the same system captured 48 successful
`/llms.txt` requests at concurrency four per condition. Under npm, baseline
p50/p95 were 11.77/21.77 ms, and with preload they were 28.13/263.20 ms.
Time to first successful request was 18.75 s baseline and 10.88 s with
preload. Single passes used different build-cache conditions, so these are
observations from the smoke test and cannot isolate SDK overhead. CPU,
memory and shutdown costs of the SDK itself remain unmeasured.

## Manual release after review

Build from the reviewed source and keep the resulting artifacts together.

```sh
make sync-node-runtime
cmp runtimes/node/preload.cjs apps/web/public/traceforge.cjs
mkdir -p dist/npm
npm ci --ignore-scripts --prefix runtimes/node
npm pack ./runtimes/node --pack-destination dist/npm
python -m venv .release-venv
. .release-venv/bin/activate
python -m pip install build twine
python -m build runtimes/python --outdir dist/python
python -m twine check --strict dist/python/*
```

Install the artifacts in clean temporary projects before publishing.

```sh
release_dir="$PWD/dist"
node_project="$(mktemp -d)"
cp "$release_dir/npm/traceforge-cloud-node-0.1.7.tgz" "$node_project/"
(cd "$node_project" && npm init -y && npm install ./traceforge-cloud-node-0.1.7.tgz && npm ls --all && npm exec --no -- traceforge doctor --help)
test_env="$(mktemp -d)"
python -m venv "$test_env/venv"
"$test_env/venv/bin/python" -m pip install "$release_dir/python/traceforge_observability-0.1.4-py3-none-any.whl" fastapi==0.142.2 opentelemetry-api==1.45.1
"$test_env/venv/bin/python" -m pip check
"$test_env/venv/bin/traceforge" doctor --help
```

Use the manually triggered Publish Instrumentation workflow with trusted
publishing, or these commands from an authorized registry environment.

```sh
npm publish ./dist/npm/traceforge-cloud-node-0.1.7.tgz --access public
python -m twine upload dist/python/traceforge_observability-0.1.4*
npm view @traceforge-cloud/node@0.1.7 version
python -m pip index versions traceforge-observability
```

For each target deployment, update its dependency manifest and lockfile to the
reviewed version, build the service with the generated server-side settings,
restart it, and verify a fresh service trace. For rollback, redeploy the last
known-good lockfile and settings. The preceding public versions are Node
0.1.6 and Python 0.1.3. These versions retain the previous operation coverage.
The package release does not require a database migration.
