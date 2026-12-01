// Canonical runtime. Keep apps/web/public/traceforge.cjs byte-identical.
const dsn = process.env.TRACEFORGE_DSN;
if (dsn) {
  try {
    startTracing(dsn);
    console.info("[TraceForge] HTTP tracing enabled");
  } catch (failure) {
    const reason = failure instanceof ConfigurationError ? failure.message : "runtime initialization failed";
    console.warn(`[TraceForge] HTTP tracing disabled: ${reason}`);
  }
} else if (process.env.TRACEFORGE_LOG_EXPORTS === "1") {
  console.info("[TraceForge] HTTP tracing disabled: TRACEFORGE_DSN is unset");
}

function ConfigurationError(message) {
  this.message = message;
}

function startTracing(value) {
  const { endpoint, key } = connection(value);
  const { readFileSync } = require("node:fs");
  const { basename } = require("node:path");
  const { ProtobufTraceSerializer } = require("@opentelemetry/otlp-transformer");
  const { ExpressInstrumentation } = require("@opentelemetry/instrumentation-express");
  const { PgInstrumentation } = require("@opentelemetry/instrumentation-pg");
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
    throw new ConfigurationError("OTEL_BSP_EXPORT_TIMEOUT must exceed OTEL_EXPORTER_OTLP_TRACES_TIMEOUT.");
  }
  const logSuccess = process.env.TRACEFORGE_LOG_EXPORTS === "1";

  const pending = new Set();
  const safeExporter = {
    export(spans, callback) {
      const sanitized = spans.map(span => {
        const attributes = {};
        for (const key of ["http.request.method", "http.method", "http.response.status_code", "http.status_code"]) {
          const value = span.attributes[key];
          if ((typeof value === "string" && /^[A-Z]{1,16}$/.test(value)) ||
              (Number.isInteger(value) && value >= 100 && value <= 599)) attributes[key] = value;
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
          name: typeof method === "string" && /^[A-Z]{1,16}$/.test(method) ? `HTTP ${method}` : span.instrumentationScope.name === "@opentelemetry/instrumentation-pg"
            ? "PostgreSQL operation" : "Application operation",
          attributes,
          events: [],
          links: [],
          status: { code: span.status.code },
          spanContext: () => span.spanContext(),
        };
      });
      const started = performance.now();
      const operation = Promise.resolve().then(() => {
        const payload = ProtobufTraceSerializer.serializeRequest(sanitized);
        if (!payload?.length) throw new Error("empty serialized protobuf batch");
        return deliver(endpoint, key, payload, spans.length, exportTimeout, ProtobufTraceSerializer);
      }).then(
        receipt => {
          if (receipt === "zero spans retained") {
            console.warn(`[TraceForge] OTLP batch decoded but retained no spans: ${spans.length} span(s)`);
          }
          if (logSuccess) {
            const elapsed = Math.round(performance.now() - started);
            console.info(`[TraceForge] OTLP export acknowledged: ${spans.length} span(s) in ${elapsed} ms; ${receipt}`);
          }
          callback({ code: 0 });
        },
        failure => {
          const reason = failure instanceof ExportFailure ? failure.message : "network or serialization error";
          console.warn(`[TraceForge] OTLP export failed: ${reason}; ${spans.length} span(s)`);
          callback({ code: 1, error: new Error(reason) });
        },
      ).finally(() => pending.delete(operation));
      pending.add(operation);
    },
    shutdown: async () => { await Promise.allSettled(pending); },
  };

  process.env.OTEL_METRICS_EXPORTER = "none";
  process.env.OTEL_LOGS_EXPORTER = "none";
  const sdk = new NodeSDK({
    autoDetectResources: false,
    resource: resourceFromAttributes({ "service.name": serviceName }),
    spanProcessors: [new BatchSpanProcessor({
      exporter: safeExporter,
      scheduledDelayMillis: 1000,
      maxQueueSize: 2048,
      maxExportBatchSize: 256,
      exportTimeoutMillis: batchTimeout,
    })],
    instrumentations: [new HttpInstrumentation(), new ExpressInstrumentation(), new PgInstrumentation()],
  });
  sdk.start();
  // Patch the built-ins before ESM resolves its HTTP exports.
  require("http");
  require("https");
  require("node:module").syncBuiltinESMExports();
  let shuttingDown;
  const flush = () => shuttingDown ??= sdk.shutdown().catch(() => {
    console.warn("[TraceForge] Telemetry shutdown did not complete");
  });
  process.once("beforeExit", () => void flush());
  for (const signal of ["SIGINT", "SIGTERM"]) {
    let deadline;
    const terminate = () => {
      clearTimeout(deadline);
      process.removeListener(signal, onSignal);
      process.kill(process.pid, signal);
    };
    const onSignal = () => {
      // Applications with signal handlers own their shutdown sequence.
      if (process.listenerCount(signal) > 1) return;
      if (deadline) return terminate();
      deadline = setTimeout(terminate, 10_000);
      void flush().finally(() => {
        if (process.listeners(signal).includes(onSignal)) terminate();
      });
    };
    process.on(signal, onSignal);
  }
}

