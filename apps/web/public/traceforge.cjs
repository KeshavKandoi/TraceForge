// Load before the application's entry point: node --require ./traceforge.cjs server.js
const value = process.env.TRACEFORGE_DSN;
if (value) {
  let endpoint;
  let key;
  try {
    endpoint = new URL(value);
    key = decodeURIComponent(endpoint.hash.slice(1));
    const local = endpoint.origin === "http://127.0.0.1:8000";
    if ((!local && endpoint.protocol !== "https:") || endpoint.username || endpoint.password ||
        endpoint.pathname !== "/v1/traces" || endpoint.search || key.length < 32) {
      throw new Error();
    }
  } catch {
    throw new Error("Invalid TRACEFORGE_DSN. Copy the connection URL from TraceForge Integrations.");
  }
  endpoint.hash = "";
  if (!process.env.OTEL_SERVICE_NAME) {
    const { readFileSync } = require("node:fs");
    const { basename } = require("node:path");
    let name;
    try {
      name = JSON.parse(readFileSync("package.json", "utf8")).name;
    } catch {
      // Standalone scripts can run without a package.json.
    }
    process.env.OTEL_SERVICE_NAME = typeof name === "string" && name ? name : basename(process.cwd()) || "node-app";
  }
  Object.assign(process.env, {
    OTEL_TRACES_EXPORTER: "otlp",
    OTEL_EXPORTER_OTLP_TRACES_PROTOCOL: "http/protobuf",
    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: endpoint.href,
    OTEL_EXPORTER_OTLP_HEADERS: "",
    OTEL_EXPORTER_OTLP_TRACES_HEADERS: `authorization=${encodeURIComponent(`Bearer ${key}`)}`,
    OTEL_EXPORTER_OTLP_TRACES_COMPRESSION: "none",
    OTEL_METRICS_EXPORTER: "none",
    OTEL_LOGS_EXPORTER: "none",
  });
  require("@opentelemetry/auto-instrumentations-node/register");
}
