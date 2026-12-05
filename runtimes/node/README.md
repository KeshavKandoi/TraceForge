# TraceForge for Node.js

Install the SDK in a Node.js 22 application.

```sh
npm install @traceforge-cloud/node
```

For pnpm or Yarn, use `pnpm add @traceforge-cloud/node` or `yarn add @traceforge-cloud/node`.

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

## Next.js App Router

Use the Node.js runtime. Set the DSN, service name and diagnostic toggle in
`.env.local` or your host environment. Remove the TraceForge preload from
`NODE_OPTIONS` so CLI and build subprocesses use their standard startup path.
Add `"@traceforge-cloud/node"` to `serverExternalPackages` in `next.config`.

Put `instrumentation.ts` beside the `app` directory, at the project root or
inside `src`.

```ts
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    await import("@traceforge-cloud/node");
  }
}
```

Run your usual Next.js dev, build and start scripts. For a standalone server,
inject the settings into the server process environment. Next.js supplies the
framework server spans. Undici supplies transport spans and propagates
trace context on actual network requests. Cached fetches require no outbound
transport span.

## Existing OpenTelemetry or Sentry instrumentation

Configure your existing provider's OTLP/HTTP protobuf exporter using the
endpoint and authorization header from the OpenTelemetry option in
**Workspace → Integrations**. Keep one provider and one set of instrumentations.
The TraceForge preload skips initialization if a provider is already registered.
Provider-specific filtering and exporter options apply when using that provider.

## Delivery and naming

Node HTTP/HTTPS and Undici propagate W3C trace context. Native fetch and
HTTP-based clients share these transports. Express and PostgreSQL have
additional instrumentation for compatible library versions.

Use static dotted labels such as `cache.lease.acquire` for custom operations.
The bundled exporter retains short lowercase labels and excludes sensitive
terms and identifier-shaped values. Keep user data, credentials and identifiers
out of span names. The exporter omits URLs, headers, SQL text, and payloads.

Check stderr for startup and delivery diagnostics. Use
`TRACEFORGE_LOG_EXPORTS=1` to show storage receipts. Set
`OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` and `OTEL_BSP_EXPORT_TIMEOUT` in milliseconds
to override the export and batch deadlines. `OTEL_TRACES_SAMPLER` is optional.
