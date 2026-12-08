# TraceForge for Node.js

Install the SDK in a Node.js 22.x application running 22.15 or later.

```sh
npm install @traceforge-cloud/node@0.1.5
```

Use `pnpm add @traceforge-cloud/node@0.1.5`, `yarn add @traceforge-cloud/node@0.1.5`,
or `bun add @traceforge-cloud/node@0.1.5` to install with those package managers.
Start the application with Node.js. Express and PostgreSQL instrumentation
are optional dependencies. HTTP and native fetch instrumentation also work
when the app omits optional dependencies. TraceForge keeps its OpenTelemetry
SDK dependency private to its package; do not add an app-level override for it.

## Plain Node.js, Express and Fastify

Copy the server settings from **Workspace → Integrations**.

```dotenv
TRACEFORGE_DSN="PRIVATE_DSN"
OTEL_SERVICE_NAME=my-app
TRACEFORGE_LOG_EXPORTS=1
NODE_OPTIONS="--require=@traceforge-cloud/node"
```

On a host that injects these settings, keep your usual startup command. Append
the preload to any existing `NODE_OPTIONS` flags. For local development, pass
the dotenv file directly to Node.

```sh
node --env-file=.env --require @traceforge-cloud/node server.js
```

Use your existing entry file. Node processes `--env-file` during startup.
`--env-file` is unsupported inside `NODE_OPTIONS`. When the preload is already
active, it can read its own settings from `.env` in the working directory.
Inherited values take precedence, including explicitly empty values. This
fallback loads only TraceForge settings, the service name, and the optional
sampler settings. Fastify HTTP request spans come from Node's HTTP layer.

## Next.js 15 and 16

Install the package in the application, then export the same four settings
shown above before starting the package manager or server. Run from the app
directory.

```sh
pnpm dev
# or
npm run dev

npm run build
npm run start
```

Next reads `.env.local` after Node processes `NODE_OPTIONS`. Use host
environment settings or load the four variables into your shell first.
For a trusted, shell-compatible file containing the four assignments, run

```sh
set -a
. /path/to/private-traceforge.env
set +a
pnpm dev
```

Append the TraceForge flag to any existing `NODE_OPTIONS` flags. If a launcher
changes directories, resolve the preload from the app directory first so
child processes can still find it.

```sh
preload_path="$(node -p 'require.resolve("@traceforge-cloud/node")')"
export NODE_OPTIONS="${NODE_OPTIONS:+$NODE_OPTIONS }--require=\"$preload_path\""
```

TraceForge activates in the Node.js serving process. Package-manager commands
and Next build workers can inherit the preload without starting a TraceForge
provider. Next creates framework request spans and Undici creates transport
spans for native fetch requests and propagates W3C context. Cached fetches
have no network transport span.

For Next standalone output, keep the SDK and its dependencies available to
the runtime. Next's output file tracing cannot discover a package used only
via `NODE_OPTIONS`. With the package available, use the generated
`node .next/standalone/server.js` entry point. Use `next start` for regular
Next output. Sentry forwarding also needs the app's matching
`@sentry/nextjs` package to be resolvable at runtime. If a standalone artifact
bundles Sentry into its server output, keep the matching package available
alongside the artifact.

