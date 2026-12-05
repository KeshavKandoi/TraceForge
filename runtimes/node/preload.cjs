// Canonical runtime. Keep apps/web/public/traceforge.cjs byte-identical.
const initialized = Symbol.for("traceforge.node.initialized");
// Next's generated standalone server sets its config before importing the
// hook, but the external SDK may not see NEXT_RUNTIME.
const nextRuntime = process.env.NEXT_RUNTIME === "nodejs" || Boolean(process.env.__NEXT_PRIVATE_STANDALONE_CONFIG);

function initialize() {
  if (globalThis[initialized] || process.env.OTEL_SDK_DISABLED?.trim().toLowerCase() === "true") return;
  // Next loads its own dotenv files before calling instrumentation.register.
  if (!nextRuntime) loadLocalSettings();
  const dsn = process.env.TRACEFORGE_DSN;
  if (!dsn) {
    if (process.env.TRACEFORGE_LOG_EXPORTS === "1") {
      console.error("[TraceForge] Set TRACEFORGE_DSN in the process environment or application .env");
    }
    return;
  }
  try {
    // Older API versions share this registry but may be invisible through
    // this package's newer trace.getTracerProvider().
    if (globalThis[Symbol.for("opentelemetry.js.api.1")]?.trace) {
      console.error("[TraceForge] Existing OpenTelemetry provider detected. Configure its OTLP exporter for TraceForge.");
      return;
    }
    startTracing(dsn);
    globalThis[initialized] = true;
    if (process.env.TRACEFORGE_LOG_EXPORTS === "1") console.error("[TraceForge] HTTP tracing enabled");
  } catch (failure) {
    const reason = failure instanceof ConfigurationError ? failure.message : "runtime initialization failed";
    console.error(`[TraceForge] HTTP tracing disabled: ${reason}`);
  }
}

function loadLocalSettings() {
  try {
    const { readFileSync } = require("node:fs");
    const { parseEnv } = require("node:util");
    const settings = parseEnv(readFileSync(".env", "utf8"));
    for (const name of ["TRACEFORGE_DSN", "OTEL_SERVICE_NAME", "TRACEFORGE_LOG_EXPORTS",
      "OTEL_TRACES_SAMPLER", "OTEL_TRACES_SAMPLER_ARG"]) {
      if (process.env[name] === undefined && Object.hasOwn(settings, name)) process.env[name] = settings[name];
    }
  } catch (error) {
    if (error.code !== "ENOENT") console.error("[TraceForge] Could not read .env; check file permissions and format");
  }
}

// Only short, dotted operation labels qualify. Applications must supply static labels.
function operationName(name) {
  if (name.length <= 64 && /^[a-z]+(?:[._][a-z]+){1,7}$/.test(name) &&
      !/(?:^|[._])(?:authorization|bearer|cookie|credentials?|email|key|password|passwd|secret|token)(?:$|[._])/.test(name)) {
    return name;
  }
  return "Application operation";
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
  const { UndiciInstrumentation } = require("@opentelemetry/instrumentation-undici");
  const { context, SpanKind } = require("@opentelemetry/api");
  const { suppressTracing } = require("@opentelemetry/core");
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
        const nextSpan = span.attributes["next.span_type"];
        // The framework span measures cache/render work. Undici owns the
        // transport span, including the outgoing traceparent.
        const frameworkFetch = nextRuntime && span.instrumentationScope.name === "next.js" &&
          (nextSpan === "AppRender.fetch" || nextSpan === "internalFetch");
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
          kind: frameworkFetch ? SpanKind.INTERNAL : span.kind,
          startTime: span.startTime,
          endTime: span.endTime,
          droppedAttributesCount: span.droppedAttributesCount,
          droppedEventsCount: span.droppedEventsCount,
          droppedLinksCount: span.droppedLinksCount,
          name: frameworkFetch ? "Next.js fetch" : typeof method === "string" && /^[A-Z]{1,16}$/.test(method) ? `HTTP ${method}` : span.instrumentationScope.name === "@opentelemetry/instrumentation-pg"
            ? "PostgreSQL operation" : operationName(span.name),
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
        return context.with(suppressTracing(context.active()), () =>
          deliver(endpoint, key, payload, spans.length, exportTimeout, ProtobufTraceSerializer));
      }).then(
        receipt => {
          if (receipt === "zero spans retained") {
            console.warn(`[TraceForge] OTLP batch decoded but retained no spans: ${spans.length} span(s)`);
          }
          if (logSuccess) {
            const elapsed = Math.round(performance.now() - started);
            console.error(`[TraceForge] OTLP export acknowledged: ${spans.length} span(s) in ${elapsed} ms; ${receipt}`);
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

  const config = {
    autoDetectResources: false,
    metricReaders: [],
    logRecordProcessors: [],
    resource: resourceFromAttributes({ "service.name": serviceName }),
    spanProcessors: [new BatchSpanProcessor({
      exporter: safeExporter,
      scheduledDelayMillis: 1000,
      maxQueueSize: 2048,
      maxExportBatchSize: 256,
      exportTimeoutMillis: batchTimeout,
    })],
    instrumentations: [
      new HttpInstrumentation({ disableIncomingRequestInstrumentation: nextRuntime }),
      new UndiciInstrumentation(),
      new ExpressInstrumentation(),
      new PgInstrumentation(),
    ],
  };
  // NodeSDK's constructor installs a console logger when OTEL_LOG_LEVEL is
  // present. Keep the application's logger and restore the environment
  // synchronously before registering instrumentations.
  const logLevel = process.env.OTEL_LOG_LEVEL;
  let sdk;
  try {
    delete process.env.OTEL_LOG_LEVEL;
    sdk = new NodeSDK(config);
  } finally {
    if (logLevel !== undefined) process.env.OTEL_LOG_LEVEL = logLevel;
  }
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

initialize();
