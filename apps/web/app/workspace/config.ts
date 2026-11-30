import "server-only";

export function ingestionEndpoint() {
  const configured = process.env.TRACEFORGE_INGESTION_ENDPOINT;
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
