# TraceForge for Node.js

Install this package in a Node.js 22 application. Set the workspace
`TRACEFORGE_DSN`, `OTEL_SERVICE_NAME`, and
`NODE_OPTIONS="--require=@keshavkandoi/traceforge-node"` in the server environment.
Use the usual production start command. For a local dotenv file, start Node with
`node --env-file=.env server.js` using your existing entry point.

Supports CommonJS startup and ESM entry points through the Node preload.
Incoming and outgoing `node:http` / `node:https` carry W3C trace context.
Express and PostgreSQL instrumentation depend on compatible driver and framework
versions. The exporter drops URLs, headers, SQL text, and payloads.

Set `TRACEFORGE_LOG_EXPORTS=1` to check storage receipts. Set
`OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` and `OTEL_BSP_EXPORT_TIMEOUT` in milliseconds
to override the default export and batch deadlines.
