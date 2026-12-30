import { NextRequest } from "next/server";
import { localPreviewToken } from "../../local-preview";

export const maxDuration = 30;

type Context = { params: Promise<{ path: string[] }> };

async function proxy(request: NextRequest, endpoint: string, body?: string) {
  const previewToken = /^(traces|storage\/usage|signals|source\/(review|deployments)|overview|metrics|services\/graph)/.test(endpoint)
    ? localPreviewToken(request.headers.get("host")) : "";
  const authorization = request.headers.get("authorization") || (previewToken ? `Bearer ${previewToken}` : "");
  const headers = new Headers({ authorization });
  const session = request.cookies.get("__Host-traceforge-session")?.value;
  if (session && /^[A-Za-z0-9_-]{43}$/.test(session)) {
    headers.set("Cookie", `__Host-traceforge-session=${session}`);
  }
  if (endpoint.startsWith("advisor/") && request.headers.get("x-traceforge-consent") === "diagnostic-rule-ids") {
    headers.set("x-traceforge-consent", "diagnostic-rule-ids");
    for (const field of ["provider", "model", "provider-key"]) {
      const name = "x-traceforge-" + field;
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }
  }
  if (body !== undefined) headers.set("Content-Type", "application/json");
  const timeout = AbortSignal.timeout(endpoint.startsWith("auth/") && request.method === "POST" ? 25_000 : 12_000);
  const signal = request.method === "GET" ? AbortSignal.any([timeout, request.signal]) : timeout;
  try {
    const upstream = await fetch(
      `${process.env.TRACEFORGE_API_URL ?? "http://127.0.0.1:8000"}/api/v1/${endpoint}${request.nextUrl.search}`,
      { method: request.method, headers, body, cache: "no-store", signal },
    );
    const outgoing = new Headers({ "Content-Type": "application/json", "Cache-Control": "no-store" });
    const cookie = upstream.headers.get("set-cookie");
    if (cookie) outgoing.set("Set-Cookie", cookie);
    const retryAfter = upstream.headers.get("retry-after");
    if (retryAfter) outgoing.set("Retry-After", retryAfter);
    return new Response(upstream.body, { status: upstream.status, headers: outgoing });
  } catch {
    return Response.json({ detail: timeout.aborted ? "TraceForge API timed out" : "TraceForge API unavailable" },
      { status: timeout.aborted ? 504 : 503, headers: { "Cache-Control": "no-store" } });
  }
}

export async function GET(request: NextRequest, context: Context) {
  const endpoint = (await context.params).path.join("/");
  if (endpoint === "ingestion/status") {
    try {
      const origin = process.env.TRACEFORGE_API_URL ?? "http://127.0.0.1:8000";
      const upstream = await fetch(`${origin}/health/ingestion`, {
        cache: "no-store", signal: AbortSignal.timeout(3000),
      });
      const payload = await upstream.json();
      return Response.json({ writerUnavailable: payload.mode === "lite" && payload.writer === false });
    } catch {
      return Response.json({ writerUnavailable: false });
    }
  }
  if (/^intelligence\/(overview|anomalies|models\/status|sampling\/recommendations|solutions|incidents(?:\/[0-9a-f]{24})?|traces\/[0-9a-f]{32}\/analysis)$/.test(endpoint)) return proxy(request, endpoint);
  if (!/^(traces(\/[0-9a-f]{32})?|signals|storage\/usage|knowledge|source\/(review|deployments|diff)|overview|metrics|services\/graph|integrations\/(ingestion-key|status)|auth\/session)$/.test(endpoint)) {
    return Response.json({ detail: "Unknown endpoint" }, { status: 404 });
  }
  return proxy(request, endpoint);
}

export async function POST(request: NextRequest, context: Context) {
  const endpoint = (await context.params).path.join("/");
  const allowed = /^advisor\/[0-9a-f]{32}$/.test(endpoint) || /^auth\/(signup|login|logout|password)$/.test(endpoint) ||
    /^intelligence\/(traces\/[0-9a-f]{32}\/analyze|incidents\/[0-9a-f]{24}\/state|solutions\/[0-9a-f]{24}\/feedback)$/.test(endpoint);
  if (!allowed || process.env.TRACEFORGE_MULTI_USER !== "1") {
    return Response.json({ detail: "Unknown endpoint" }, { status: 404 });
  }
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  const localAccountRequest = /^localhost(?::[0-9]+)?$/.test(host ?? "") && origin === `http://${host}`;
  if (origin !== `https://${host}` && !localAccountRequest) {
    return Response.json({ detail: "Invalid request origin" }, { status: 403 });
  }
  if (request.headers.get("content-type")?.split(";", 1)[0] !== "application/json") {
    return Response.json({ detail: "Expected JSON" }, { status: 415 });
  }
  const decoder = new TextDecoder();
  let size = 0;
  let body = "";
  const reader = request.body?.getReader();
  if (reader) {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > 4096) {
        await reader.cancel();
        return Response.json({ detail: "Request too large" }, { status: 413 });
      }
      body += decoder.decode(value, { stream: true });
    }
    body += decoder.decode();
  }
  return proxy(request, endpoint, body);
}
