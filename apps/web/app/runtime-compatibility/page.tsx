import Link from "next/link";

const bridge = `extensions:
  bearertokenauth/source:
    token: \${env:SOURCE_INGESTION_TOKEN}
receivers:
  otlp/source:
    protocols:
      http:
        endpoint: 0.0.0.0:4318
        auth:
          authenticator: bearertokenauth/source
exporters:
  otlphttp/traceforge:
    traces_endpoint: \${env:TRACEFORGE_OTLP_ENDPOINT}
    compression: none
    headers:
      Authorization: "Bearer \${env:TRACEFORGE_INGESTION_KEY}"
service:
  extensions: [bearertokenauth/source]
  pipelines:
    traces:
      receivers: [otlp/source]
      exporters: [otlphttp/traceforge]`;

export default function RuntimeCompatibility() {
  return <main className="content">
    <Link href="/workspace?view=integrations">Back to Integrations</Link>
    <h1>Runtime compatibility</h1>
    <section className="panel">
      <h2>Application runtimes</h2>
      <p>Conventional application processes can use the TraceForge launcher or Node preload. Applications with their own provider can use a standard exporter or Collector while keeping their existing instrumentation and sampling.</p>
      <dl className="runtime-matrix">
        <div><dt>Python 3.10–3.14</dt><dd>Wheel installation verified across the range. FastAPI, Flask, Django, standalone HTTP and scheduled job delivery verified on representative combinations.</dd></div>
        <div><dt>Node.js 22.15+ in the 22.x line</dt><dd>Representative Node 22, CommonJS, ESM, Express and Fastify fixtures delivered traces. Fastify uses Node HTTP instrumentation. Keep your existing TypeScript runner or compilation step when it executes on Node. Arbitrary runners are unverified.</dd></div>
        <div><dt>Next.js 15 and 16</dt><dd>Representative development and production fixtures verified. Set NODE_OPTIONS before Next.js starts. Keep the SDK in a standalone runtime image. Use the existing exporter when the app owns an OpenTelemetry provider.</dd></div>
        <div><dt>Sentry and background workers</dt><dd>Sampled Sentry 10 server transactions were verified in Next.js 16 fixtures. Python APScheduler and production worker fixtures have separate coverage. Other provider, worker and lifecycle combinations require verification.</dd></div>
        <div><dt>Other OpenTelemetry languages</dt><dd>Use uncompressed OTLP/HTTP protobuf for traces, with workspace Bearer authorization. Standard exporter delivery was verified locally. Use a Collector when the source speaks a different transport or encoding.</dd></div>
        <div><dt>Browser or static site</dt><dd>The Python and Node SDKs are server-side. Instrument the backend serving the site and keep the workspace key there.</dd></div>
      </dl>
    </section>
    <section className="panel">
      <h2>Platform examples</h2>
      <p>These examples are based on official runtime documentation. Hosted TraceForge delivery for these environments is unverified.</p>
      <ul>
        <li>Cloudflare Workers export native traces as OTLP/HTTP JSON. Use a Collector for conversion. <a href="https://developers.cloudflare.com/observability/export/opentelemetry/#custom-receiver-requirements">Cloudflare export requirements</a></li>
        <li>Cloudflare Pages Functions run at the edge. Cloudflare documents Workers for persistent tracing. Use a Worker or instrument the backend API. <a href="https://developers.cloudflare.com/pages/functions/debugging-and-logging/">Pages Functions observability</a></li>
        <li>Cloudflare Containers and Google Cloud Run services run application images. Follow the container path for the process in the image. Handle startup, shutdown, runtime ports and secrets in the host configuration. <a href="https://developers.cloudflare.com/containers/">Cloudflare Containers</a> · <a href="https://docs.cloud.google.com/run/docs/container-contract">Cloud Run runtime contract</a></li>
        <li>AWS Lambda supports ADOT. Configure an invocation-aware exporter, or use an ADOT Collector that forwards to TraceForge. <a href="https://docs.aws.amazon.com/xray/latest/devguide/xray-services-adot.html">AWS OpenTelemetry support</a></li>
        <li>Vercel documents OpenTelemetry instrumentation for Node.js functions. Configure the exporter and invocation flush using that runtime. Its documented custom-span path excludes Edge. <a href="https://vercel.com/docs/tracing/instrumentation">Vercel instrumentation</a></li>
        <li>Azure Functions supports host and language-worker OpenTelemetry configuration. Use an exporter that can match the TraceForge transport or forward through a Collector. <a href="https://learn.microsoft.com/en-us/azure/azure-functions/opentelemetry-howto">Azure Functions OpenTelemetry</a></li>
      </ul>
    </section>
    <section className="panel" id="collector">
      <h2>Collector bridge for OTLP/HTTP JSON</h2>
      <p>Use a Collector distribution that includes the OTLP receiver, OTLP HTTP exporter and Bearer authentication extension. Place its receiver behind a trusted HTTPS endpoint that forwards the source Authorization header. Use a dedicated pipeline and exporter credential for each workspace.</p>
      <p>Set SOURCE_INGESTION_TOKEN independently of the TraceForge key. Use it in the hosted source’s Authorization header. Set TRACEFORGE_OTLP_ENDPOINT to the full workspace traces endpoint and TRACEFORGE_INGESTION_KEY to its ingestion key in the Collector environment.</p>
      <pre tabIndex={0}>{bridge}</pre>
      <p>For Cloudflare, enter the Collector URL ending in /v1/traces as the native destination. Enable traces, generate fresh traffic, and use the actual exported service.name in TraceForge verification. An empty provider test request checks endpoint reachability. Fresh traces in Trace Explorer confirm storage.</p>
    </section>
  </main>;
}
