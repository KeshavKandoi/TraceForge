# Platform-independent Integrations audit

## What changed

Integrations now follows three steps. Select the runtime, framework and
execution environment. Install, configure and start the application. Verify a
fresh application trace. The previous flow had four numbered sections, four
selection controls in the first step and four provider-specific deployment
choices. The current first step has three controls for a conventional Node.js
or Python app, with the package manager beside installation. Docker,
Compose, managed hosting, virtual machines, Kubernetes, serverless, edge and
browser choices are execution environments. Provider names appear in the
optional compatibility guide.

The setup block is the sole display of credentials. It masks them by default
and shows the workspace-specific environment on demand. Browser and static
site setups render no credential block. The edge and serverless paths use
standard OpenTelemetry settings. Debug export logging is opt-in. The Node
preload is merged with existing options when supplied, and the pre-existing
provider path uses exporter configuration instead.

A recognizable Python startup command keeps its arguments and any existing
uv or Poetry launcher. Exec-form Docker CMD and ENTRYPOINT arrays retain
their shape and argument boundaries. Node and Next.js keep their launch
command and read the preload in the process environment. Shell wrappers and
unrecognized Python commands need a manual edit at the point where the app
starts. Defaults are examples linked to the framework. Dependency instructions
identify the manifest or lockfile used in the build and the application image
that must contain the SDK.

Verification reads trace details through the same API used by Trace Explorer.
Application evidence must match the selected service and follow the start of
verification. The automatic check lists 12 recent traces and inspects up to
four fresh candidates concurrently. A diagnostic receipt has a separate
state. Changing the verification context cancels a pending lookup.
A missing retained trace can reflect sampling, low traffic, initialization
or export problems. The UI gives follow-up checks while avoiding a remote
installation claim.

## Platform compatibility and evidence

See `apps/web/app/runtime-compatibility/page.tsx` for the published guide
content, including official platform references and the Collector example.
The base protocol is uncompressed OTLP/HTTP protobuf at `/v1/traces`, with
a workspace ingestion key in Bearer authorization. An existing provider keeps
its own sampler and exporters. Add TraceForge as a trace destination on
that provider or in its Collector pipeline.

Cloudflare's custom telemetry receiver requires OTLP/HTTP JSON. A local
Collector Contrib 0.128.0 fixture used the guide's configuration to accept
an authenticated JSON request, convert it to uncompressed protobuf, and
export it to the TraceForge API. The API rejected direct JSON and gzipped
protobuf. In a second run, the Collector used the first workspace's
ingestion key. A source-supplied workspace attribute could not redirect
ownership, and the second authenticated workspace received a 404 when
querying the exact trace ID. An empty authenticated request succeeded at the
Collector receiver. Cloudflare account-level delivery was not exercised.
[Cloudflare custom receiver requirements](https://developers.cloudflare.com/observability/export/opentelemetry/#custom-receiver-requirements)

Cloudflare Pages Functions and Workers have no verified TraceForge SDK
preload path. Cloudflare Containers and Google Cloud Run can use the
application-container model, with platform lifecycle and secret configuration.
AWS Lambda, Vercel Functions and Azure Functions have provider-documented
OpenTelemetry options. The guide describes exporter or Collector paths and
invocation-aware flushing. Hosted lifecycle behavior, exporter support and
trace delivery remain unverified for those environments. Static browsers
receive no server-side SDK instructions or workspace ingestion credential.

Earlier compatibility evidence for Python versions, frameworks, Node minors,
package managers, providers and Next.js is recorded in
[sdk-integration.md](sdk-integration.md). This audit installed Python 0.1.4 and
Node.js 0.1.7 release artifacts into fresh local projects and exercised ordinary
HTTP startup, stock OpenTelemetry export, framework requests and scheduled jobs.
Docker Python and Node applications delivered traces retrievable from the
local Lite API and ClickHouse. The current request tests do not cover every
runtime and framework combination in the compatibility matrix.

## Local verification

- The full regression suite using the freshly installed artifacts reported 95
  passed and 14 opt-in skips. This covered independent OpenTelemetry
  export, PostgreSQL and ClickHouse workspace isolation, SDK storage, and
  WorkForge-style scheduled operations. Four separate Next.js 16 fixture
  checks passed for production preload, existing provider preservation and
  Sentry cases.
- The local Docker applications delivered trace IDs
  `ede2e8148e1657c53e91c17fe9606d1c` (Python) and
  `1850c43fc7478f8025758bf4c60e8048` (Node). The separate Collector
  conversion fixture retrieved `abcdabcdabcdabcdabcdabcdabcdabcd`.
  The initial container harness needed corrections to config extraction
  and startup readiness. The final delivery and isolation checks passed.
- Chromium exercised the three-step workflow, verified diagnostic versus
  application evidence, checked the browser credential block was absent, and
  completed 139 viewport and browser-zoom checks without page-level overflow.
  The matrix covered 320–1920 px and native desktop zoom through 200%.

## Changed files

- `apps/web/app/workspace/integration-guide.tsx` for onboarding and verification.
- `apps/web/app/runtime-compatibility/page.tsx` for runtime evidence, official
  platform references and the Collector configuration.
- `apps/web/app/style.css` and `apps/web/app/workspace/dashboard.tsx` for layout
  and navigation.
- `tests/browser/auth.cjs` and `tests/browser/responsive.cjs` for the customer
  flow, runtime guidance, responsive cases and zoom.

Changes are local. The API contract, database schema and SDK distributions are unchanged.