function timeoutSetting(name, fallback) {
  const value = process.env[name];
  if (!value) return fallback;
  if (!/^\d{1,6}$/.test(value) || Number(value) < 1000 || Number(value) > 300_000) {
    throw new ConfigurationError(`${name} must be an integer from 1000 to 300000 milliseconds.`);
  }
  return Number(value);
}

function ExportFailure(message) {
  this.message = message;
}

async function deliver(endpoint, key, payload, spanCount, timeout, serializer) {
  const signal = AbortSignal.timeout(timeout);
  const { setTimeout: delay } = require("node:timers/promises");
  try {
    for (let attempt = 0; attempt < 3; attempt++) {
      const response = await fetch(endpoint, {
        method: "POST", redirect: "manual", signal, body: payload,
        headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/x-protobuf" },
      });
      if (response.status === 200) return await verifyReceipt(response, spanCount, serializer);
      await response.body?.cancel();
      if (attempt < 2 && [429, 502, 503, 504].includes(response.status)) {
        const retryAfter = response.headers.get("retry-after");
        const wait = retryAfter && /^\d{1,5}$/.test(retryAfter)
          ? Number(retryAfter) * 1000 : 250 * 2 ** attempt + Math.round(Math.random() * 150);
        await delay(wait, undefined, { signal });
        continue;
      }
      const hint = [401, 403].includes(response.status) ? " (check the workspace DSN)" : "";
      throw new ExportFailure(`HTTP ${response.status}${hint}`);
    }
  } catch (error) {
    if (signal.aborted) throw new ExportFailure("request timed out");
    throw error;
  }
}

async function verifyReceipt(response, spanCount, serializer) {
  if (response.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/x-protobuf") {
    await response.body?.cancel();
    throw new ExportFailure("unexpected OTLP response content type");
  }
  const reader = response.body?.getReader();
  const chunks = [];
  let size = 0;
  if (reader) {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > 65536) {
        await reader.cancel();
        throw new ExportFailure("OTLP response body exceeded limit");
      }
      chunks.push(value);
    }
  }
  let receipt;
  try {
    receipt = serializer.deserializeResponse(Buffer.concat(chunks, size));
  } catch {
    throw new ExportFailure("invalid OTLP response protobuf");
  }
  if (receipt?.partialSuccess?.rejectedSpans > 0) throw new ExportFailure("OTLP partial rejection");
  if (response.headers.get("x-traceforge-ingestion-mode") !== "lite") return "storage unverified";
  const decoded = response.headers.get("x-traceforge-decoded-spans");
  const stored = response.headers.get("x-traceforge-stored-spans");
  if (decoded !== String(spanCount) || !/^\d{1,4}$/.test(stored ?? "") || Number(stored) > spanCount) {
    throw new ExportFailure("inconsistent Lite ingestion receipt");
  }
  if (stored === "0") return "zero spans retained";
  return `storage acknowledged for ${Number(stored)} span(s)`;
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
    throw new ConfigurationError("Invalid TRACEFORGE_DSN. Copy the connection URL from TraceForge Integrations.");
  }
}
