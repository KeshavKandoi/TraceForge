import { resourceFromAttributes } from "@opentelemetry/resources";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http";
import { NodeTracerProvider, SimpleSpanProcessor } from "@opentelemetry/sdk-trace-node";

const provider = new NodeTracerProvider({
  resource: resourceFromAttributes({ "service.name": "traceforge-node-example" }),
  spanProcessors: [new SimpleSpanProcessor(new OTLPTraceExporter({
    url: process.env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT ?? "http://localhost:4318/v1/traces",
    timeoutMillis: 5000,
  }))],
});
provider.register();
const tracer = provider.getTracer("traceforge-example");
const traceId = await tracer.startActiveSpan("example.request", async root => {
  try {
    await tracer.startActiveSpan("example.operation", async child => {
      try {
        await new Promise(resolve => setTimeout(resolve, 25));
      } finally {
        child.end();
      }
    });
    return root.spanContext().traceId;
  } finally {
    root.end();
  }
});
await provider.shutdown();
console.log(traceId);
