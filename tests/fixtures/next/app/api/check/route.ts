import { trace } from "@opentelemetry/api";
import { execFileSync } from "node:child_process";

export async function GET() {
  const child = execFileSync(process.execPath, ["-p", 'JSON.stringify({ clean: true })'], { encoding: "utf8" });
  return trace.getTracer("fixture").startActiveSpan("cache.lease.acquire", async span => {
    try {
      trace.getTracer("fixture").startSpan("private.user-398@example.test").end();
      trace.getTracer("fixture").startSpan("api.token.read").end();
      const downstream = await fetch(process.env.FIXTURE_DOWNSTREAM!, { cache: "no-store" });
      return Response.json({ ...JSON.parse(child), downstream: await downstream.text() });
    } finally {
      span.end();
    }
  });
}
