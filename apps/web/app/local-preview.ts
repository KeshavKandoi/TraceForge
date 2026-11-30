import "server-only";

export function localPreviewToken(host: string | null) {
  if (!host || !/^(localhost|127\.0\.0\.1|\[::1\])(?::[0-9]+)?$/i.test(host)) return "";
  if (process.env.TRACEFORGE_MULTI_USER === "1" || process.env.TRACEFORGE_INGESTION_ENDPOINT) return "";
  return process.env.TRACEFORGE_LOCAL_PREVIEW_TOKEN ?? "";
}
