import "server-only";

export function ingestionEndpoint(host: string | null) {
  const configured = process.env.TRACEFORGE_INGESTION_ENDPOINT;
  if (!configured && process.env.TRACEFORGE_MULTI_USER === "1" && /^localhost(?::[0-9]+)?$/.test(host ?? "")) {
    return "http://127.0.0.1:8000/v1/traces";
  }
  let endpoint = "";
  if (configured) {
    try {
      const url = new URL(configured);
      if (url.protocol === "https:" && !url.username && !url.password && !url.search && !url.hash
        && url.pathname === "/v1/traces") endpoint = url.href;
    } catch {
      // Show the setup instructions when the endpoint is invalid.
    }
  }
  return endpoint;
}
