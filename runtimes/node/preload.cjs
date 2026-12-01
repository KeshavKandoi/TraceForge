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

  const exportTimeout = timeoutSetting("OTEL_EXPORTER_OTLP_TRACES_TIMEOUT", 60_000);
  const batchTimeout = timeoutSetting("OTEL_BSP_EXPORT_TIMEOUT", exportTimeout + 5_000);
  if (batchTimeout <= exportTimeout) {
    throw new Error("OTEL_BSP_EXPORT_TIMEOUT must exceed OTEL_EXPORTER_OTLP_TRACES_TIMEOUT.");
  }
  const logSuccess = process.env.TRACEFORGE_LOG_EXPORTS === "1";

  const exporter = new OTLPTraceExporter({
    url: endpoint.href,
    headers: { Authorization: `Bearer ${key}` },
    compression: "none",
    timeoutMillis: exportTimeout,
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
          resource: span.resource,
          instrumentationScope: span.instrumentationScope,
          parentSpanContext: span.parentSpanContext,
          kind: span.kind,
          startTime: span.startTime,
          endTime: span.endTime,
          droppedAttributesCount: span.droppedAttributesCount,
          droppedEventsCount: span.droppedEventsCount,
          droppedLinksCount: span.droppedLinksCount,
          name: typeof method === "string" && /^[A-Z]{1,16}$/.test(method) ? `HTTP ${method}` : "HTTP request",
          attributes,
          events: [],
          links: [],
          status: { code: span.status.code },
          spanContext: () => span.spanContext(),
        };
      });
      const started = performance.now();
      try {
        exporter.export(sanitized, result => {
          const summary = `${spans.length} span(s) in ${Math.round(performance.now() - started)} ms`;
          if (result.code === 0) {
            if (logSuccess) console.info(`[TraceForge] OTLP export acknowledged: ${summary}`);
            callback(result);
            return;
          }
          const reason = exportFailure(result.error);
          console.warn(`[TraceForge] OTLP export failed: ${reason}; ${summary}`);
          // Do not pass response bodies or transport objects to SDK diagnostics.
          callback({ code: result.code, error: new Error(reason) });
        });
      } catch {
        console.warn(`[TraceForge] OTLP export failed: serialization or exporter error; ${spans.length} span(s)`);
        callback({ code: 1, error: new Error("TraceForge could not submit the OTLP batch") });
      }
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
      exportTimeoutMillis: batchTimeout,
    })],
    instrumentations: [new HttpInstrumentation({ disableOutgoingRequestInstrumentation: true })],
  });
  sdk.start();
  process.once("beforeExit", () => void sdk.shutdown().catch(() => {
    console.warn("[TraceForge] Telemetry shutdown did not complete");
  }));
}

function timeoutSetting(name, fallback) {
  const value = process.env[name];
  if (!value) return fallback;
  if (!/^\d{1,6}$/.test(value) || Number(value) < 1000 || Number(value) > 300_000) {
    throw new Error(`${name} must be an integer from 1000 to 300000 milliseconds.`);
  }
  return Number(value);
}

function exportFailure(error) {
  const code = error?.code;
  if (Number.isInteger(code) && code >= 300 && code <= 599) {
    if (code === 401 || code === 403) return `HTTP ${code} (check the workspace DSN)`;
    return `HTTP ${code}`;
  }
  if (error?.message === "Request timed out" || code === "ETIMEDOUT") return "request timed out";
  if (error?.message === "Export failed with retryable status") return "retryable response exhausted export budget";
  if (["ENOTFOUND", "EAI_AGAIN", "ECONNREFUSED", "ECONNRESET"].includes(code)) return `network error (${code})`;
  if (["CERT_HAS_EXPIRED", "SELF_SIGNED_CERT_IN_CHAIN", "UNABLE_TO_VERIFY_LEAF_SIGNATURE"].includes(code)) {
    return "TLS certificate verification failed";
  }
  return "exporter or network error";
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
