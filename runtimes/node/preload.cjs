const dsn = process.env.TRACEFORGE_DSN;
if (dsn) startTracing(dsn);

function startTracing(value) {
  const { endpoint, key } = connection(value);
  const { readFileSync } = require("node:fs");
  const { basename } = require("node:path");
  const { OTLPTraceExporter } = require("@opentelemetry/exporter-trace-otlp-proto");
  const { HttpInstrumentation } = require("@opentelemetry/instrumentation-http");
  const { resourceFromAttributes } = require("@opentelemetry/resources");
  const { NodeSDK } = require("@opentelemetry/sdk-node");
  const { BatchSpanProcessor } = require("@opentelemetry/sdk-trace");

  let packageName;
  try {
    packageName = JSON.parse(readFileSync("package.json", "utf8")).name;
  } catch {
    // The runtime also supports applications with no package manifest.
  }
  const serviceName = process.env.OTEL_SERVICE_NAME ||
    (typeof packageName === "string" && packageName) || basename(process.cwd()) || "node-app";

  const exporter = new OTLPTraceExporter({
    url: endpoint.href,
    headers: { Authorization: `Bearer ${key}` },
    compression: "none",
    timeoutMillis: 3000,
  });
  const safeExporter = {
    export(spans, callback) {
      const sanitized = spans.map(span => {
        const attributes = {};
        for (const key of ["http.request.method", "http.method", "http.response.status_code", "http.status_code"]) {
          const value = span.attributes[key];
          if (value !== undefined) attributes[key] = value;
        }
        const method = attributes["http.request.method"] ?? attributes["http.method"];
        return {
          ...span,
          name: typeof method === "string" && /^[A-Z]{1,16}$/.test(method) ? `HTTP ${method}` : "HTTP request",
          attributes,
          events: [],
          links: [],
          status: { code: span.status.code },
          spanContext: () => span.spanContext(),
        };
      });
      exporter.export(sanitized, callback);
    },
    shutdown: () => exporter.shutdown(),
  };

  process.env.OTEL_METRICS_EXPORTER = "none";
  process.env.OTEL_LOGS_EXPORTER = "none";
  const sdk = new NodeSDK({
    autoDetectResources: false,
    resource: resourceFromAttributes({ "service.name": serviceName }),
    spanProcessors: [new BatchSpanProcessor({
      exporter: safeExporter,
      scheduledDelayMillis: 1000,
      exportTimeoutMillis: 4000,
    })],
    instrumentations: [new HttpInstrumentation({ disableOutgoingRequestInstrumentation: true })],
  });
  sdk.start();
  process.once("beforeExit", () => void sdk.shutdown().catch(() => {}));
}

function connection(value) {
  try {
    const endpoint = new URL(value);
    const key = decodeURIComponent(endpoint.hash.slice(1));
    const local = endpoint.origin === "http://127.0.0.1:8000";
    if ((!local && endpoint.protocol !== "https:") || endpoint.username || endpoint.password ||
        endpoint.pathname !== "/v1/traces" || endpoint.search || !/^[A-Za-z0-9._~-]{32,256}$/.test(key)) {
      throw new Error();
    }
    endpoint.hash = "";
    return { endpoint, key };
  } catch {
    throw new Error("Invalid TRACEFORGE_DSN. Copy the connection URL from TraceForge Integrations.");
  }
}