The preload recognizes the standard Next.js 15/16 Node server launch paths and
default production build directory. Development worker identification uses
Next's internal startup messages, so recheck compatibility when upgrading
Next. Edge, browser, and static output cannot use a Node preload. Custom
servers and production layouts outside those launch paths can use Next's
[instrumentation hook](https://nextjs.org/docs/app/api-reference/file-conventions/instrumentation)
if the application owns provider setup. For that fallback, remove the
TraceForge flag from `NODE_OPTIONS`, add `"@traceforge-cloud/node"` to
`serverExternalPackages`, and import the SDK from the Node branch of
`instrumentation.ts` after Next has loaded the environment.

```ts
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    await import("@traceforge-cloud/node");
  }
}
```

### Sentry and existing OpenTelemetry providers

When a Next instrumentation hook exists, TraceForge waits until the server
handles requests. If the hook leaves no provider registered, TraceForge
initializes its provider after the first response. An existing provider
continues to own sampling and propagation. Providers started by detached
background work should use the existing-provider setup below.

Sentry 10 can register a provider and record sampled transactions even
when its transport DSN is missing. TraceForge can forward those transactions
using the same event path as a client with a DSN. For the client without
a DSN, TraceForge can install Sentry's configured native-fetch integration
if Sentry skipped installing it. Sentry's own propagation rules still
apply, including its restriction on outgoing headers without a DSN.
Next apps that use TraceForge's own provider use W3C propagation.

If Next.js 15 or 16 resolves OpenTelemetry API 1.10.0 while Sentry uses
1.9.1, TraceForge aligns the Next.js Node tracing imports with Sentry's API.
This uses Node's module resolution hooks and needs Node.js 22.15 or later
for this version combination. The Sentry provider, context manager, and
propagator continue to own tracing.

TraceForge uses Sentry's
[`beforeSendEvent` client hook](https://github.com/getsentry/sentry-javascript/blob/10.78.0/packages/core/src/client.ts)
to forward sampled server transactions after Sentry's transaction filters
run. Sentry continues sending its original
events. Forwarded spans retain their trace and parent IDs and go through
TraceForge's attribute allowlist. Spans with invalid Unix timestamps are
skipped and counted in export diagnostics. Sentry controls sampling and fetch
instrumentation in this mode. TraceForge attaches when the initialized
client becomes visible during request handling, so startup and the first
request can fall outside coverage. Disabled Sentry tracing stays disabled.
The adapter handles Sentry transactions
and their child spans. Sentry errors, logs, and separately streamed spans
stay with Sentry.

For a plain Node.js application that initializes its own OpenTelemetry or
Sentry provider after preloads, keep the application’s normal startup and use
its existing provider. Existing OpenTelemetry providers can send to TraceForge through an
OTLP/HTTP protobuf exporter configured at provider creation. If the app
already exports OTLP, use its Collector to add a TraceForge destination
while retaining the existing exporters. Get the endpoint and authorization
header from the OpenTelemetry option in **Workspace → Integrations**.
OpenTelemetry JavaScript 2.x removed late `addSpanProcessor()` registration,
and 3.x also takes processors at construction. Sentry 10 accepts
`openTelemetrySpanProcessors` in `Sentry.init()`, which selects its full
OpenTelemetry provider. The transaction adapter keeps Sentry's current
provider and uses its event API. See the
[OpenTelemetry 2.x migration guide](https://github.com/open-telemetry/opentelemetry-js/blob/main/doc/upgrade-to-2.x.md)
and the [Sentry 10 initialization options](https://github.com/getsentry/sentry-javascript/blob/10.78.0/packages/node-core/src/types.ts).

### Verified configurations

- Next.js 15.5.29 and 16.4.6 Node App Router fixtures delivered decoded
  OTLP traces with npm and pnpm dev, a normal build, and npm start. The
  Next.js 16 fixture also passed with Turbopack.
- An unchanged DevTrack checkout at `0c0dca0`, with Next.js 16.4.6 and
  Sentry 10.78.0, delivered matching Sentry and OTLP span IDs under
  `pnpm dev`, `npm run dev`, `npm run start`, and the standalone server.
  The test used its existing debug health route with a local Supabase
  stand-in and verified that native fetch sent the matching Sentry trace
  context. A disposable TraceForge Lite backend retained the DevTrack
  development spans in ClickHouse.

## Delivery and naming

Node HTTP/HTTPS and Undici propagate W3C trace context. Native fetch and
HTTP-based clients share these transports. Express and PostgreSQL have
additional instrumentation for compatible library versions.

Use static dotted labels such as `cache.lease.acquire` for custom operations.
The bundled exporter retains short lowercase labels and excludes sensitive
terms and identifier-shaped values. Keep user data, credentials and identifiers
out of span names. Set the span attribute `traceforge.operation.source=explicit`
when you want Trace Explorer to label a static name as application-defined.
The exporter can retain framework route templates, destination hosts, allowlisted
database operations and HTTP status codes. It omits raw URLs and paths, headers,
SQL text and payloads. Next.js applications whose existing provider never emits
a route will still show a method-only label for that request.

Check stderr for startup and delivery diagnostics. Use
`TRACEFORGE_LOG_EXPORTS=1` to show export attempts and storage receipts.
In Sentry forwarding mode, TraceForge reports changing pipeline totals at
five-second intervals. A prepared transaction has reached Sentry event
processing. A forwarded transaction has passed Sentry's filters and reached
the TraceForge callback. Submitted spans have been offered to the batch
processor, which can drop spans when its queue fills. Only an explicit
storage receipt contributes to the retained count.

A direct `node -e` launch can test the Node provider independently of Next.
Use a separate directory for a delivery probe and export the four
variables before starting Node. Print-mode and package-script probes
inside Next projects still follow the framework's normal startup detection.

Set
`OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` and `OTEL_BSP_EXPORT_TIMEOUT` in milliseconds
to override the export and batch deadlines. `OTEL_TRACES_SAMPLER` is optional.

The TraceForge-owned provider applies the OpenTelemetry head sampler. In
Sentry forwarding mode, Sentry decides which transactions get sampled.
Lite can apply an additional deterministic trace-ID retention ratio at
ingestion. Standard can use a separately configured Collector tail policy
for errors, slow traces, and a share of ordinary traces. Sampling Studio
shows estimates. Applying a policy requires SDK, ingestion, or Collector
configuration. A Lite receipt with zero retained spans is distinct from
an authentication, network, or storage failure.

## Diagnose a connection

With 0.1.5 installed, run the following in the configured application directory.

```sh
npm exec --no -- traceforge doctor
npm exec --no -- traceforge doctor --send
```

With pnpm or Yarn, use `pnpm exec traceforge doctor --send` or
`yarn run traceforge doctor --send`. With pnpm 12, review any blocked
dependency scripts and follow your project’s `allowBuilds` policy. The tested
package works with the `protobufjs` install script denied. The first command checks local configuration. The
second sends one synthetic span and reports whether ingestion acknowledged it.
Lite can report storage synchronously. Standard uses a collector, so check
the exact trace ID in **Workspace → Integrations** after processing. To verify
real application instrumentation, also generate a normal request and find the
new service span in Trace Explorer.

Node 20, Node 24 and the native Bun runtime are outside the package’s support
range. Bun 1.4.5 installed the tarball and ran the diagnostic command under
Node.js 22. Run the application on Node.js when using Bun to install dependencies.
Run `make sync-node-runtime` after editing the canonical preload. CI checks the
public download against the package source byte for byte.
